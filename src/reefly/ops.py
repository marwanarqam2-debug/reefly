"""Operations: backup, restore, export/import and the audit trail.

A backup is a consistent SQLite copy made with the online backup API
(never a raw file copy of a live WAL database), written ``0600`` with a
JSON manifest sidecar recording schema version, per-table row counts,
size and sha256. Verification opens the file read-only and checks
integrity, schema version, foreign keys and -- when the sidecar is
present -- the manifest hash; a failed check is a negative answer
(exit 1), not a crash. Restore verifies first and only writes into a
new or empty target unless forced.

Export is a deterministic JSON document (format version, schema
version, tables in foreign-key-safe order, rows in primary-key order).
Import accepts that document into an empty database only -- or wipes
and replaces in one transaction when forced -- validates format,
schema version, table/column names and row counts, re-runs the
value validators (column types, codes, dates, emails) on every row,
inserts in foreign-key order, then re-checks the cross-entity
domain invariants the domain modules maintain (tank fit and
bioload, event and slot capacity, money arithmetic, seawater
volume accounting, shift and training caps, sponsorship
exclusivity, quarantine timing) inside the same transaction -- a
crafted export that lands a state the domain rules would have
refused is rolled back whole, with the violations listed. A forced
import that wipes a non-empty file database first takes a verified
pre-import backup beside it, so the wipe is never the only copy of
what was there. A dry-run import validates against a scratch
database and touches nothing. The same invariant checks are available on a live
database through :func:`domain_violations`. The audit trail itself
is queryable by actor, action, entity and time window.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from reefly.errors import (
    CheckFailedError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    parse_date,
    parse_time_minutes,
    require_actor,
    validate_code,
    validate_int,
)

EXPORT_FORMAT = "reefly-export"
EXPORT_FORMAT_VERSION = 1
# Tables that never leave the database in an export and are never
# accepted on import. Keeper PIN hashes are credential material: an
# export is meant to be copied around, and a hash in it would invite
# offline guessing. Whole-file backups do contain them (they contain
# everything) and are 0600 for exactly this kind of reason; keepers
# re-enrol their PIN after an import.
NON_EXPORTABLE_TABLES = frozenset({"keeper_credentials"})
# Same shape visitors.py accepts for member/donor emails.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# -- table metadata -------------------------------------------------------


def domain_tables(conn: sqlite3.Connection) -> list[str]:
    """All domain tables in foreign-key-safe (parents first) order."""
    names = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' AND name != 'schema_version'"
        )
    ]
    parents: dict[str, set[str]] = {}
    for name in names:
        refs = {
            str(row[2])
            for row in conn.execute(f"PRAGMA foreign_key_list({name})")  # noqa: S608
        }
        parents[name] = {ref for ref in refs if ref in names and ref != name}
    ordered: list[str] = []
    remaining = set(names)
    while remaining:
        ready = sorted(name for name in remaining if not (parents[name] & remaining))
        if not ready:  # pragma: no cover - schema has no FK cycles
            ready = [sorted(remaining)[0]]
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [
        str(row[1])
        for row in conn.execute(f"PRAGMA table_info({table})")  # noqa: S608
    ]


def _row_counts(conn: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    return {
        table: int(
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
        )
        for table in tables
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_private(path: Path, data: bytes) -> None:
    """Write a file atomically with 0600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".reefly-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


# -- backup / verify / restore ---------------------------------------------


def _inspect_backup(path: Path, *, check_manifest: bool = True) -> Row:
    """Read-only inspection; raises CheckFailedError on any problem."""
    if not path.exists():
        raise NotFoundError(f"backup {path} does not exist", code="backup_not_found")
    if not path.is_file() or path.stat().st_size == 0:
        raise CheckFailedError(
            f"backup {path} is empty or not a file", code="backup_invalid"
        )
    uri = f"file:{path.resolve()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise CheckFailedError(
            f"backup {path} cannot be opened: {exc}", code="backup_invalid"
        ) from exc
    try:
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            has_version = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table'"
                " AND name = 'schema_version'"
            ).fetchone()
            version_row = (
                conn.execute("SELECT version FROM schema_version").fetchone()
                if has_version
                else None
            )
            fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            tables = domain_tables(conn) if has_version else []
            counts = _row_counts(conn, tables) if has_version else {}
        except sqlite3.DatabaseError as exc:
            raise CheckFailedError(
                f"backup {path} is corrupt or not SQLite: {exc}",
                code="backup_invalid",
            ) from exc
    finally:
        conn.close()
    if integrity != "ok":
        raise CheckFailedError(
            f"backup {path} failed integrity check: {integrity}",
            code="backup_invalid",
        )
    if version_row is None:
        raise CheckFailedError(
            f"backup {path} has no schema version; not a reefly database",
            code="backup_invalid",
        )
    schema_version = int(version_row[0])
    if schema_version > LATEST_VERSION:
        raise CheckFailedError(
            f"backup schema version {schema_version} is newer than this"
            f" reefly supports ({LATEST_VERSION}); upgrade reefly",
            code="schema_too_new",
        )
    if fk_violations:
        raise CheckFailedError(
            f"backup {path} has {len(fk_violations)} foreign-key violation(s)",
            code="backup_invalid",
        )
    digest = _sha256(path)
    manifest_path = Path(f"{path}.manifest.json")
    manifest_checked = False
    if check_manifest and manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CheckFailedError(
                f"backup manifest {manifest_path} is unreadable: {exc}",
                code="manifest_invalid",
            ) from exc
        if isinstance(manifest, dict) and manifest.get("sha256") not in (
            None,
            digest,
        ):
            raise CheckFailedError(
                "backup contents do not match the manifest sha256",
                code="manifest_mismatch",
            )
        manifest_checked = True
    return {
        "path": str(path),
        "valid": True,
        "integrity": integrity,
        "schema_version": schema_version,
        "supported_schema_version": LATEST_VERSION,
        "foreign_key_violations": 0,
        "table_counts": counts,
        "total_rows": sum(counts.values()),
        "size_bytes": path.stat().st_size,
        "sha256": digest,
        "manifest_checked": manifest_checked,
    }


def create_backup(
    store: Store, actor: str, path: str | Path, *, force: bool = False
) -> Row:
    actor = require_actor(actor)
    target = Path(path)
    if target.exists() and not force:
        raise ConflictError(
            f"backup {target} already exists; pass --force to overwrite",
            code="backup_exists",
        )
    if str(store.path) != ":memory:" and target.resolve() == store.path.resolve():
        raise ValidationError(
            "backup target must differ from the live database",
            code="invalid_target",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".reefly-backup-")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        dest = sqlite3.connect(str(tmp))
        try:
            store.conn.backup(dest)
            # Normalise out of WAL so merely verifying the file later
            # cannot checkpoint into it and change its sha256.
            dest.execute("PRAGMA journal_mode = DELETE")
        finally:
            dest.close()
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(target, 0o600)
    # The old sidecar (on a forced overwrite) describes the previous
    # file, so manifest checking is skipped for the fresh copy.
    info = _inspect_backup(target, check_manifest=False)
    manifest: Row = {
        "format": "reefly-backup",
        "created_at": now_iso(),
        "actor": actor,
        "source_database": str(store.path),
        "schema_version": info["schema_version"],
        "table_counts": info["table_counts"],
        "total_rows": info["total_rows"],
        "size_bytes": info["size_bytes"],
        "sha256": info["sha256"],
    }
    manifest_path = Path(f"{target}.manifest.json")
    _write_private(
        manifest_path,
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
    )
    with store.mutate(actor) as conn:
        store.audit(
            conn,
            actor,
            "backup",
            "database",
            str(target),
            f"schema {info['schema_version']} {info['total_rows']} rows"
            f" sha256 {str(info['sha256'])[:12]}",
        )
    return {**manifest, "path": str(target), "manifest_path": str(manifest_path)}


def verify_backup(path: str | Path) -> Row:
    return _inspect_backup(Path(path))


def restore_backup(
    store: Store,
    actor: str,
    path: str | Path,
    target: str | Path,
    *,
    force: bool = False,
) -> Row:
    actor = require_actor(actor)
    source = Path(path)
    destination = Path(target)
    info = _inspect_backup(source)  # verify before touching the target
    if source.resolve() == destination.resolve():
        raise ValidationError(
            "restore target must differ from the backup file",
            code="invalid_target",
        )
    if destination.exists() and destination.stat().st_size > 0 and not force:
        raise ConflictError(
            f"restore target {destination} already exists and is not"
            " empty; pass --force to overwrite",
            code="target_exists",
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=destination.parent, prefix=".reefly-restore-")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        src = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True)
        try:
            dest = sqlite3.connect(str(tmp))
            try:
                src.backup(dest)
                dest.execute("PRAGMA journal_mode = DELETE")
            finally:
                dest.close()
        finally:
            src.close()
        os.chmod(tmp, 0o600)
        os.replace(tmp, destination)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(destination, 0o600)
    if str(store.path) == ":memory:" or store.path.resolve() != destination.resolve():
        with store.mutate(actor) as conn:
            store.audit(
                conn,
                actor,
                "restore",
                "database",
                str(destination),
                f"from {source} schema {info['schema_version']}"
                f" {info['total_rows']} rows",
            )
    return {
        "restored_from": str(source),
        "path": str(destination),
        "schema_version": info["schema_version"],
        "table_counts": info["table_counts"],
        "total_rows": info["total_rows"],
        "sha256": info["sha256"],
    }


# -- export / import --------------------------------------------------------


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
_DOMAIN_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "specimen tank fit",
        """
        SELECT 'specimen ' || sp.code || ' (' || sp.species_code
            || ') does not fit tank ' || sp.tank_code
        FROM specimens sp
        JOIN species s ON s.code = sp.species_code
        JOIN tanks t ON t.code = sp.tank_code
        WHERE sp.status IN ('resident', 'quarantine')
          AND (s.salinity_class != t.salinity_class
               OR s.temp_min_c < t.temp_min_c
               OR s.temp_max_c > t.temp_max_c)
        """,
    ),
    (
        "tank bioload capacity",
        """
        SELECT 'tank ' || t.code || ' bioload '
            || ROUND(SUM(s.bioload_kg * sp.quantity), 2)
            || ' kg exceeds capacity ' || t.bioload_capacity_kg || ' kg'
        FROM tanks t
        JOIN specimens sp ON sp.tank_code = t.code
            AND sp.status IN ('resident', 'quarantine')
        JOIN species s ON s.code = sp.species_code
        GROUP BY t.code, t.bioload_capacity_kg
        HAVING SUM(s.bioload_kg * sp.quantity)
            > t.bioload_capacity_kg + 0.001
        """,
    ),
    (
        "event capacity",
        """
        SELECT 'event ' || e.code || ' has '
            || SUM(b.party_size) || ' booked seats over capacity '
            || e.capacity
        FROM events e
        JOIN event_bookings b ON b.event_code = e.code
            AND b.status IN ('booked', 'checked-in')
        GROUP BY e.code, e.capacity
        HAVING SUM(b.party_size) > e.capacity
        """,
    ),
    (
        "event booking arithmetic",
        """
        SELECT 'event booking ' || id || ' total ' || total_cents
            || ' does not match ' || party_size || ' x '
            || unit_price_cents || ' (status ' || status || ')'
        FROM event_bookings
        WHERE (status IN ('booked', 'checked-in', 'no-show')
               AND total_cents != party_size * unit_price_cents)
           OR (status = 'waitlisted' AND total_cents != 0)
           OR refund_cents > total_cents
           OR COALESCE(checked_in_party_size, 0) > party_size
        """,
    ),
    (
        "ticket sale arithmetic",
        """
        SELECT 'ticket sale ' || id || ' total ' || total_cents
            || ' does not match ' || quantity || ' x '
            || unit_price_cents || ' at ' || discount_percent
            || '% discount'
        FROM ticket_sales
        WHERE ABS(total_cents
                  - unit_price_cents * quantity
                    * (100 - discount_percent) / 100.0) > 0.51
           OR refund_cents > total_cents
           OR redeemed_quantity > quantity
           OR valid_until < valid_from
        """,
    ),
    (
        "retail sale arithmetic",
        """
        SELECT 'retail sale ' || id || ' arithmetic does not add up'
            || ' (subtotal ' || subtotal_cents || ', discount '
            || discount_cents || ', total ' || total_cents
            || ', refund ' || refund_cents || ')'
        FROM retail_sales
        WHERE total_cents != subtotal_cents - discount_cents
           OR ABS(discount_cents
                  - subtotal_cents * discount_percent / 100.0) > 0.51
           OR refund_cents > total_cents
        """,
    ),
    (
        "retail line arithmetic",
        """
        SELECT 'retail sale ' || s.id || ' subtotal '
            || s.subtotal_cents || ' does not match its lines ('
            || SUM(l.quantity * l.unit_price_cents) || ')'
        FROM retail_sales s
        JOIN retail_sale_lines l ON l.sale_id = s.id
        GROUP BY s.id, s.subtotal_cents
        HAVING s.subtotal_cents != SUM(l.quantity * l.unit_price_cents)
            OR SUM(l.refunded_quantity > l.quantity) > 0
        """,
    ),
    (
        "group booking arithmetic",
        """
        SELECT 'group booking ' || code || ' total ' || total_cents
            || ' does not match its party prices, or deposit/refund'
            || ' exceeds it'
        FROM group_bookings
        WHERE total_cents != adults * adult_price_cents
                             + children * child_price_cents
           OR deposit_paid_cents > total_cents
           OR refund_cents > deposit_paid_cents
        """,
    ),
    (
        "seawater volume accounting",
        """
        SELECT 'seawater batch ' || b.code || ' allocated '
            || ROUND(COALESCE(SUM(a.volume_litres), 0), 2)
            || ' L plus remaining ' || b.remaining_litres
            || ' L exceeds its volume ' || b.volume_litres || ' L'
        FROM seawater_batches b
        LEFT JOIN batch_allocations a ON a.batch_code = b.code
        GROUP BY b.code, b.remaining_litres, b.volume_litres
        HAVING COALESCE(SUM(a.volume_litres), 0) + b.remaining_litres
            > b.volume_litres + 0.001
        """,
    ),
    (
        "entry slot capacity",
        """
        SELECT 'entry slot ' || s.code || ' has '
            || SUM(r.party_size) || ' reserved over capacity '
            || s.capacity
        FROM entry_slots s
        JOIN slot_reservations r ON r.slot_code = s.code
            AND r.status IN ('reserved', 'checked-in')
        GROUP BY s.code, s.capacity
        HAVING SUM(r.party_size) > s.capacity
        """,
    ),
    (
        "volunteer shift hours",
        """
        SELECT 'volunteer shift ' || id || ' logged '
            || hours_logged || ' hours over its '
            || (end_minutes - start_minutes) / 60.0 || ' hour shift'
        FROM volunteer_shifts
        WHERE hours_logged > (end_minutes - start_minutes) / 60.0 + 0.001
        """,
    ),
    (
        "keeper shift overlap",
        """
        SELECT 'keeper ' || a.keeper_code || ' has overlapping'
            || ' shifts ' || a.id || ' and ' || b.id || ' on '
            || a.shift_date
        FROM keeper_shifts a
        JOIN keeper_shifts b
          ON b.keeper_code = a.keeper_code
         AND b.shift_date = a.shift_date AND b.id > a.id
        WHERE a.status IN ('scheduled', 'completed')
          AND b.status IN ('scheduled', 'completed')
          AND a.start_minute < b.end_minute
          AND b.start_minute < a.end_minute
        """,
    ),
    (
        "volunteer shift overlap",
        """
        SELECT 'volunteer ' || a.volunteer_code || ' has overlapping'
            || ' shifts ' || a.id || ' and ' || b.id || ' on '
            || a.shift_date
        FROM volunteer_shifts a
        JOIN volunteer_shifts b
          ON b.volunteer_code = a.volunteer_code
         AND b.shift_date = a.shift_date AND b.id > a.id
        WHERE a.status IN ('rostered', 'completed')
          AND b.status IN ('rostered', 'completed')
          AND a.start_minutes < b.end_minutes
          AND b.start_minutes < a.end_minutes
        """,
    ),
    (
        "sponsorship exclusivity",
        """
        SELECT 'exclusive sponsorship conflict on '
            || COALESCE(specimen_code, tank_code, exhibit_code)
        FROM sponsorships
        WHERE status = 'active'
        GROUP BY specimen_code, tank_code, exhibit_code
        HAVING COUNT(*) > 1 AND SUM(exclusive) > 0
        """,
    ),
    (
        "quarantine timing",
        """
        SELECT 'quarantine case ' || id || ' for ' || specimen_code
            || ' cleared/released before its observation period ended'
        FROM quarantine_cases
        WHERE (cleared_on IS NOT NULL
               AND cleared_on < date(intake_on,
                   '+' || observation_days || ' days'))
           OR (released_on IS NOT NULL AND cleared_on IS NOT NULL
               AND released_on < cleared_on)
        """,
    ),
    (
        "member guest passes",
        """
        SELECT 'member ' || m.code || ' has '
            || m.guest_passes_remaining || ' guest passes over plan '
            || m.plan_code || ' allowance ' || p.guest_passes
        FROM members m
        JOIN membership_plans p ON p.code = m.plan_code
        WHERE m.guest_passes_remaining > p.guest_passes
           OR m.expires_on <= m.joined_on
        """,
    ),
    (
        "cohort counts",
        """
        SELECT 'cohort ' || id || ' current count ' || current_count
            || ' exceeds initial ' || initial_count
        FROM cohorts
        WHERE current_count > initial_count
        """,
    ),
    (
        "training reward outcome",
        """
        SELECT 'training session ' || id || ' paid a food reward on'
            || ' a ' || outcome || ' session'
        FROM training_sessions
        WHERE reward_grams > 0 AND outcome != 'completed'
        """,
    ),
    (
        "training daily caps",
        """
        SELECT 'specimen ' || p.specimen_code || ' trained '
            || COUNT(*) || ' sessions / ' || SUM(s.duration_minutes)
            || ' minutes on ' || s.session_on
            || ', over the daily welfare caps'
        FROM training_sessions s
        JOIN training_plans p ON p.code = s.plan_code
        GROUP BY p.specimen_code, s.session_on
        HAVING COUNT(*) > 3 OR SUM(s.duration_minutes) > 90
        """,
    ),
    (
        "training plan steps",
        """
        SELECT 'training plan ' || p.code || ' (' || p.status
            || ') step state is inconsistent: current_step '
            || p.current_step || ', ' || COUNT(st.id) || ' step(s), '
            || COALESCE(SUM(st.status = 'current'), 0) || ' current, '
            || COALESCE(SUM(st.status = 'passed'), 0) || ' passed'
        FROM training_plans p
        LEFT JOIN training_steps st ON st.plan_code = p.code
        WHERE EXISTS (SELECT 1 FROM training_steps)
        GROUP BY p.code, p.status, p.current_step
        HAVING COUNT(st.id) = 0
            OR p.current_step > COUNT(st.id)
            OR (p.status IN ('active', 'paused')
                AND COALESCE(SUM(st.status = 'current'), 0) != 1)
            OR (p.status = 'mastered'
                AND COALESCE(SUM(st.status = 'passed'), 0) != COUNT(st.id))
        """,
    ),
    (
        "census sign-off",
        """
        SELECT 'census ' || s.code || ' is reconciled but has '
            || COUNT(l.id) || ' uncounted or unresolved line(s)'
        FROM census_sessions s
        JOIN census_lines l ON l.session_code = s.code
        WHERE s.status = 'reconciled'
          AND l.status IN ('pending', 'variance')
        GROUP BY s.code
        """,
    ),
    (
        "census separation of duties",
        """
        SELECT 'census line ' || l.id || ' was resolved by its own'
            || ' counter ' || l.resolved_by
        FROM census_lines l
        JOIN census_sessions s ON s.code = l.session_code
        WHERE l.resolved_by IS NOT NULL
          AND l.resolved_by = s.counter_code
        """,
    ),
    (
        "census count attempts",
        """
        SELECT 'census line ' || l.id || ' counted '
            || l.counted_quantity || ' but its latest count attempt'
            || ' says ' || c.counted_quantity
        FROM census_lines l
        JOIN census_counts c ON c.line_id = l.id
        WHERE c.id = (SELECT MAX(id) FROM census_counts
                      WHERE line_id = l.id)
          AND l.counted_quantity IS NOT NULL
          AND c.counted_quantity != l.counted_quantity
        """,
    ),
    (
        "census live session per tank",
        """
        SELECT 'tank ' || tank_code || ' has ' || COUNT(*)
            || ' live census sessions'
        FROM census_sessions
        WHERE status IN ('open', 'submitted')
        GROUP BY tank_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "frag readiness timing",
        """
        SELECT 'frag ' || f.batch_code || '/' || f.label
            || ' was ready/disposed on '
            || COALESCE(f.ready_on, f.disposed_on)
            || ' before its batch healed on ' || b.healed_on
        FROM frags f
        JOIN frag_batches b ON b.code = f.batch_code
        WHERE (f.ready_on IS NOT NULL AND f.ready_on < b.healed_on)
           OR (f.status IN ('sold', 'transferred')
               AND f.disposed_on < b.healed_on)
        """,
    ),
    (
        "frag batch closure",
        """
        SELECT 'frag batch ' || b.code || ' is ' || b.status
            || ' but has ' || COUNT(f.id) || ' live frag(s)'
        FROM frag_batches b
        JOIN frags f ON f.batch_code = b.code
        WHERE b.status = 'closed'
          AND f.status IN ('healing', 'growing', 'ready')
        GROUP BY b.code, b.status
        """,
    ),
    (
        "colony cutting cap",
        """
        SELECT 'frag batch ' || b.code || ' cut ' || COUNT(f.id)
            || ' frags over colony ' || b.colony_code || ' cap '
            || c.max_frags_per_cutting
        FROM frag_batches b
        JOIN coral_colonies c ON c.code = b.colony_code
        JOIN frags f ON f.batch_code = b.code
        GROUP BY b.code, b.colony_code, c.max_frags_per_cutting
        HAVING COUNT(f.id) > c.max_frags_per_cutting
        """,
    ),
    (
        "frag observation order",
        """
        SELECT 'frag observation ' || o.id || ' predates its batch'
            || ' cut date ' || b.cut_on
        FROM frag_observations o
        JOIN frags f ON f.id = o.frag_id
        JOIN frag_batches b ON b.code = f.batch_code
        WHERE o.observed_on < b.cut_on
        """,
    ),
    (
        "cold-chain reading range",
        """
        SELECT 'temperature reading ' || r.id || ' for ' || r.unit_code
            || ' claims in_range=' || r.in_range || ' at ' || r.temp_c
            || 'C against band ' || u.temp_min_c || '..'
            || u.temp_max_c || 'C'
        FROM temperature_readings r
        JOIN storage_units u ON u.code = r.unit_code
        WHERE r.in_range != (r.temp_c BETWEEN u.temp_min_c
                             AND u.temp_max_c)
        """,
    ),
    (
        "cold-chain quarantine severity",
        """
        SELECT 'stored item ' || i.id || ' is quarantined by'
            || ' excursion ' || i.quarantine_excursion_id
            || ' which is only ' || e.severity
        FROM stored_items i
        JOIN temperature_excursions e
          ON e.id = i.quarantine_excursion_id
        WHERE i.status = 'quarantined' AND e.severity != 'critical'
        """,
    ),
    (
        "cold-chain open excursion per unit",
        """
        SELECT 'storage unit ' || unit_code || ' has ' || COUNT(*)
            || ' unresolved excursions'
        FROM temperature_excursions
        WHERE status != 'resolved'
        GROUP BY unit_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "cold-chain decommissioned unit",
        """
        SELECT 'storage unit ' || u.code || ' is decommissioned but'
            || ' holds ' || COUNT(i.id) || ' item(s)'
        FROM storage_units u
        JOIN stored_items i ON i.unit_code = u.code
        WHERE u.status = 'decommissioned'
          AND i.status IN ('stored', 'quarantined')
        GROUP BY u.code
        """,
    ),
    (
        "acoustic reading compliance",
        """
        SELECT 'acoustic reading ' || r.id || ' for ' || r.sensor_code
            || ' claims compliant=' || r.compliant || ' at rms '
            || r.rms_db || ' peak ' || r.peak_db || ' against budget '
            || r.budget_rms_db || '/' || r.budget_peak_db
        FROM acoustic_readings r
        WHERE r.compliant != (r.rms_db <= r.budget_rms_db
                              AND r.peak_db <= r.budget_peak_db)
        """,
    ),
    (
        "acoustic open exceedance per sensor",
        """
        SELECT 'acoustic sensor ' || sensor_code || ' has ' || COUNT(*)
            || ' unresolved exceedances'
        FROM acoustic_exceedances
        WHERE status != 'resolved'
        GROUP BY sensor_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "acoustic sensitivity cap",
        """
        SELECT 'species ' || species_code || ' is ' || sensitivity
            || ' sensitivity but profiled at ' || max_rms_db
            || ' dB RMS'
        FROM species_acoustic_profiles
        WHERE (sensitivity = 'very-high' AND max_rms_db > 115)
           OR (sensitivity = 'high' AND max_rms_db > 125)
           OR (sensitivity = 'moderate' AND max_rms_db > 135)
           OR (sensitivity = 'low' AND max_rms_db > 145)
        """,
    ),
    (
        "acoustic decommissioned sensor",
        """
        SELECT 'acoustic sensor ' || s.code
            || ' is decommissioned but has ' || COUNT(e.id)
            || ' unresolved exceedance(s)'
        FROM acoustic_sensors s
        JOIN acoustic_exceedances e ON e.sensor_code = s.code
        WHERE s.status = 'decommissioned' AND e.status != 'resolved'
        GROUP BY s.code
        """,
    ),
    (
        "acoustic exceedance tank",
        """
        SELECT 'acoustic exceedance ' || e.id || ' names tank '
            || e.tank_code || ' but sensor ' || e.sensor_code
            || ' sits in ' || s.tank_code
        FROM acoustic_exceedances e
        JOIN acoustic_sensors s ON s.code = e.sensor_code
        WHERE e.tank_code != s.tank_code
        """,
    ),
    (
        "sign language edition",
        """
        SELECT 'sign ' || s.code || ' is ' || s.status
            || ' with no language edition'
        FROM signs s
        WHERE s.status IN ('approved', 'installed', 'damaged')
          AND NOT EXISTS (SELECT 1 FROM sign_languages l
                          WHERE l.sign_code = s.code)
        """,
    ),
    (
        "sign condition issue",
        """
        SELECT 'sign ' || s.code || ' is ' || s.status
            || ' with no open matching issue'
        FROM signs s
        WHERE s.status IN ('damaged', 'missing')
          AND NOT EXISTS (SELECT 1 FROM sign_issues i
                          WHERE i.sign_code = s.code
                            AND i.kind = s.status
                            AND i.status != 'resolved')
        """,
    ),
    (
        "sign open QR issue",
        """
        SELECT 'sign ' || sign_code || ' has ' || COUNT(*)
            || ' open QR issues'
        FROM sign_issues
        WHERE kind = 'qr-broken' AND status != 'resolved'
        GROUP BY sign_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "sign tank exhibit",
        """
        SELECT 'sign ' || s.code || ' names exhibit ' || s.exhibit_code
            || ' but tank ' || s.tank_code || ' is in '
            || t.exhibit_code
        FROM signs s
        JOIN tanks t ON t.code = s.tank_code
        WHERE s.exhibit_code IS NOT NULL
          AND s.exhibit_code != t.exhibit_code
        """,
    ),
    (
        "chemical segregation",
        """
        SELECT 'area ' || a.area_code || ' holds incompatible '
            || a.hazard_class || ' and ' || b.hazard_class
        FROM (SELECT DISTINCT cc.area_code, c.hazard_class
              FROM chemical_containers cc
              JOIN chemicals c ON c.code = cc.chemical_code
              WHERE cc.status IN ('in-stock', 'in-use', 'quarantined')) a
        JOIN (SELECT DISTINCT cc.area_code, c.hazard_class
              FROM chemical_containers cc
              JOIN chemicals c ON c.code = cc.chemical_code
              WHERE cc.status IN ('in-stock', 'in-use', 'quarantined')) b
          ON b.area_code = a.area_code AND a.hazard_class < b.hazard_class
        WHERE (a.hazard_class = 'corrosive-acid'
               AND b.hazard_class IN ('corrosive-alkali', 'flammable',
                                      'oxidiser'))
           OR (a.hazard_class = 'flammable'
               AND b.hazard_class = 'oxidiser')
        """,
    ),
    (
        "chemical expired dispense",
        """
        SELECT 'movement ' || m.id || ' dispensed container '
            || m.container_id || ' on ' || m.moved_on
            || ' after it expired on ' || cc.expires_on
        FROM chemical_movements m
        JOIN chemical_containers cc ON cc.id = m.container_id
        WHERE m.kind = 'dispense' AND cc.expires_on IS NOT NULL
          AND m.moved_on > cc.expires_on
        """,
    ),
    (
        "chemical container quantity",
        """
        SELECT 'container ' || id || ' is ' || status || ' holding '
            || quantity || ' of ' || initial_quantity
        FROM chemical_containers
        WHERE quantity > initial_quantity
           OR (status IN ('empty', 'disposed') AND quantity != 0)
        """,
    ),
    (
        "chemical drain disposal",
        """
        SELECT 'movement ' || m.id || ' sent ' || c.hazard_class
            || ' chemical ' || c.code || ' to drain'
        FROM chemical_movements m
        JOIN chemical_containers cc ON cc.id = m.container_id
        JOIN chemicals c ON c.code = cc.chemical_code
        WHERE m.kind = 'dispose' AND m.method = 'diluted-drain'
          AND c.hazard_class != 'general'
        """,
    ),
    (
        "pest inspection catch",
        """
        SELECT 'inspection ' || id || ' is ' || result || ' with catch '
            || catch_count || ' pest ' || COALESCE(pest_code, 'none')
        FROM pest_inspections
        WHERE (result = 'catch'
               AND (catch_count < 1 OR pest_code IS NULL))
           OR (result != 'catch' AND catch_count != 0)
           OR (result IN ('damaged', 'missing')
               AND pest_code IS NOT NULL)
        """,
    ),
    (
        "pest sighting closure",
        """
        SELECT 'sighting ' || id || ' closed by '
            || COALESCE(closed_by, 'nobody') || ' on '
            || COALESCE(closed_on, 'never') || ' reported '
            || reported_on || ' by ' || reported_by
        FROM pest_sightings
        WHERE (status = 'closed'
               AND (closed_by IS NULL OR closed_on IS NULL
                    OR resolution = '' OR closed_on < reported_on
                    OR (severity IN ('high', 'critical')
                        AND closed_by = reported_by)))
           OR (status != 'closed' AND closed_on IS NOT NULL)
        """,
    ),
    (
        "pest treatment chemical",
        """
        SELECT 'treatment ' || t.id || ' (' || t.method || ') names '
            || COALESCE(t.chemical_code, 'no chemical')
        FROM pest_treatments t
        LEFT JOIN chemicals c ON c.code = t.chemical_code
        WHERE (t.method IN ('spraying', 'fumigation')
               AND t.chemical_code IS NULL)
           OR (t.method IN ('proofing', 'trapping', 'sanitation')
               AND t.chemical_code IS NOT NULL)
           OR (t.chemical_code IS NOT NULL
               AND c.hazard_class NOT IN ('toxic', 'environmental',
                                          'general'))
        """,
    ),
    (
        "pest monitor inspection window",
        """
        SELECT 'inspection ' || i.id || ' on ' || i.inspected_on
            || ' is outside monitor ' || m.code || ' life '
            || m.installed_on || ' to '
            || COALESCE(m.removed_on, 'present')
        FROM pest_inspections i
        JOIN pest_monitors m ON m.code = i.monitor_code
        WHERE i.inspected_on < m.installed_on
           OR (m.removed_on IS NOT NULL
               AND i.inspected_on > m.removed_on)
        """,
    ),
    (
        "waste contamination outcome",
        """
        SELECT 'collection ' || c.id || ' accepted at '
            || c.contamination_percent || '% over the '
            || s.contamination_limit_percent || '% limit of '
            || s.code
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        JOIN waste_streams s ON s.code = b.stream_code
        WHERE c.outcome = 'accepted'
          AND c.contamination_percent
              > s.contamination_limit_percent
        """,
    ),
    (
        "waste manifest and licence",
        """
        SELECT 'collection ' || c.id || ' (' || s.category
            || ') manifest ' || COALESCE(NULLIF(c.manifest_ref, ''),
                                         'missing')
            || ' contractor ' || c.contractor_code
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        JOIN waste_streams s ON s.code = b.stream_code
        JOIN waste_contractors w ON w.code = c.contractor_code
        WHERE s.category IN ('hazardous', 'clinical')
          AND (c.manifest_ref = '' OR w.licensed_hazardous = 0
               OR (w.licence_expires_on IS NOT NULL
                   AND w.licence_expires_on < c.collected_on))
        """,
    ),
    (
        "waste overfill reason",
        """
        SELECT 'collection ' || c.id || ' weighed ' || c.weight_kg
            || ' kg over bin ' || b.code || ' capacity '
            || b.capacity_kg || ' kg with no overfill reason'
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        WHERE c.weight_kg > b.capacity_kg AND c.overfill_reason = ''
        """,
    ),
    (
        "waste bin collection window",
        """
        SELECT 'collection ' || c.id || ' on ' || c.collected_on
            || ' is outside bin ' || b.code || ' life '
            || b.installed_on || ' to '
            || COALESCE(b.removed_on, 'present')
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        WHERE c.collected_on < b.installed_on
           OR (b.removed_on IS NOT NULL
               AND c.collected_on > b.removed_on)
        """,
    ),
    (
        "lab custody order",
        """
        SELECT 'sample ' || code || ' is ' || status || ' collected '
            || collected_on || ' received '
            || COALESCE(received_on, 'never') || ' analysis '
            || COALESCE(analysis_started_on, 'never') || ' reported '
            || COALESCE(reported_on, 'never')
        FROM lab_samples
        WHERE (received_on IS NOT NULL AND received_on < collected_on)
           OR (analysis_started_on IS NOT NULL
               AND (received_on IS NULL
                    OR analysis_started_on < received_on))
           OR (reported_on IS NOT NULL
               AND (analysis_started_on IS NULL
                    OR reported_on < analysis_started_on))
           OR (rejected_on IS NOT NULL AND rejected_on < collected_on)
        """,
    ),
    (
        "lab result sample state",
        """
        SELECT 'sample ' || s.code || ' is ' || s.status
            || ' with result flag ' || COALESCE(r.flag, 'none')
        FROM lab_samples s
        LEFT JOIN lab_results r ON r.sample_code = s.code
        WHERE (s.status = 'reported' AND r.id IS NULL)
           OR (s.status != 'reported' AND r.id IS NOT NULL)
        """,
    ),
    (
        "lab critical acknowledgement",
        """
        SELECT 'result ' || id || ' is ' || flag || ' acknowledged by '
            || COALESCE(acknowledged_by, 'nobody') || ' reported by '
            || reported_by
        FROM lab_results
        WHERE acknowledged_by IS NOT NULL
          AND (acknowledged_by = reported_by
               OR flag NOT IN ('critical-low', 'critical-high')
               OR acknowledged_on < reported_on)
        """,
    ),
    (
        "lab recollection link",
        """
        SELECT 'sample ' || s.code || ' recollects ' || s.recollect_of
            || ' which is ' || o.status || ' for analyte '
            || o.analyte_code || ' on order ' || o.order_code
        FROM lab_samples s
        JOIN lab_samples o ON o.code = s.recollect_of
        WHERE o.status != 'rejected'
           OR o.analyte_code != s.analyte_code
           OR o.order_code != s.order_code
           OR s.collected_on < o.rejected_on
        """,
    ),
    (
        "lab order completion",
        """
        SELECT 'order ' || o.code || ' is ' || o.status || ' with '
            || SUM(CASE WHEN s.status IN ('collected', 'received',
                    'in_analysis') THEN 1 ELSE 0 END) || ' pending and '
            || SUM(CASE WHEN s.status = 'reported' THEN 1 ELSE 0 END)
            || ' reported sample(s)'
        FROM lab_orders o
        JOIN lab_samples s ON s.order_code = o.code
        GROUP BY o.code, o.status
        HAVING (o.status = 'completed'
                AND (SUM(CASE WHEN s.status IN ('collected',
                        'received', 'in_analysis')
                        THEN 1 ELSE 0 END) > 0
                     OR SUM(CASE WHEN s.status = 'reported'
                        THEN 1 ELSE 0 END) = 0))
            OR (o.status = 'cancelled'
                AND SUM(CASE WHEN s.status IN ('in_analysis',
                        'reported') THEN 1 ELSE 0 END) > 0)
        """,
    ),
    (
        "dive plan team shape",
        """
        SELECT 'plan ' || p.code || ' is ' || p.status || ' with '
            || SUM(CASE WHEN m.role = 'diver' THEN 1 ELSE 0 END)
            || ' diver(s), '
            || SUM(CASE WHEN m.role = 'buddy' THEN 1 ELSE 0 END)
            || ' buddy(ies), '
            || SUM(CASE WHEN m.role = 'supervisor' THEN 1 ELSE 0 END)
            || ' supervisor(s)'
        FROM dive_plans p
        LEFT JOIN dive_team_members m ON m.plan_code = p.code
        WHERE p.status IN ('approved', 'in_water', 'completed')
        GROUP BY p.code, p.status
        HAVING SUM(CASE WHEN m.role = 'diver' THEN 1 ELSE 0 END) < 1
            OR SUM(CASE WHEN m.role = 'buddy' THEN 1 ELSE 0 END) < 1
            OR SUM(CASE WHEN m.role = 'supervisor' THEN 1 ELSE 0 END) != 1
        """,
    ),
    (
        "dive team certification",
        """
        SELECT 'keeper ' || m.keeper_code || ' is ' || m.role
            || ' on plan ' || p.code || ' planned ' || p.planned_on
            || ' with cert ' || k.dive_cert_level || ' expiring '
            || COALESCE(k.dive_cert_expires_on, 'never')
        FROM dive_team_members m
        JOIN dive_plans p ON p.code = m.plan_code
        JOIN keepers k ON k.code = m.keeper_code
        WHERE p.status IN ('approved', 'in_water', 'completed')
          AND (k.dive_cert_level = 'none'
               OR k.dive_cert_expires_on IS NULL
               OR k.dive_cert_expires_on < p.planned_on
               OR (m.role = 'supervisor'
                   AND (k.dive_cert_level NOT IN ('rescue', 'divemaster')
                        OR k.first_aid_expires_on IS NULL
                        OR k.first_aid_expires_on < p.planned_on)))
        """,
    ),
    (
        "dive checklist complete",
        """
        SELECT 'plan ' || p.code || ' is ' || p.status || ' with '
            || COUNT(c.item) || ' of 8 checklist items signed'
        FROM dive_plans p
        LEFT JOIN dive_checks c ON c.plan_code = p.code
        WHERE p.status IN ('approved', 'in_water', 'completed')
        GROUP BY p.code, p.status
        HAVING COUNT(c.item) < 8
        """,
    ),
    (
        "dive cylinder pressure",
        """
        SELECT 'plan ' || plan_code || ' keeper ' || keeper_code
            || ' started ' || start_bar || ' bar ended '
            || COALESCE(end_bar, -1) || ' bar'
        FROM dive_cylinder_use
        WHERE start_bar < 180
           OR (end_bar IS NOT NULL AND end_bar > start_bar)
        """,
    ),
    (
        "dive plan approver",
        """
        SELECT 'plan ' || p.code || ' approved by ' || p.approved_by
            || ' who is also its supervisor'
        FROM dive_plans p
        JOIN dive_team_members m ON m.plan_code = p.code
            AND m.role = 'supervisor'
        WHERE p.approved_by IS NOT NULL
          AND p.approved_by = m.keeper_code
        """,
    ),
    (
        "enrichment slot session",
        """
        SELECT 'slot ' || s.id || ' is ' || s.status
            || ' with session ' || COALESCE(s.session_id, -1)
            || ' item ' || COALESCE(es.item_code, 'none')
        FROM enrichment_slots s
        LEFT JOIN enrichment_sessions es ON es.id = s.session_id
        WHERE (s.status = 'done'
               AND (s.session_id IS NULL OR es.item_code != s.item_code))
           OR (s.status != 'done' AND s.session_id IS NOT NULL)
        """,
    ),
    (
        "enrichment variety window",
        """
        SELECT 'plan ' || a.plan_code || ' item ' || a.item_code
            || ' scheduled ' || a.scheduled_on || ' and '
            || b.scheduled_on || ' inside a '
            || p.variety_window_days || '-day window'
        FROM enrichment_slots a
        JOIN enrichment_slots b
          ON b.plan_code = a.plan_code AND b.item_code = a.item_code
         AND b.id > a.id
        JOIN enrichment_plans p ON p.code = a.plan_code
        WHERE a.status IN ('scheduled', 'done')
          AND b.status IN ('scheduled', 'done')
          AND ABS(julianday(a.scheduled_on)
                  - julianday(b.scheduled_on))
              < p.variety_window_days
        """,
    ),
    (
        "enrichment slot approval",
        """
        SELECT 'slot ' || s.id || ' puts item ' || s.item_code
            || ' in tank ' || p.tank_code
            || ' with no approved resident species'
        FROM enrichment_slots s
        JOIN enrichment_plans p ON p.code = s.plan_code
        WHERE s.status = 'scheduled'
          AND NOT EXISTS (
              SELECT 1 FROM enrichment_approvals a
              JOIN specimens sp ON sp.species_code = a.species_code
              WHERE a.item_code = s.item_code
                AND a.status = 'approved'
                AND sp.tank_code = p.tank_code
                AND sp.status IN ('resident', 'quarantine'))
        """,
    ),
    (
        "enrichment slot plan window",
        """
        SELECT 'slot ' || s.id || ' scheduled ' || s.scheduled_on
            || ' before plan ' || p.code || ' starts ' || p.starts_on
        FROM enrichment_slots s
        JOIN enrichment_plans p ON p.code = s.plan_code
        WHERE s.scheduled_on < p.starts_on
        """,
    ),
    (
        "habitat salinity fit",
        """
        SELECT 'feature ' || f.code || ' (' || f.kind
            || ') does not fit ' || t.salinity_class
            || ' tank ' || f.tank_code
        FROM habitat_features f
        JOIN tanks t ON t.code = f.tank_code
        WHERE f.status != 'removed'
          AND ((f.kind = 'planting' AND t.salinity_class = 'marine')
               OR (f.kind = 'macroalgae-bed'
                   AND t.salinity_class = 'fresh')
               OR (f.kind = 'coral-structure'
                   AND t.salinity_class != 'marine'))
        """,
    ),
    (
        "habitat coverage cap",
        """
        SELECT 'tank ' || tank_code || ' habitat coverage '
            || ROUND(SUM(coverage_percent), 1) || '% exceeds 100%'
        FROM habitat_features
        WHERE status IN ('active', 'quarantined')
        GROUP BY tank_code
        HAVING SUM(coverage_percent) > 100.001
        """,
    ),
    (
        "habitat inspection window",
        """
        SELECT 'inspection ' || i.id || ' on ' || i.inspected_on
            || ' is outside feature ' || f.code || ' life '
            || COALESCE(f.installed_on, 'uninstalled') || ' to '
            || COALESCE(f.removed_on, 'present')
        FROM habitat_inspections i
        JOIN habitat_features f ON f.code = i.feature_code
        WHERE f.installed_on IS NULL
           OR i.inspected_on < f.installed_on
           OR (f.removed_on IS NOT NULL
               AND i.inspected_on > f.removed_on)
        """,
    ),
    (
        "habitat work window",
        """
        SELECT 'work ' || w.id || ' (' || w.kind || ') scheduled '
            || w.scheduled_on || ' completed '
            || COALESCE(w.completed_on, 'never')
            || ' on feature ' || f.code || ' (' || f.status || ')'
        FROM habitat_work w
        JOIN habitat_features f ON f.code = w.feature_code
        WHERE f.installed_on IS NULL
           OR w.scheduled_on < f.installed_on
           OR (w.status = 'done' AND w.kind = 'remove'
               AND (f.status != 'removed'
                    OR f.removed_on != w.completed_on))
           OR (w.status = 'scheduled' AND f.status = 'removed')
        """,
    ),
    (
        "education session capacity",
        """
        SELECT 'session ' || s.id || ' has ' || SUM(b.children + b.adults)
            || ' booked over capacity ' || s.capacity
        FROM education_sessions s
        JOIN education_bookings b ON b.session_id = s.id
            AND b.status IN ('booked', 'checked-in')
        GROUP BY s.id, s.capacity
        HAVING SUM(b.children + b.adults) > s.capacity
        """,
    ),
    (
        "education booking arithmetic",
        """
        SELECT 'booking ' || b.id || ' fee ' || b.fee_cents
            || ' does not match party ' || (b.children + b.adults)
            || ' x ' || p.fee_cents || ' (status ' || b.status || ')'
        FROM education_bookings b
        JOIN education_sessions s ON s.id = b.session_id
        JOIN education_programmes p ON p.code = s.programme_code
        WHERE (b.status IN ('booked', 'checked-in', 'completed')
               AND b.fee_cents != (b.children + b.adults) * p.fee_cents)
           OR (b.status IN ('waitlisted', 'cancelled', 'no-show')
               AND b.fee_cents != 0)
           OR COALESCE(b.attended_children, 0) > b.children
           OR COALESCE(b.attended_adults, 0) > b.adults
        """,
    ),
    (
        "education educator overlap",
        """
        SELECT 'educator ' || a.educator_code || ' leads sessions '
            || a.id || ' and ' || b.id || ' overlapping on '
            || a.session_on
        FROM education_sessions a
        JOIN education_sessions b
          ON b.educator_code = a.educator_code
         AND b.session_on = a.session_on AND b.id > a.id
        WHERE a.status IN ('scheduled', 'checked-in')
          AND b.status IN ('scheduled', 'checked-in')
          AND a.start_minute < b.start_minute + b.duration_minutes
          AND b.start_minute < a.start_minute + a.duration_minutes
        """,
    ),
    (
        "education venue and ratio",
        """
        SELECT 'session ' || s.id || ' tank ' || s.tank_code
            || ' is not in exhibit ' || s.exhibit_code
        FROM education_sessions s
        JOIN tanks t ON t.code = s.tank_code
        WHERE t.exhibit_code != s.exhibit_code
        """,
    ),
    (
        "education booking fit",
        """
        SELECT 'booking ' || b.id || ' (' || b.children || ' children, '
            || b.adults || ' adults, ages '
            || COALESCE(b.youngest_age, -1) || '-'
            || COALESCE(b.oldest_age, -1) || ') does not fit programme '
            || p.code
        FROM education_bookings b
        JOIN education_sessions s ON s.id = b.session_id
        JOIN education_programmes p ON p.code = s.programme_code
        WHERE b.status IN ('booked', 'waitlisted', 'checked-in',
                           'completed')
          AND ((b.children > 0
                AND (b.youngest_age < p.age_min
                     OR b.oldest_age > p.age_max
                     OR b.adults * p.max_children_per_adult < b.children))
               OR (p.audience = 'adult' AND b.children > 0)
               OR (p.audience IN ('school', 'family')
                   AND b.children = 0))
        """,
    ),
    (
        "education feedback state",
        """
        SELECT 'feedback ' || f.id || ' on session ' || s.id
            || ' which is ' || s.status
        FROM education_feedback f
        JOIN education_sessions s ON s.id = f.session_id
        WHERE s.status != 'completed'
           OR f.recorded_on < s.session_on
        """,
    ),
    (
        "education attendance totals",
        """
        SELECT 'session ' || s.id || ' attendance '
            || s.attendance_children || '+' || s.attendance_adults
            || ' does not match its completed bookings'
        FROM education_sessions s
        LEFT JOIN education_bookings b ON b.session_id = s.id
            AND b.status = 'completed'
        WHERE s.status = 'completed'
        GROUP BY s.id, s.attendance_children, s.attendance_adults
        HAVING s.attendance_children
                   != COALESCE(SUM(b.attended_children), 0)
            OR s.attendance_adults
                   != COALESCE(SUM(b.attended_adults), 0)
        """,
    ),
    (
        "feedback priority derivation",
        """
        SELECT 'case ' || code || ' (' || category || ', rating '
            || rating || ') has priority ' || priority
            || ' below its derived floor'
        FROM feedback_cases
        WHERE (category IN ('safety', 'accessibility')
               AND priority != 'urgent')
           OR (category NOT IN ('safety', 'accessibility')
               AND rating <= 2 AND priority NOT IN ('high', 'urgent'))
           OR (category NOT IN ('safety', 'accessibility')
               AND rating = 3 AND priority = 'low')
        """,
    ),
    (
        "feedback sla date",
        """
        SELECT 'case ' || code || ' SLA due ' || sla_due_on
            || ' does not follow priority ' || priority
            || ' from ' || reported_on
        FROM feedback_cases
        WHERE reopened_count = 0
          AND sla_due_on != date(reported_on,
              CASE priority
                  WHEN 'urgent' THEN '+1 days'
                  WHEN 'high' THEN '+3 days'
                  WHEN 'normal' THEN '+7 days'
                  ELSE '+14 days' END)
        """,
    ),
    (
        "feedback resolution response",
        """
        SELECT 'case ' || c.code || ' is ' || c.status
            || ' with no response on record'
        FROM feedback_cases c
        WHERE c.status IN ('resolved', 'closed')
          AND NOT EXISTS (
              SELECT 1 FROM feedback_responses r
              WHERE r.case_code = c.code)
        """,
    ),
    (
        "feedback compensation approval",
        """
        SELECT 'case ' || code || ' compensation ' || compensation_cents
            || ' approved by ' || COALESCE(compensation_approved_by, 'nobody')
            || ' for assignee ' || COALESCE(assignee_code, 'nobody')
        FROM feedback_cases
        WHERE compensation_cents > 5000
          AND (compensation_approved_by IS NULL
               OR compensation_approved_by = assignee_code)
        """,
    ),
    (
        "feedback safety closure link",
        """
        SELECT 'safety case ' || code || ' closed with no incident'
            || ' link or reference'
        FROM feedback_cases
        WHERE category = 'safety' AND status = 'closed'
          AND safety_incident_code IS NULL AND safety_reference = ''
        """,
    ),
    (
        "feedback response window",
        """
        SELECT 'response ' || r.id || ' on ' || r.responded_on
            || ' is outside case ' || c.code || ' life '
            || c.reported_on || ' to ' || COALESCE(c.closed_on, 'open')
        FROM feedback_responses r
        JOIN feedback_cases c ON c.code = r.case_code
        WHERE r.responded_on < c.reported_on
           OR (c.closed_on IS NOT NULL AND c.reopened_count = 0
               AND r.responded_on > c.closed_on)
        """,
    ),
    (
        "feedback event link exhibit",
        """
        SELECT 'case ' || c.code || ' links event ' || c.event_code
            || ' in exhibit ' || e.exhibit_code
            || ' but names exhibit ' || c.exhibit_code
        FROM feedback_cases c
        JOIN events e ON e.code = c.event_code
        WHERE c.exhibit_code IS NOT NULL
          AND e.exhibit_code IS NOT NULL
          AND e.exhibit_code != c.exhibit_code
        """,
    ),
    (
        "hire booking arithmetic",
        """
        SELECT 'booking ' || code || ' total ' || total_cents
            || ' != fee ' || hire_fee_cents || ' - discount '
            || discount_cents || ' + add-ons ' || addons_cents
            || ' or deposit due ' || deposit_due_cents
        FROM hire_bookings
        WHERE total_cents
                  != hire_fee_cents - discount_cents + addons_cents
           OR deposit_due_cents != (total_cents + 3) / 4
           OR addons_cents != COALESCE((
                  SELECT SUM(total_cents) FROM hire_addons
                  WHERE booking_code = hire_bookings.code), 0)
        """,
    ),
    (
        "hire booking capacity",
        """
        SELECT 'booking ' || b.code || ' has ' || b.guests
            || ' guests over the ' || b.layout || ' capacity of '
            || b.space_code
        FROM hire_bookings b
        JOIN hire_spaces s ON s.code = b.space_code
        WHERE b.guests > CASE WHEN b.layout = 'standing'
                              THEN s.standing_capacity
                              ELSE s.seated_capacity END
           OR (b.actual_guests IS NOT NULL AND b.actual_guests >
               CASE WHEN b.layout = 'standing'
                    THEN s.standing_capacity
                    ELSE s.seated_capacity END)
        """,
    ),
    (
        "hire booking overlap",
        """
        SELECT 'bookings ' || a.code || ' and ' || b.code
            || ' overlap in ' || a.space_code || ' on ' || a.event_on
        FROM hire_bookings a
        JOIN hire_bookings b
          ON b.space_code = a.space_code AND b.event_on = a.event_on
         AND b.code > a.code
        JOIN hire_spaces s ON s.code = a.space_code
        WHERE a.status IN ('confirmed', 'completed', 'no-show')
          AND b.status IN ('confirmed', 'completed', 'no-show')
          AND a.start_minutes - s.setup_minutes
              < b.end_minutes + s.teardown_minutes
          AND b.start_minutes - s.setup_minutes
              < a.end_minutes + s.teardown_minutes
        """,
    ),
    (
        "hire confirmed deposit",
        """
        SELECT 'booking ' || code || ' is ' || status
            || ' with deposit ' || deposit_paid_cents || ' of '
            || deposit_due_cents || ' cents'
        FROM hire_bookings
        WHERE status IN ('confirmed', 'completed', 'no-show')
          AND deposit_paid_cents < deposit_due_cents
        """,
    ),
    (
        "hire after-hours duty manager",
        """
        SELECT 'booking ' || code || ' runs after hours with no'
            || ' duty manager'
        FROM hire_bookings
        WHERE status IN ('confirmed', 'completed', 'no-show')
          AND (start_minutes < 480 OR end_minutes > 1080)
          AND duty_manager_code IS NULL
        """,
    ),
    (
        "hire addon guests and escort",
        """
        SELECT 'add-on ' || a.id || ' (' || a.kind || ' x' || a.quantity
            || ') breaks the guest or escort rule on booking '
            || a.booking_code
        FROM hire_addons a
        JOIN hire_bookings b ON b.code = a.booking_code
        WHERE (a.kind IN ('catering', 'encounter', 'tour')
               AND a.quantity > b.guests)
           OR (a.kind IN ('encounter', 'tour')
               AND (a.keeper_code IS NULL
                    OR a.keeper_code = b.duty_manager_code))
           OR a.total_cents != a.quantity * a.unit_cents
        """,
    ),
    (
        "hire refund within paid",
        """
        SELECT 'booking ' || code || ' refund ' || refund_cents
            || ' exceeds paid '
            || (deposit_paid_cents + balance_paid_cents)
        FROM hire_bookings
        WHERE refund_cents > deposit_paid_cents + balance_paid_cents
           OR deposit_paid_cents + balance_paid_cents > total_cents
        """,
    ),
    (
        "media fee derivation",
        """
        SELECT 'permit ' || code || ' (' || kind || ', crew '
            || crew_size || ') fee ' || fee_cents
            || ' does not follow the rate card'
        FROM media_requests
        WHERE fee_cents != (
            SELECT base + extra + drone_fee
                   + CASE WHEN start_minutes < 480 OR end_minutes > 1080
                          THEN (base + extra + drone_fee) / 2 ELSE 0 END
            FROM (SELECT
                CASE kind WHEN 'news' THEN 0
                          WHEN 'educational' THEN 5000
                          WHEN 'photography' THEN 10000
                          WHEN 'social' THEN 15000
                          WHEN 'documentary' THEN 25000
                          ELSE 50000 END AS base,
                MAX(0, crew_size - 5) * 2000 AS extra,
                drone * 10000 AS drone_fee)
        )
        """,
    ),
    (
        "media approval gates",
        """
        SELECT 'permit ' || code || ' is ' || status
            || ' without escort, welfare sign-off or insurance'
        FROM media_requests
        WHERE status IN ('approved', 'scheduled', 'completed')
          AND (escort_code IS NULL
               OR ((flash = 1 OR night_work = 1
                    OR animal_interaction = 1 OR drone = 1)
                   AND welfare_approved_by IS NULL)
               OR (kind IN ('commercial', 'documentary', 'social',
                            'photography')
                   AND (insurance_reference = ''
                        OR insurance_expiry_on IS NULL
                        OR insurance_expiry_on < shoot_on)))
        """,
    ),
    (
        "media shoot overlap",
        """
        SELECT 'permits ' || a.code || ' and ' || b.code
            || ' overlap in exhibit ' || a.exhibit_code
            || ' on ' || a.shoot_on
        FROM media_requests a
        JOIN media_requests b
          ON b.exhibit_code = a.exhibit_code
         AND b.shoot_on = a.shoot_on AND b.code > a.code
        WHERE a.exhibit_code IS NOT NULL
          AND a.status IN ('approved', 'scheduled', 'completed')
          AND b.status IN ('approved', 'scheduled', 'completed')
          AND a.start_minutes < b.end_minutes
          AND b.start_minutes < a.end_minutes
        """,
    ),
    (
        "media fee settlement",
        """
        SELECT 'permit ' || code || ' is ' || status || ' with paid '
            || paid_cents || ' against fee ' || fee_cents
            || ' (waived ' || fee_waived || ')'
        FROM media_requests
        WHERE paid_cents > fee_cents
           OR (fee_waived = 1 AND paid_cents != 0)
           OR (status IN ('scheduled', 'completed')
               AND fee_waived = 0 AND paid_cents < fee_cents)
           OR refund_cents > paid_cents
        """,
    ),
    (
        "media footage duty",
        """
        SELECT 'permit ' || code || ' (' || kind || ') completed'
            || ' with footage due ' || COALESCE(footage_due_on, 'unset')
        FROM media_requests
        WHERE status = 'completed'
          AND ((kind IN ('documentary', 'commercial', 'social')
                AND (footage_due_on IS NULL
                     OR footage_due_on != date(shoot_on, '+30 days')))
               OR (kind NOT IN ('documentary', 'commercial', 'social')
                   AND footage_due_on IS NOT NULL))
        """,
    ),
    (
        "media tank exhibit match",
        """
        SELECT 'permit ' || m.code || ' names tank ' || m.tank_code
            || ' in exhibit ' || t.exhibit_code || ' but exhibit '
            || m.exhibit_code
        FROM media_requests m
        JOIN tanks t ON t.code = m.tank_code
        WHERE m.exhibit_code IS NOT NULL
          AND t.exhibit_code != m.exhibit_code
        """,
    ),
    (
        "insurance policy overlap",
        """
        SELECT 'active ' || a.kind || ' policies ' || a.code
            || ' and ' || b.code || ' overlap'
        FROM insurance_policies a
        JOIN insurance_policies b
          ON b.kind = a.kind AND b.code > a.code
        WHERE a.status = 'active' AND b.status = 'active'
          AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on
        """,
    ),
    (
        "insurance premium schedule",
        """
        SELECT 'policy ' || p.code || ' installments sum to '
            || COALESCE(SUM(i.amount_cents), 0)
            || ' against premium ' || p.premium_cents
        FROM insurance_policies p
        LEFT JOIN premium_installments i ON i.policy_code = p.code
        GROUP BY p.code
        HAVING COALESCE(SUM(i.amount_cents), 0) != p.premium_cents
            OR COUNT(i.id) != p.installment_count
        """,
    ),
    (
        "insurance claim period and coverage",
        """
        SELECT 'claim ' || c.code || ' (' || c.loss_kind
            || ') does not fit policy ' || p.code || ' (' || p.kind
            || ', ' || p.starts_on || '..' || p.ends_on || ')'
        FROM insurance_claims c
        JOIN insurance_policies p ON p.code = c.policy_code
        WHERE c.occurred_on < p.starts_on OR c.occurred_on > p.ends_on
           OR (p.kind = 'public-liability'
               AND c.loss_kind NOT IN ('visitor-injury', 'third-party',
                                       'property-damage'))
           OR (p.kind = 'employer-liability'
               AND c.loss_kind != 'staff-injury')
           OR (p.kind = 'property'
               AND c.loss_kind NOT IN ('property-damage',
                                       'equipment-damage'))
           OR (p.kind = 'livestock' AND c.loss_kind != 'animal-loss')
           OR (p.kind = 'equipment'
               AND c.loss_kind != 'equipment-damage')
           OR (p.kind = 'business-interruption'
               AND c.loss_kind != 'business-interruption')
           OR (p.kind = 'cyber' AND c.loss_kind != 'data-breach')
        """,
    ),
    (
        "insurance claim approval arithmetic",
        """
        SELECT 'claim ' || c.code || ' approved '
            || c.approved_cents || ' breaks the limit/deductible'
            || ' arithmetic on policy ' || p.code
        FROM insurance_claims c
        JOIN insurance_policies p ON p.code = c.policy_code
        WHERE c.status IN ('approved', 'settled')
          AND (c.approved_cents <= 0
               OR c.approved_cents > c.claimed_cents
               OR c.approved_cents
                  > p.coverage_limit_cents - p.deductible_cents
               OR c.paid_cents > c.approved_cents
               OR (c.status = 'settled'
                   AND c.paid_cents != c.approved_cents))
        """,
    ),
    (
        "insurance claim incident link",
        """
        SELECT 'claim ' || c.code || ' disagrees with incident '
            || c.incident_id
        FROM insurance_claims c
        JOIN incidents i ON i.id = c.incident_id
        WHERE i.occurred_on != c.occurred_on
        """,
    ),
    (
        "grant tranche schedule",
        """
        SELECT 'grant ' || g.code || ' tranches sum to '
            || COALESCE(SUM(t.amount_cents), 0)
            || ' against award ' || g.awarded_cents
        FROM grants g
        LEFT JOIN grant_tranches t ON t.grant_code = g.code
        WHERE g.awarded_cents IS NOT NULL
        GROUP BY g.code
        HAVING COALESCE(SUM(t.amount_cents), 0) != g.awarded_cents
        """,
    ),
    (
        "grant expense period and eligibility",
        """
        SELECT 'grant expense ' || e.id || ' (' || e.category
            || ' on ' || e.spent_on || ') does not fit grant '
            || g.code || ' (' || g.purpose || ', ' || g.starts_on
            || '..' || g.ends_on || ')'
        FROM grant_expenses e
        JOIN grants g ON g.code = e.grant_code
        WHERE e.spent_on < g.starts_on OR e.spent_on > g.ends_on
           OR (g.purpose = 'research'
               AND e.category IN ('construction',
                                  'education-materials'))
           OR (g.purpose = 'conservation'
               AND e.category IN ('construction', 'lab',
                                  'education-materials'))
           OR (g.purpose = 'education'
               AND e.category IN ('animals', 'fieldwork', 'lab',
                                  'construction'))
           OR (g.purpose = 'capital'
               AND e.category IN ('staff', 'animals', 'fieldwork',
                                  'lab', 'education-materials',
                                  'travel'))
        """,
    ),
    (
        "grant spending within receipts and match",
        """
        SELECT 'grant ' || g.code || ' spent '
            || COALESCE((SELECT SUM(amount_cents)
                         FROM grant_expenses
                         WHERE grant_code = g.code), 0)
            || ' beyond money received plus match'
        FROM grants g
        WHERE COALESCE((SELECT SUM(amount_cents) FROM grant_expenses
                        WHERE grant_code = g.code), 0)
              > COALESCE((SELECT SUM(received_cents)
                          FROM grant_tranches
                          WHERE grant_code = g.code), 0)
                + COALESCE((SELECT SUM(match_cents)
                            FROM grant_expenses
                            WHERE grant_code = g.code), 0)
        """,
    ),
    (
        "grant closed obligations",
        """
        SELECT 'closed grant ' || g.code || ' still has pending '
            || 'milestones or reports, unmet match or unreturned '
            || 'unspent money'
        FROM grants g
        WHERE g.status = 'closed'
          AND (EXISTS (SELECT 1 FROM grant_milestones m
                       WHERE m.grant_code = g.code
                         AND m.status = 'pending')
               OR EXISTS (SELECT 1 FROM grant_reports r
                          WHERE r.grant_code = g.code
                            AND r.status = 'pending')
               OR COALESCE((SELECT SUM(match_cents)
                            FROM grant_expenses
                            WHERE grant_code = g.code), 0)
                  < (g.awarded_cents * g.match_percent + 99) / 100
               OR g.returned_cents
                  > COALESCE((SELECT SUM(received_cents)
                              FROM grant_tranches
                              WHERE grant_code = g.code), 0)
                    - COALESCE((SELECT SUM(amount_cents)
                                FROM grant_expenses
                                WHERE grant_code = g.code), 0))
        """,
    ),
    (
        "rescue tank isolation",
        """
        SELECT 'tank ' || a.tank_code || ' holds live rescue cases '
            || a.code || ' and ' || b.code
        FROM rescue_cases a
        JOIN rescue_cases b
          ON b.tank_code = a.tank_code AND b.code > a.code
        WHERE a.status IN ('admitted', 'in-rehab', 'release-ready')
          AND b.status IN ('admitted', 'in-rehab', 'release-ready')
        """,
    ),
    (
        "rescue release readiness",
        """
        SELECT 'rescue case ' || c.code || ' is ' || c.status
            || ' without a qualifying assessment or permit'
        FROM rescue_cases c
        WHERE c.status IN ('release-ready', 'released')
          AND (c.release_approved_by IS NULL
               OR c.release_approved_by = c.lead_code
               OR (c.kind IN ('sea-turtle', 'seal', 'dolphin',
                              'whale')
                   AND c.status = 'released'
                   AND c.permit_reference = '')
               OR NOT EXISTS (
                   SELECT 1 FROM rescue_assessments a
                   WHERE a.case_code = c.code AND a.total >= 16
                     AND a.body_condition >= 3 AND a.mobility >= 3
                     AND a.feeding >= 3 AND a.behaviour >= 3))
        """,
    ),
    (
        "rescue sighting after release",
        """
        SELECT 'sighting ' || s.id || ' predates release of case '
            || s.case_code
        FROM rescue_sightings s
        JOIN rescue_cases c ON c.code = s.case_code
        WHERE c.status != 'released' OR s.sighted_on < c.closed_on
        """,
    ),
    (
        "partnership exclusivity",
        """
        SELECT 'exclusive ' || a.agreement_kind || ' partnerships '
            || a.code || ' and ' || b.code || ' overlap'
        FROM partnerships a
        JOIN partnerships b
          ON b.agreement_kind = a.agreement_kind AND b.code > a.code
        WHERE a.exclusive = 1 AND b.exclusive = 1
          AND a.status IN ('active', 'suspended')
          AND b.status IN ('active', 'suspended')
          AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on
        """,
    ),
    (
        "partnership obligation and contribution term",
        """
        SELECT 'partnership ' || p.code || ' has an obligation or '
            || 'contribution outside its term'
        FROM partnerships p
        WHERE EXISTS (SELECT 1 FROM partnership_obligations o
                      WHERE o.partnership_code = p.code
                        AND (o.due_on < p.starts_on
                             OR o.due_on > p.ends_on))
           OR EXISTS (SELECT 1 FROM partnership_contributions c
                      WHERE c.partnership_code = p.code
                        AND (c.due_on < p.starts_on
                             OR c.due_on > p.ends_on))
        """,
    ),
    (
        "partnership renewal chain",
        """
        SELECT 'partnership ' || p.code || ' renews ' || p.renews_code
            || ' but does not start the day after it ends'
        FROM partnerships p
        JOIN partnerships old ON old.code = p.renews_code
        WHERE p.starts_on != date(old.ends_on, '+1 day')
           OR p.partner_name != old.partner_name
        """,
    ),
    (
        "experience session capacity and supervision",
        """
        SELECT 'session ' || s.code || ' holds more guests than'
            || ' capacity or its keepers can supervise'
        FROM experience_sessions s
        JOIN experiences e ON e.code = s.experience_code
        WHERE COALESCE((SELECT SUM(party_size)
                        FROM experience_bookings b
                        WHERE b.session_code = s.code
                          AND b.status IN ('reserved',
                                           'confirmed')), 0)
                > e.capacity
           OR COALESCE((SELECT SUM(party_size)
                        FROM experience_bookings b
                        WHERE b.session_code = s.code
                          AND b.status = 'confirmed'), 0)
                > (SELECT COUNT(*)
                   FROM experience_session_keepers k
                   WHERE k.session_code = s.code)
                  * e.guests_per_keeper
        """,
    ),
    (
        "experience booking eligibility and waiver",
        """
        SELECT 'booking ' || b.code || ' breaks eligibility or'
            || ' was confirmed without a waiver'
        FROM experience_bookings b
        JOIN experience_sessions s ON s.code = b.session_code
        JOIN experiences e ON e.code = s.experience_code
        WHERE b.status != 'cancelled'
          AND (b.youngest_age < e.min_age
               OR (e.requirement != 'none'
                   AND b.requirement_met = 0)
               OR (b.status IN ('confirmed', 'attended',
                                'no-show')
                   AND e.waiver_required = 1
                   AND b.waiver_signed_on IS NULL)
               OR (b.status IN ('confirmed', 'attended',
                                'no-show')
                   AND b.paid_cents < b.total_cents))
        """,
    ),
    (
        "experience cancelled session refunds",
        """
        SELECT 'cancelled session ' || s.code || ' still has a'
            || ' live or under-refunded booking'
        FROM experience_sessions s
        JOIN experience_bookings b ON b.session_code = s.code
        WHERE s.status = 'cancelled'
          AND (b.status IN ('reserved', 'confirmed', 'waitlisted')
               OR (b.cancel_kind = 'session'
                   AND b.refund_cents < b.paid_cents))
        """,
    ),
    (
        "experience session overlap",
        """
        SELECT 'sessions ' || a.code || ' and ' || b.code
            || ' overlap in the same place'
        FROM experience_sessions a
        JOIN experience_sessions b
          ON b.session_date = a.session_date AND b.code > a.code
        JOIN experiences ea ON ea.code = a.experience_code
        JOIN experiences eb ON eb.code = b.experience_code
        WHERE a.status = 'scheduled' AND b.status = 'scheduled'
          AND ((a.tank_code IS NOT NULL
                AND a.tank_code = b.tank_code)
               OR (a.exhibit_code IS NOT NULL
                   AND a.exhibit_code = b.exhibit_code))
          AND time(a.start_time)
              < time(b.start_time,
                     '+' || eb.duration_minutes || ' minutes')
          AND time(b.start_time)
              < time(a.start_time,
                     '+' || ea.duration_minutes || ' minutes')
        """,
    ),
    (
        "access loan and equipment state",
        """
        SELECT 'equipment ' || e.code || ' is ' || e.status
            || ' but its active loans disagree'
        FROM access_equipment e
        WHERE (e.status = 'on-loan'
               AND (SELECT COUNT(*) FROM access_loans l
                    WHERE l.equipment_code = e.code
                      AND l.status = 'active') != 1)
           OR (e.status != 'on-loan'
               AND EXISTS (SELECT 1 FROM access_loans l
                           WHERE l.equipment_code = e.code
                             AND l.status = 'active'))
           OR EXISTS (SELECT 1 FROM access_loans l
                      WHERE l.equipment_code = e.code
                        AND l.charge_cents > l.deposit_cap_cents)
        """,
    ),
    (
        "quiet session clash",
        """
        SELECT 'quiet session ' || q.code || ' overlaps ' || x
        FROM quiet_sessions q
        JOIN (
            SELECT code AS x, event_date AS d, start_time AS t,
                   duration_minutes AS m, exhibit_code AS ex
            FROM events WHERE status = 'scheduled'
            UNION ALL
            SELECT s.code, s.session_date, s.start_time,
                   e.duration_minutes, s.exhibit_code
            FROM experience_sessions s
            JOIN experiences e ON e.code = s.experience_code
            WHERE s.status = 'scheduled'
            UNION ALL
            SELECT code, session_date, start_time,
                   duration_minutes, exhibit_code
            FROM quiet_sessions WHERE status = 'scheduled'
        ) ON d = q.session_date AND x != q.code
        WHERE q.status = 'scheduled'
          AND (q.exhibit_code IS NULL OR ex IS NULL
               OR q.exhibit_code = ex)
          AND time(q.start_time) < time(t, '+' || m || ' minutes')
          AND time(t) < time(q.start_time,
                             '+' || q.duration_minutes
                             || ' minutes')
        """,
    ),
    (
        "welfare profile indicators and scope",
        """
        SELECT 'welfare profile ' || p.code || ' does not carry'
            || ' exactly the five indicators or one scope'
        FROM welfare_profiles p
        WHERE (SELECT COUNT(*) FROM welfare_profile_indicators i
               WHERE i.profile_code = p.code) != 5
           OR (p.species_code IS NULL) = (p.group_label = '')
           OR (p.status = 'active' AND EXISTS (
               SELECT 1 FROM welfare_profiles q
               WHERE q.code != p.code AND q.status = 'active'
                 AND ((p.species_code IS NOT NULL
                       AND q.species_code = p.species_code)
                      OR (p.group_label != ''
                          AND lower(q.group_label)
                              = lower(p.group_label)))))
        """,
    ),
    (
        "welfare indicator assessment band and subject",
        """
        SELECT 'indicator assessment ' || a.code || ' band '
            || a.band || ' disagrees with score '
            || a.weighted_score || ' or its profile species'
        FROM welfare_indicator_assessments a
        JOIN welfare_profiles p ON p.code = a.profile_code
        LEFT JOIN specimens sp ON sp.code = a.specimen_code
        WHERE (a.band = 'good' AND (a.weighted_score < 4.2
               OR min(a.body_condition, a.behaviour, a.appetite,
                      a.social_interaction, a.environment_use) <= 1))
           OR (a.band = 'watch' AND (a.weighted_score < 3.4
               OR a.weighted_score >= 4.2
               OR min(a.body_condition, a.behaviour, a.appetite,
                      a.social_interaction, a.environment_use) <= 1))
           OR (a.band = 'concern' AND a.weighted_score < 2.6)
           OR (a.band = 'critical' AND a.weighted_score >= 2.6)
           OR (p.species_code IS NOT NULL
               AND p.species_code != COALESCE(sp.species_code,
                                              a.species_code))
           OR (a.supersedes_code IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM welfare_indicator_assessments o
               WHERE o.code = a.supersedes_code
                 AND o.profile_code = a.profile_code
                 AND o.subject_kind = a.subject_kind
                 AND COALESCE(o.specimen_code, '')
                     = COALESCE(a.specimen_code, '')
                 AND COALESCE(o.species_code, '')
                     = COALESCE(a.species_code, '')
                 AND COALESCE(o.tank_code, '')
                     = COALESCE(a.tank_code, '')
                 AND o.assessed_on <= a.assessed_on))
        """,
    ),
    (
        "welfare action plan singularity and outcome",
        """
        SELECT 'welfare plan ' || code || ' is ' || status
            || ' without its outcome, or duplicates a live plan'
        FROM welfare_action_plans
        WHERE (status = 'resolved'
               AND (outcome = '' OR resolved_on IS NULL))
           OR (status != 'resolved' AND resolved_on IS NOT NULL)
           OR (status IN ('open', 'in-progress', 'escalated')
               AND (SELECT COUNT(*) FROM welfare_action_plans q
                    WHERE q.subject_kind
                          = welfare_action_plans.subject_kind
                      AND COALESCE(q.specimen_code, '')
                          = COALESCE(
                              welfare_action_plans.specimen_code, '')
                      AND COALESCE(q.species_code, '')
                          = COALESCE(
                              welfare_action_plans.species_code, '')
                      AND COALESCE(q.tank_code, '')
                          = COALESCE(
                              welfare_action_plans.tank_code, '')
                      AND q.status IN ('open', 'in-progress',
                                       'escalated')) > 1)
        """,
    ),
    (
        "mortality review conclusion and necropsy",
        """
        SELECT 'mortality review ' || r.code || ' is ' || r.status
            || ' (' || r.classification || ', '
            || r.conservation_status || ', cluster '
            || r.cluster_deaths_14d || ') without the necropsy,'
            || ' four-eyes conclusion or preventive action it needs,'
            || ' or its snapshot disagrees with the death record'
        FROM mortality_reviews r
        JOIN mortality_records m ON m.id = r.mortality_id
        JOIN specimens sp ON sp.code = r.specimen_code
        WHERE sp.species_code != r.species_code
           OR m.specimen_code != r.specimen_code
           OR m.quantity != r.quantity
           OR r.opened_on < m.died_on
           OR (r.status = 'concluded'
               AND (r.concluded_on < r.opened_on
                    OR ((r.classification IN ('suspicious',
                                               'infectious-suspected')
                         OR r.conservation_status IN
                            ('vulnerable', 'endangered',
                             'critically-endangered',
                             'extinct-in-wild')
                         OR r.cluster_deaths_14d >= 3)
                        AND (r.necropsy_findings = ''
                             OR r.concluded_by = r.reviewer_code))
                    OR (r.cause_category = 'unknown'
                        AND r.classification IN
                            ('suspicious', 'infectious-suspected')
                        AND r.preventive_action = '')))
           OR (r.preventive_task_id IS NOT NULL
               AND r.preventive_action = '')
        """,
    ),
    (
        "water alert escalation state",
        """
        SELECT 'water alert ' || id || ' is ' || status
            || ' at escalation level ' || escalation_level
            || ' without the escalation record it needs, or a'
            || ' resolved alert still carries an open escalation'
        FROM water_alerts
        WHERE (escalation_level > 0
               AND (escalated_at IS NULL OR escalation_reason = ''))
           OR (escalation_level = 0 AND escalated_at IS NOT NULL)
        """,
    ),
    (
        "quarantine screening state",
        """
        SELECT 'quarantine case ' || q.id || ' for ' || q.specimen_code
            || ' is ' || q.status || ' but its latest ' || s.test_kind
            || ' screening is ' || s.result || ', or it carries an'
            || ' extension without the reason/keeper it needs'
        FROM quarantine_cases q
        LEFT JOIN quarantine_screenings s ON s.case_id = q.id
            AND s.test_kind IN ('visual-exam', 'fecal-exam',
                                'skin-scrape', 'bacterial-culture',
                                'viral-pcr', 'gill-biopsy')
            AND NOT EXISTS (SELECT 1 FROM quarantine_screenings s2
                            WHERE s2.case_id = q.id
                              AND s2.test_kind = s.test_kind
                              AND (s2.performed_on > s.performed_on
                                   OR (s2.performed_on = s.performed_on
                                       AND s2.id > s.id)))
        WHERE (q.status IN ('cleared', 'released')
               AND s.result IN ('positive', 'inconclusive'))
           OR (q.extension_days > 0
               AND (q.extension_reason = '' OR q.extended_by IS NULL))
           OR (q.extension_days = 0 AND q.extended_by IS NOT NULL)
        """,
    ),
    (
        "feeding override and fasting state",
        """
        SELECT 'feeding event ' || e.id || ' carries an override'
            || ' reason without the keeper, or a keeper without the'
            || ' reason'
        FROM feeding_events e
        WHERE (e.override_reason != '' AND e.override_by IS NULL)
           OR (e.override_reason = '' AND e.override_by IS NOT NULL)
        UNION ALL
        SELECT 'feeding plan ' || p.id || ' declares fasting weekdays'
            || ' ' || p.fasting_weekdays || ' on a non-daily interval'
            || ' or an escalation without its date'
        FROM feeding_plans p
        WHERE (p.fasting_weekdays != '' AND p.interval_days != 1)
           OR (p.missed_escalation_task_id IS NOT NULL
               AND p.last_escalated_on IS NULL)
           OR (p.missed_escalation_task_id IS NULL
               AND p.last_escalated_on IS NOT NULL)
        """,
    ),
    (
        "equipment outage state",
        """
        SELECT 'equipment ' || e.code || ' is ' || e.status
            || ' but its outage record disagrees (open outage: '
            || COALESCE(CAST(o.id AS TEXT), 'none') || ')'
        FROM equipment e
        LEFT JOIN equipment_outages o ON o.equipment_code = e.code
            AND o.restored_on IS NULL
        WHERE (e.status = 'down' AND o.id IS NULL)
           OR (e.status IN ('running', 'degraded', 'decommissioned')
               AND o.id IS NOT NULL)
        """,
    ),
    (
        "feed lot stock state",
        """
        SELECT 'feed ' || f.code || ' stock ' || f.stock_grams
            || 'g does not match its lots ('
            || COALESCE(SUM(l.remaining_grams), 0) || 'g remaining)'
        FROM feed_items f
        LEFT JOIN feed_lots l ON l.feed_code = f.code
        GROUP BY f.code, f.stock_grams
        HAVING ABS(f.stock_grams
                   - COALESCE(SUM(l.remaining_grams), 0)) > 0.001
        UNION ALL
        SELECT 'feed lot ' || lot_code || ' of ' || feed_code
            || ' is ' || status || ' with ' || remaining_grams
            || 'g remaining, or its recall record disagrees'
        FROM feed_lots
        WHERE (status = 'depleted' AND remaining_grams != 0)
           OR (status = 'active' AND remaining_grams = 0)
           OR remaining_grams > quantity_grams
           OR (status = 'recalled'
               AND (recalled_on IS NULL OR recall_reason = ''))
           OR (status != 'recalled'
               AND (recalled_on IS NOT NULL OR recall_reason != ''))
        UNION ALL
        SELECT 'feeding event ' || e.id || ' allocations sum to '
            || SUM(a.grams) || 'g but the event fed ' || e.grams
            || 'g, or a lot was fed after its recall'
        FROM feeding_events e
        JOIN feeding_event_lots a ON a.event_id = e.id
        JOIN feed_lots l ON l.id = a.lot_id
        GROUP BY e.id, e.grams
        HAVING ABS(SUM(a.grams) - e.grams) > 0.001
            OR SUM(CASE WHEN l.recalled_on IS NOT NULL
                         AND e.fed_on > l.recalled_on
                        THEN 1 ELSE 0 END) > 0
            OR SUM(CASE WHEN l.feed_code != e.feed_code
                        THEN 1 ELSE 0 END) > 0
        """,
    ),
    (
        "keeper credential state",
        """
        SELECT 'keeper credential for ' || c.keeper_code
            || ' is inconsistent (orphan, malformed hash/salt, '
            || 'non-positive iterations, negative failures or a '
            || 'malformed lockout timestamp)'
        FROM keeper_credentials c
        LEFT JOIN keepers k ON k.code = c.keeper_code
        WHERE k.code IS NULL
           OR length(c.pin_hash) != 64
           OR length(c.salt) != 32
           OR c.iterations < 1
           OR c.failed_attempts < 0
           OR (c.locked_until IS NOT NULL
               AND (length(c.locked_until) != 20
                    OR c.failed_attempts < 5))
        """,
    ),
    (
        "assistance assignment state",
        """
        SELECT 'assistance request ' || code || ' is ' || status
            || ' without the keeper or outcome it needs'
        FROM assistance_requests
        WHERE (status IN ('assigned', 'in-progress')
               AND keeper_code IS NULL)
           OR (status = 'completed'
               AND (keeper_code IS NULL OR outcome = ''
                    OR completed_on IS NULL))
           OR (status = 'open' AND keeper_code IS NOT NULL)
        """,
    ),
)


def domain_violations(store: Store) -> list[str]:
    """Cross-entity invariant violations in the current database.

    Empty for any database the domain modules produced. Import runs
    this inside its transaction and rolls back on any violation;
    the ``validate`` command runs it read-only on a live database.
    """
    return _domain_violations(store.conn)


def _domain_violations(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[str]:
    """Every invariant violation, exhaustively.

    The checks used to cap each query at twenty rows, which made
    ``validate`` under-report exactly when a database was badly
    broken. The full list is the honest answer; callers that only
    display violations truncate for display, not for counting.
    """
    violations: list[str] = []
    for _label, sql in _DOMAIN_CHECKS:
        if limit is not None:
            rows = conn.execute(sql + " LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(sql).fetchall()
        violations.extend(str(row[0]) for row in rows)
    return violations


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


def _window_bound(value: str, field: str, *, end: bool) -> str:
    text = value.strip()
    if len(text) == 10:
        day = parse_date(text, field)
        if end:
            return (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        return day
    # Full timestamp: validate the date part, keep the rest as given.
    parse_date(text[:10], field)
    return text


def list_audit(
    store: Store,
    *,
    actor: str | None = None,
    action: str | None = None,
    entity: str | None = None,
    code: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if actor:
        clauses.append("actor = ?")
        params.append(actor.strip())
    if action:
        clauses.append("action = ?")
        params.append(action.strip())
    if entity:
        clauses.append("entity = ?")
        params.append(entity.strip())
    if code:
        clauses.append("entity_code = ?")
        params.append(code.strip().upper())
    if since:
        clauses.append("at >= ?")
        params.append(_window_bound(since, "since", end=False))
    if until:
        bound = _window_bound(until, "until", end=True)
        clauses.append("at < ?" if len(until.strip()) == 10 else "at <= ?")
        params.append(bound)
    sql = "SELECT * FROM audit_log"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def get_audit(store: Store, audit_id: int) -> Row:
    audit_id = validate_int(audit_id, "audit_id", minimum=1)
    row = store.one("SELECT * FROM audit_log WHERE id = ?", (audit_id,))
    if row is None:
        raise NotFoundError(
            f"audit entry {audit_id} does not exist", code="audit_not_found"
        )
    return row


def audit_summary(store: Store) -> Row:
    def grouped(column: str) -> list[Row]:
        return store.all(
            f"SELECT {column} AS key, COUNT(*) AS entries FROM audit_log"  # noqa: S608
            f" GROUP BY {column} ORDER BY entries DESC, key"
        )

    bounds = store.one(
        "SELECT COUNT(*) AS total, MIN(at) AS first_at, MAX(at) AS last_at"
        " FROM audit_log"
    ) or {"total": 0, "first_at": None, "last_at": None}
    return {
        "total": int(bounds["total"]),
        "first_at": bounds["first_at"],
        "last_at": bounds["last_at"],
        "by_actor": grouped("actor"),
        "by_action": grouped("action"),
        "by_entity": grouped("entity"),
    }
