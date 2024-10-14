"""Export and import.

Export is a deterministic JSON document (format version, schema
version, tables in foreign-key-safe order, rows in primary-key
order). Import accepts that document into an empty database only --
or wipes and replaces in one transaction when forced -- validates
format, schema version, table/column names and row counts, re-runs
the value validators (column types, codes, dates, emails) on every
row, inserts in foreign-key order, then re-checks the cross-entity
domain invariants (``reefly.ops.invariants``) inside the same
transaction -- a crafted export that lands a state the domain rules
would have refused is rolled back whole, with the violations listed.
A forced import that wipes a non-empty file database first takes a
verified pre-import backup beside it, so the wipe is never the only
copy of what was there. A dry-run import validates against a scratch
database and touches nothing.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.ops.backup import _write_private, create_backup
from reefly.ops.invariants import _domain_violations
from reefly.ops.tables import (
    EMAIL_RE,
    EXPORT_FORMAT,
    EXPORT_FORMAT_VERSION,
    NON_EXPORTABLE_TABLES,
    _row_counts,
    _table_columns,
    domain_tables,
)
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    parse_date,
    parse_time_minutes,
    require_actor,
    validate_code,
)


def export_data(store: Store, *, table: str | None = None) -> Row:
    tables = [t for t in domain_tables(store.conn) if t not in NON_EXPORTABLE_TABLES]
    if table is not None:
        if table in NON_EXPORTABLE_TABLES:
            raise ValidationError(
                f"table {table!r} holds keeper PIN hashes and is never exported",
                code="table_not_exportable",
            )
        if table not in tables:
            raise ValidationError(
                f"unknown table {table!r}; known tables:" f" {', '.join(tables)}",
                code="unknown_table",
            )
        tables = [table]
    data: dict[str, list[Row]] = {}
    for name in tables:
        columns = _table_columns(store.conn, name)
        order = ", ".join(columns[:1])
        data[name] = store.all(
            f"SELECT * FROM {name} ORDER BY {order}"  # noqa: S608
        )
    return {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "schema_version": store.schema_version(),
        "exported_at": now_iso(),
        "counts": {name: len(rows) for name, rows in data.items()},
        "tables": data,
    }


def write_export(
    store: Store,
    path: str | Path,
    *,
    table: str | None = None,
    force: bool = False,
) -> Row:
    target = Path(path)
    if target.exists() and not force:
        raise ConflictError(
            f"export file {target} already exists; pass --force to overwrite",
            code="export_exists",
        )
    payload = export_data(store, table=table)
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
    _write_private(target, encoded)
    return {
        "path": str(target),
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "schema_version": payload["schema_version"],
        "exported_at": payload["exported_at"],
        "counts": payload["counts"],
        "total_rows": sum(payload["counts"].values()),
        "size_bytes": len(encoded),
    }


def _table_metadata(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    """Column name -> declared SQLite type, from PRAGMA introspection."""
    return {
        str(row[1]): str(row[2]).upper()
        for row in conn.execute(f"PRAGMA table_info({table})")  # noqa: S608
    }


def _validate_import_value(table: str, column: str, declared: str, value: Any) -> None:
    """Re-run the value validators on one imported cell.

    SQLite column affinity would silently coerce a crafted export
    (``"5"`` into an INTEGER column, ``12.5`` into a cents column);
    the domain layer never produces those shapes, so import refuses
    them instead of storing them. Codes, dates, timestamps and
    emails get the same checks their create paths apply.
    """

    def refuse(reason: str) -> ValidationError:
        return ValidationError(
            f"import table {table} column {column}: {reason}",
            code="import_invalid",
        )

    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise refuse("non-scalar value")
    if declared == "INTEGER" and not isinstance(value, int):
        raise refuse(f"expected an integer, got {value!r}")
    if declared == "REAL" and not isinstance(value, int | float):
        raise refuse(f"expected a number, got {value!r}")
    if declared == "TEXT" and not isinstance(value, str):
        raise refuse(f"expected text, got {value!r}")
    if not isinstance(value, str) or not value:
        return
    if column in ("code", "sku"):
        try:
            normalised = validate_code(value, column)
        except ValidationError as exc:
            raise refuse(exc.message) from exc
        if normalised != value:
            raise refuse(f"code {value!r} is not in normalised form")
    elif column.endswith(("_on", "_date")) or column in (
        "valid_from",
        "valid_until",
    ):
        try:
            parse_date(value, column)
        except ValidationError as exc:
            raise refuse(exc.message) from exc
    elif column.endswith("_at") or column == "at":
        try:
            parse_date(value[:10], column)
        except ValidationError as exc:
            raise refuse(f"timestamp {value!r} has no ISO date part") from exc
    elif column.endswith("_time"):
        try:
            parse_time_minutes(value, column)
        except ValidationError as exc:
            raise refuse(exc.message) from exc
    elif column == "email" or column.endswith("_email"):
        if not EMAIL_RE.match(value):
            raise refuse(f"email {value!r} is not a valid address")


def _validate_import_payload(store: Store, payload: Any) -> dict[str, list[Row]]:
    if not isinstance(payload, dict):
        raise ValidationError("import file is not a JSON object", code="import_invalid")
    if payload.get("format") != EXPORT_FORMAT:
        raise ValidationError(
            f"import format must be {EXPORT_FORMAT!r}", code="import_invalid"
        )
    if payload.get("format_version") != EXPORT_FORMAT_VERSION:
        raise ValidationError(
            f"unsupported export format version" f" {payload.get('format_version')!r}",
            code="import_invalid",
        )
    schema_version = payload.get("schema_version")
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise ValidationError(
            "import file has no integer schema_version", code="import_invalid"
        )
    if schema_version > LATEST_VERSION:
        raise ValidationError(
            f"export schema version {schema_version} is newer than this"
            f" reefly supports ({LATEST_VERSION}); upgrade reefly",
            code="schema_too_new",
        )
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValidationError("import file has no tables object", code="import_invalid")
    known = [t for t in domain_tables(store.conn) if t not in NON_EXPORTABLE_TABLES]
    counts = payload.get("counts")
    validated: dict[str, list[Row]] = {}
    for name, rows in tables.items():
        if name in NON_EXPORTABLE_TABLES:
            raise ValidationError(
                f"import table {name!r} holds keeper PIN hashes and is "
                "never imported; keepers re-enrol after an import",
                code="import_invalid",
            )
        if name not in known:
            raise ValidationError(
                f"import contains unknown table {name!r}", code="unknown_table"
            )
        if not isinstance(rows, list):
            raise ValidationError(
                f"import table {name} is not a list of rows",
                code="import_invalid",
            )
        metadata = _table_metadata(store.conn, name)
        for row in rows:
            if not isinstance(row, dict):
                raise ValidationError(
                    f"import table {name} has a non-object row",
                    code="import_invalid",
                )
            unknown = set(row) - set(metadata)
            if unknown:
                raise ValidationError(
                    f"import table {name} has unknown column(s):"
                    f" {', '.join(sorted(unknown))}",
                    code="import_invalid",
                )
            for column, value in row.items():
                _validate_import_value(name, column, metadata[column], value)
        if isinstance(counts, dict) and counts.get(name) not in (None, len(rows)):
            raise ValidationError(
                f"import count for {name} says {counts.get(name)} but"
                f" {len(rows)} rows are present",
                code="import_invalid",
            )
        validated[name] = rows
    return validated


# Cross-entity invariants the domain modules maintain at all times,
# re-checked after an import inserts its rows (and available live via
# domain_violations). Each query yields one message per violation.
# Deliberately absent: rules that are only true at placement time and
# can legitimately become false later -- species incompatibilities
# discovered after co-residence, minimum group size after a death,
# a tank entering maintenance with residents, an expired dive cert
# after a dive. Rejecting those would break round-tripping a real
# database, which is the point of the exercise.


def _pre_import_backup(store: Store, actor: str) -> str | None:
    """Back up a file database before a forced import wipes it.

    Returns the backup path, or ``None`` for an in-memory database
    (nothing on disk to preserve). The backup is a normal verified
    Reefly backup with its manifest sidecar, named beside the live
    database with the UTC time it was taken; a same-second collision
    gets a numeric suffix rather than overwriting an earlier backup.
    """
    if str(store.path) == ":memory:":
        return None
    stamp = now_iso().replace("-", "").replace(":", "")
    candidate = store.path.with_name(f"{store.path.name}.pre-import-{stamp}.bak")
    counter = 2
    while candidate.exists():
        candidate = store.path.with_name(
            f"{store.path.name}.pre-import-{stamp}-{counter}.bak"
        )
        counter += 1
    result = create_backup(store, actor, candidate)
    return str(result["path"])


def import_data(
    store: Store,
    actor: str,
    payload: Any,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> Row:
    if dry_run:
        # Validate the whole import -- values, foreign keys and
        # domain invariants -- against a scratch database; the real
        # database is not touched and no actor is needed.
        scratch = Store(":memory:")
        try:
            result = import_data(
                scratch, actor.strip() or "dry-run", payload, force=False
            )
        finally:
            scratch.close()
        result["path"] = str(store.path)
        result["dry_run"] = True
        result["wiped_existing"] = False
        result["pre_import_backup"] = None
        return result
    actor = require_actor(actor)
    validated = _validate_import_payload(store, payload)
    # All tables, including non-exportable ones: a forced wipe must
    # delete existing keeper credentials too (they reference the
    # keepers being replaced), and they are never re-inserted --
    # validated payloads cannot contain them.
    tables = domain_tables(store.conn)
    existing = _row_counts(store.conn, tables)
    non_empty = {name: n for name, n in existing.items() if n}
    if non_empty and not force:
        raise ConflictError(
            "import target database is not empty"
            f" ({sum(non_empty.values())} rows in"
            f" {', '.join(sorted(non_empty))}); pass --force to wipe"
            " and replace",
            code="database_not_empty",
        )
    imported = {name: len(validated.get(name, [])) for name in tables}
    pre_import_backup = _pre_import_backup(store, actor) if non_empty else None
    try:
        with store.mutate(actor) as conn:
            if non_empty:
                for name in reversed(tables):
                    conn.execute(f"DELETE FROM {name}")  # noqa: S608
            for name in tables:
                rows = validated.get(name, [])
                if not rows:
                    continue
                columns = _table_columns(conn, name)
                present = [c for c in columns if c in rows[0]]
                sql = (
                    f"INSERT INTO {name} ({', '.join(present)})"  # noqa: S608
                    f" VALUES ({', '.join('?' for _ in present)})"
                )
                conn.executemany(
                    sql, [tuple(row.get(c) for c in present) for row in rows]
                )
            actual = _row_counts(conn, tables)
            if actual != imported:
                raise ValidationError(
                    f"import row counts do not match: {actual} != {imported}",
                    code="import_invalid",
                )
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise ValidationError(
                    f"import would leave {len(violations)} foreign-key" " violation(s)",
                    code="import_invalid",
                )
            domain = _domain_violations(conn)
            if domain:
                shown = "; ".join(domain[:10])
                more = f" (and {len(domain) - 10} more)" if len(domain) > 10 else ""
                raise ValidationError(
                    f"import would leave {len(domain)} domain"
                    f" violation(s) the domain rules refuse: {shown}{more}",
                    code="import_domain_invalid",
                )
            store.audit(
                conn,
                actor,
                "import",
                "database",
                str(store.path),
                f"{sum(imported.values())} rows from export schema"
                f" {payload.get('schema_version')}"
                + (" (wiped existing data)" if non_empty else ""),
            )
    except sqlite3.Error as exc:
        raise ValidationError(
            f"import failed and was rolled back: {exc}", code="import_invalid"
        ) from exc
    return {
        "path": str(store.path),
        "schema_version": payload.get("schema_version"),
        "counts": imported,
        "total_rows": sum(imported.values()),
        "wiped_existing": bool(non_empty),
        "pre_import_backup": pre_import_backup,
        "domain_violations": [],
        "dry_run": False,
    }


def import_file(
    store: Store,
    actor: str,
    path: str | Path,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> Row:
    source = Path(path)
    if not source.exists():
        raise NotFoundError(
            f"import file {source} does not exist", code="import_not_found"
        )
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValidationError(
            f"import file {source} is not valid JSON: {exc}",
            code="import_invalid",
        ) from exc
    result = import_data(store, actor, payload, force=force, dry_run=dry_run)
    result["source"] = str(source)
    return result


# -- audit trail --------------------------------------------------------------
