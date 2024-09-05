"""Doctor: operations health check and database permission safety."""

from __future__ import annotations

import json
import os
import stat
import sys

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import accessibility, doctor, keepers
from reefly.cli import main
from reefly.errors import StoreError
from reefly.schema import LATEST_VERSION
from reefly.store import Store


def checks_by_name(payload: dict) -> dict:
    return {check["name"]: check for check in payload["checks"]}


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_doctor_healthy_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    with Store(path) as store:
        seed_exhibit(store)
        payload = doctor.run_doctor(store, as_of="2023-02-01")
    assert payload["healthy"] is True
    assert payload["schema_version"] == LATEST_VERSION
    assert payload["summary"]["fail"] == 0
    assert payload["overdue_total"] == 0
    checks = checks_by_name(payload)
    for name in (
        "integrity",
        "foreign_keys",
        "schema_version",
        "file_permissions",
        "audit_log",
        "domain_invariants",
        "overdue_access_loans",
        "overdue_assistance",
        "overdue_keeper_tasks",
        "overdue_quarantine",
        "overdue_welfare_actions",
    ):
        assert checks[name]["status"] == "pass", checks[name]
    assert checks["file_permissions"]["mode"] == "0600"
    assert checks["audit_log"]["rows"] >= 1


def test_doctor_in_memory_warns_about_permissions_and_audit() -> None:
    store = make_store()
    payload = doctor.run_doctor(store, as_of="2023-02-01")
    checks = checks_by_name(payload)
    assert payload["healthy"] is True  # warnings are not failures
    assert checks["file_permissions"]["status"] == "warn"
    assert checks["audit_log"]["status"] == "warn"
    assert payload["summary"]["warn"] == 2


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_doctor_fails_on_loose_file_permissions(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    with Store(path) as store:
        seed_exhibit(store)
    os.chmod(path, 0o644)
    # Reopening an existing database does not silently re-restrict
    # it; doctor must surface the tampered mode as a failure.
    with Store(path) as store:
        payload = doctor.run_doctor(store, as_of="2023-02-01")
    checks = checks_by_name(payload)
    assert payload["healthy"] is False
    assert checks["file_permissions"]["status"] == "fail"
    assert checks["file_permissions"]["mode"] == "0644"
    assert "chmod 600" in checks["file_permissions"]["detail"]


def test_doctor_warns_on_overdue_work(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    with Store(path) as store:
        seed_exhibit(store)
        keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
        accessibility.create_equipment(
            store,
            ACTOR,
            code="WC-1",
            kind="wheelchair",
            name="Wheelchair 1",
            deposit="50.00",
            exhibit_code="REEF",
            on="2023-01-05",
        )
        accessibility.loan_equipment(
            store, ACTOR, "WC-1", code="LN-1", guest_name="Sam", on="2023-02-01"
        )
        accessibility.create_assistance(
            store,
            ACTOR,
            code="AS-1",
            guest_name="Jo",
            kind="mobility",
            needed_on="2023-02-02",
            description="Escort to gallery",
            on="2023-02-01",
        )
        payload = doctor.run_doctor(store, as_of="2023-02-10")
    checks = checks_by_name(payload)
    assert payload["healthy"] is True  # backlog warns, never fails
    assert checks["overdue_access_loans"]["status"] == "warn"
    assert checks["overdue_access_loans"]["count"] == 1
    assert checks["overdue_assistance"]["count"] == 1
    assert payload["overdue_total"] == 2


def test_doctor_fails_on_domain_invariant_violation() -> None:
    store = make_store()
    seed_exhibit(store)
    accessibility.create_equipment(
        store,
        ACTOR,
        code="WC-1",
        kind="wheelchair",
        name="Wheelchair 1",
        deposit="50.00",
        exhibit_code="REEF",
        on="2023-01-05",
    )
    accessibility.loan_equipment(
        store, ACTOR, "WC-1", code="LN-1", guest_name="Sam", on="2023-02-01"
    )
    # Corrupt: equipment available while its loan is still active.
    store.conn.execute(
        "UPDATE access_equipment SET status = 'available' WHERE code = 'WC-1'"
    )
    payload = doctor.run_doctor(store, as_of="2023-02-01")
    checks = checks_by_name(payload)
    assert payload["healthy"] is False
    assert checks["domain_invariants"]["status"] == "fail"
    assert checks["domain_invariants"]["violations"] >= 1


def test_chmod_failure_refuses_new_database(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Regression: _restrict used to swallow OSError from os.chmod,
    silently leaving a fresh database world-readable."""

    def boom(path: object, mode: int) -> None:
        raise PermissionError("operation not permitted")

    monkeypatch.setattr(os, "chmod", boom)
    with pytest.raises(StoreError) as exc:
        Store(tmp_path / "reefly.db")
    assert exc.value.code == "db_permissions"
    assert exc.value.exit_code == 2


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_unverifiable_mode_refuses_new_database(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A chmod that 'succeeds' but leaves the file loose is refused."""
    monkeypatch.setattr(os, "chmod", lambda path, mode: None)
    path = tmp_path / "reefly.db"
    # SQLite creates the file with the process umask; force a loose
    # mode by pre-creating through a no-op chmod is not possible, so
    # only assert refusal when the created mode is not already 0600.
    try:
        store = Store(path)
    except StoreError as exc:
        assert exc.code == "db_permissions"
    else:
        store.close()
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_doctor_cli_exit_codes_and_json(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    capsys.readouterr()
    assert main(base + ["--json", "doctor", "--as-of", "2023-02-01"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["healthy"] is True
    assert payload["checks"]
    assert all(
        {"name", "status", "detail"} <= set(check) for check in payload["checks"]
    )
    # Tamper with permissions: report still prints, exit code is 1.
    os.chmod(db, 0o644)
    assert main(base + ["--json", "doctor"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["healthy"] is False
    assert main(base + ["doctor"]) == 1
    out = capsys.readouterr().out
    assert "file_permissions" in out and "fail" in out
