"""Operations health check: is this installation sound?

``health`` answers two questions (integrity, schema); ``doctor`` is
the fuller read-only examination an operator runs before trusting
the database: SQLite integrity and foreign keys, schema version
against the latest migration, database file permissions (the file
holds animal-health, sales and membership records and must stay
``0600``), the audit trail's presence and growth, the cross-entity
domain invariants ``validate`` checks, and a cheap count of overdue
operational work (access-equipment loans, assistance requests,
keeper tasks, quarantine observations past their window and open
welfare actions) so a backlog is visible in the same report.

Each check is ``pass``, ``warn`` or ``fail`` with a human detail
line. Overdue work and an empty audit trail warn -- they are
operational backlog, not a broken installation. A failed integrity,
foreign-key, schema, permission or invariant check fails the
examination, and the CLI exits 1 (a negative answer) while still
printing the full report. Nothing here writes: doctor never
migrates, repairs or audits.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from reefly import ops
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store
from reefly.values import date_or_today

# Overdue operational work doctor can count cheaply, as
# (check name, label, SQL with one ``as_of`` parameter). Each query
# is guarded by the table existing, so doctor still answers on a
# database from before a feature landed.
_OVERDUE_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    (
        "overdue_access_loans",
        "access_loans",
        "SELECT COUNT(*) FROM access_loans" " WHERE status = 'active' AND due_on < ?",
        "access-equipment loans overdue",
    ),
    (
        "overdue_assistance",
        "assistance_requests",
        "SELECT COUNT(*) FROM assistance_requests"
        " WHERE status IN ('open', 'assigned', 'in-progress')"
        " AND needed_on < ?",
        "assistance requests past their needed date",
    ),
    (
        "overdue_keeper_tasks",
        "keeper_tasks",
        "SELECT COUNT(*) FROM keeper_tasks"
        " WHERE status IN ('open', 'in-progress', 'blocked')"
        " AND due_on < ?",
        "keeper tasks overdue",
    ),
    (
        "overdue_quarantine",
        "quarantine_cases",
        "SELECT COUNT(*) FROM quarantine_cases"
        " WHERE status = 'observing'"
        " AND date(intake_on, '+' || observation_days || ' days') < ?",
        "quarantine cases past their observation window",
    ),
    (
        "overdue_welfare_actions",
        "welfare_actions",
        "SELECT COUNT(*) FROM welfare_actions" " WHERE status = 'open' AND due_on < ?",
        "welfare actions overdue",
    ),
)


def _check(name: str, status: str, detail: str, **extra: object) -> Row:
    row: Row = {"name": name, "status": status, "detail": detail}
    row.update(extra)
    return row


def _permissions_check(store: Store) -> Row:
    if str(store.path) == ":memory:":
        return _check(
            "file_permissions",
            "warn",
            "in-memory database; no file permissions to check",
            mode=None,
        )
    try:
        mode = stat.S_IMODE(os.stat(store.path).st_mode)
    except OSError as exc:
        return _check(
            "file_permissions",
            "fail",
            f"cannot stat database file {store.path}: {exc}",
            mode=None,
        )
    rendered = f"{mode:04o}"
    if os.name == "nt":  # POSIX modes are not meaningful on Windows.
        return _check(
            "file_permissions",
            "warn",
            f"database file mode {rendered}; POSIX permissions"
            " are not enforced on this platform",
            mode=rendered,
        )
    if mode != 0o600:
        return _check(
            "file_permissions",
            "fail",
            f"database file is {rendered}, expected 0600;"
            f" run: chmod 600 {store.path}",
            mode=rendered,
        )
    loose = []
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{store.path}{suffix}")
        if sidecar.exists():
            sidecar_mode = stat.S_IMODE(os.stat(sidecar).st_mode)
            if sidecar_mode != 0o600:
                loose.append(f"{sidecar.name} is {sidecar_mode:04o}")
    if loose:
        return _check(
            "file_permissions",
            "warn",
            "database file is 0600 but sidecar files are looser: " + "; ".join(loose),
            mode=rendered,
        )
    return _check("file_permissions", "pass", "database file is 0600", mode=rendered)


def _audit_check(store: Store) -> Row:
    if not store.table_exists("audit_log"):
        return _check("audit_log", "fail", "audit_log table is missing", rows=0)
    rows = int(store.scalar("SELECT COUNT(*) FROM audit_log") or 0)
    last_at = store.scalar("SELECT MAX(at) FROM audit_log")
    if rows == 0:
        return _check(
            "audit_log",
            "warn",
            "audit_log exists but is empty; no mutation has been recorded",
            rows=0,
            last_at=None,
        )
    return _check(
        "audit_log",
        "pass",
        f"audit_log holds {rows} rows, latest {last_at}",
        rows=rows,
        last_at=last_at,
    )


def run_doctor(store: Store, *, as_of: str | None = None) -> Row:
    """Run every health check read-only and summarise the verdict."""
    day = date_or_today(as_of, "as_of")
    checks: list[Row] = []

    integrity = store.scalar("PRAGMA integrity_check")
    checks.append(
        _check(
            "integrity",
            "pass" if integrity == "ok" else "fail",
            f"PRAGMA integrity_check: {integrity}",
        )
    )

    fk_rows = store.all("PRAGMA foreign_key_check")
    checks.append(
        _check(
            "foreign_keys",
            "pass" if not fk_rows else "fail",
            "no foreign-key violations"
            if not fk_rows
            else f"{len(fk_rows)} foreign-key violation(s), first in"
            f" table {fk_rows[0]['table']}",
            violations=len(fk_rows),
        )
    )

    version = store.schema_version()
    if version == LATEST_VERSION:
        schema_status, schema_detail = (
            "pass",
            f"schema version {version} is the latest",
        )
    elif version < LATEST_VERSION:
        schema_status, schema_detail = (
            "warn",
            f"schema version {version} is behind latest"
            f" {LATEST_VERSION}; opening the database migrates it",
        )
    else:
        schema_status, schema_detail = (
            "fail",
            f"schema version {version} is newer than this reefly"
            f" supports ({LATEST_VERSION}); upgrade reefly",
        )
    checks.append(
        _check(
            "schema_version",
            schema_status,
            schema_detail,
            version=version,
            latest=LATEST_VERSION,
        )
    )

    checks.append(_permissions_check(store))
    checks.append(_audit_check(store))

    violations = ops.domain_violations(store)
    checks.append(
        _check(
            "domain_invariants",
            "pass" if not violations else "fail",
            "all cross-entity domain invariants hold"
            if not violations
            else f"{len(violations)} domain invariant violation(s);"
            " run `reefly validate` for the list",
            violations=len(violations),
        )
    )

    overdue_total = 0
    for name, table, sql, label in _OVERDUE_CHECKS:
        if not store.table_exists(table):
            checks.append(
                _check(name, "warn", f"table {table} does not exist", count=None)
            )
            continue
        count = int(store.scalar(sql, (day,)) or 0)
        overdue_total += count
        checks.append(
            _check(
                name,
                "pass" if count == 0 else "warn",
                f"no {label}" if count == 0 else f"{count} {label}",
                count=count,
            )
        )

    summary = {
        status: sum(1 for check in checks if check["status"] == status)
        for status in ("pass", "warn", "fail")
    }
    return {
        "database": str(store.path),
        "as_of": day,
        "schema_version": version,
        "latest_schema_version": LATEST_VERSION,
        "healthy": summary["fail"] == 0,
        "summary": summary,
        "overdue_total": overdue_total,
        "checks": checks,
    }
