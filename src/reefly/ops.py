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
schema version, table/column names and row counts, inserts in
foreign-key order, verifies counts and foreign keys, and leaves an
audit row. The audit trail itself is queryable by actor, action,
entity and time window.
"""

from __future__ import annotations

import hashlib
import json
import os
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
from reefly.values import now_iso, parse_date, require_actor, validate_int

EXPORT_FORMAT = "reefly-export"
EXPORT_FORMAT_VERSION = 1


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
    tables = domain_tables(store.conn)
    if table is not None:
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
    known = domain_tables(store.conn)
    counts = payload.get("counts")
    validated: dict[str, list[Row]] = {}
    for name, rows in tables.items():
        if name not in known:
            raise ValidationError(
                f"import contains unknown table {name!r}", code="unknown_table"
            )
        if not isinstance(rows, list):
            raise ValidationError(
                f"import table {name} is not a list of rows",
                code="import_invalid",
            )
        columns = set(_table_columns(store.conn, name))
        for row in rows:
            if not isinstance(row, dict):
                raise ValidationError(
                    f"import table {name} has a non-object row",
                    code="import_invalid",
                )
            unknown = set(row) - columns
            if unknown:
                raise ValidationError(
                    f"import table {name} has unknown column(s):"
                    f" {', '.join(sorted(unknown))}",
                    code="import_invalid",
                )
            for value in row.values():
                if value is not None and (
                    isinstance(value, bool) or not isinstance(value, str | int | float)
                ):
                    raise ValidationError(
                        f"import table {name} has a non-scalar value",
                        code="import_invalid",
                    )
        if isinstance(counts, dict) and counts.get(name) not in (None, len(rows)):
            raise ValidationError(
                f"import count for {name} says {counts.get(name)} but"
                f" {len(rows)} rows are present",
                code="import_invalid",
            )
        validated[name] = rows
    return validated


def import_data(store: Store, actor: str, payload: Any, *, force: bool = False) -> Row:
    actor = require_actor(actor)
    validated = _validate_import_payload(store, payload)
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
    }


def import_file(
    store: Store, actor: str, path: str | Path, *, force: bool = False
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
    result = import_data(store, actor, payload, force=force)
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
