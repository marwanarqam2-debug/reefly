"""Backup, verification and restore.

A backup is a consistent SQLite copy made with the online backup API
(never a raw file copy of a live WAL database), written ``0600`` with a
JSON manifest sidecar recording schema version, per-table row counts,
size and sha256. Verification opens the file read-only and checks
integrity, schema version, foreign keys and -- when the sidecar is
present -- the manifest hash; a failed check is a negative answer
(exit 1), not a crash. Restore verifies first and only writes into a
new or empty target unless forced.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from reefly.errors import (
    CheckFailedError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from reefly.ops.tables import _row_counts, domain_tables
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store
from reefly.values import now_iso, require_actor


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
