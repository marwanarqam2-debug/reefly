"""Keeper PIN authentication: enrolment, gating, lockout, manager rules."""

from __future__ import annotations

import sqlite3

import pytest
from helpers import ACTOR, make_store

from reefly import keepers, ops
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS
from reefly.store import Store

PIN = "correct-horse-7"
NEW_PIN = "battery-staple-9"
WRONG_PIN = "wrong-pin-123"


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch):  # type: ignore[no-untyped-def]
    # Production default stays 200k; the stored per-row count is what
    # verification uses, so tests can hash cheaply.
    monkeypatch.setattr(keepers, "PIN_ITERATIONS", 1_000)


def seeded() -> Store:
    store = make_store()
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MIA", name="Mia", role="manager")
    return store


def gated(store: Store, code: str = "ANA") -> dict:
    """A role-gated action, run the way domain modules run it."""
    with store.mutate(ACTOR) as conn:
        keeper = keepers.require_active_keeper(store, code, "do gated work")
        store.audit(conn, ACTOR, "gated", "keeper", code, "gated work done")
    return keeper


def test_migration_62_credential_table() -> None:
    store = seeded()
    assert store.schema_version() >= 62
    assert store.table_exists("keeper_credentials")
    assert keepers.credential_status(store, "ANA")["has_pin"] is False


def test_migration_61_to_62_on_existing_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (61)")
    for version, sql in MIGRATIONS:
        if version <= 61:
            conn.executescript(sql)
    conn.execute(
        "INSERT INTO keepers (code, name, role, status, hired_on,"
        " dive_cert_level, max_weekly_hours, notes, created_at, updated_at)"
        " VALUES ('ANA', 'Ana', 'keeper', 'active', '2026-01-01', 'none',"
        " 40, '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    with Store(path) as store:
        assert store.schema_version() >= 62
        assert store.table_exists("keeper_credentials")
        assert keepers.credential_status(store, "ANA")["has_pin"] is False
        assert ops.domain_violations(store) == []


def test_enrolment_then_gated_action_needs_pin() -> None:
    store = seeded()
    status = keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    assert status["has_pin"] is True
    assert status["failed_attempts"] == 0
    assert "pin_hash" not in status and "salt" not in status

    store.keeper_pin = None
    with pytest.raises(ConflictError) as excinfo:
        gated(store)
    assert excinfo.value.code == "pin_required"
    assert "ANA" in excinfo.value.message

    store.keeper_pin = WRONG_PIN
    with pytest.raises(ConflictError) as excinfo:
        gated(store)
    assert excinfo.value.code == "pin_invalid"
    assert keepers.credential_status(store, "ANA")["failed_attempts"] == 1

    store.keeper_pin = PIN
    assert gated(store)["code"] == "ANA"
    # Success clears the counter.
    assert keepers.credential_status(store, "ANA")["failed_attempts"] == 0


def test_keeper_without_pin_unaffected() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    store.keeper_pin = None
    assert gated(store, "BEN")["code"] == "BEN"
    store.keeper_pin = WRONG_PIN
    assert gated(store, "BEN")["code"] == "BEN"


def test_lockout_after_five_failures_persists_across_rollback(tmp_path) -> None:  # type: ignore[no-untyped-def]
    # File-backed: the count must land even though every gated
    # mutation rolled back, via the deferred post-transaction write.
    store = Store(tmp_path / "reefly.db")
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    store.keeper_pin = WRONG_PIN
    for attempt in range(1, 6):
        with pytest.raises(ConflictError) as excinfo:
            gated(store)
        assert excinfo.value.code == "pin_invalid"
        row = store.one(
            "SELECT failed_attempts, locked_until FROM keeper_credentials"
            " WHERE keeper_code = 'ANA'"
        )
        assert row is not None
        assert row["failed_attempts"] == attempt
    assert row["locked_until"] is not None

    # Locked rejects even the correct PIN, and the lockout is audited
    # without any PIN material.
    store.keeper_pin = PIN
    with pytest.raises(ConflictError) as excinfo:
        gated(store)
    assert excinfo.value.code == "pin_locked"
    assert row["locked_until"] in excinfo.value.message
    audits = store.all(
        "SELECT * FROM audit_log WHERE action = 'pin-lockout' AND entity = 'keeper'"
    )
    assert len(audits) == 1
    assert PIN not in audits[0]["detail"] and WRONG_PIN not in audits[0]["detail"]
    store.close()


def test_expired_lock_allows_correct_pin_and_resets() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    store.keeper_pin = WRONG_PIN
    for _ in range(5):
        with pytest.raises(ConflictError):
            gated(store)
    assert keepers.credential_status(store, "ANA")["locked"] is True
    # Simulate the lockout window passing.
    store.conn.execute(
        "UPDATE keeper_credentials SET locked_until = '2000-01-01T00:00:00Z'"
        " WHERE keeper_code = 'ANA'"
    )
    store.pin_attempt_state.clear()
    store.keeper_pin = PIN
    assert gated(store)["code"] == "ANA"
    status = keepers.credential_status(store, "ANA")
    assert status["failed_attempts"] == 0
    assert status["locked_until"] is None


def test_change_pin_requires_current_pin() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    with pytest.raises(ConflictError) as excinfo:
        keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN)
    assert excinfo.value.code == "pin_required"
    with pytest.raises(ConflictError) as excinfo:
        keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN, current_pin=WRONG_PIN)
    assert excinfo.value.code == "pin_invalid"
    keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN, current_pin=PIN)
    store.keeper_pin = PIN
    with pytest.raises(ConflictError) as excinfo:
        gated(store)
    assert excinfo.value.code == "pin_invalid"
    store.keeper_pin = NEW_PIN
    assert gated(store)["code"] == "ANA"


def test_manager_reset_and_clear_rules() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    # A non-manager cannot reset or clear.
    with pytest.raises(ConflictError) as excinfo:
        keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN, manager_code="BEN")
    assert excinfo.value.code == "not_manager"
    with pytest.raises(ConflictError) as excinfo:
        keepers.clear_keeper_pin(store, ACTOR, "ANA", manager_code="BEN")
    assert excinfo.value.code == "not_manager"
    # Manager without a PIN of their own can reset (documented:
    # managers should enrol first).
    keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN, manager_code="MIA")
    store.keeper_pin = NEW_PIN
    assert gated(store)["code"] == "ANA"
    # Once the manager enrols, their PIN is required for resets.
    keepers.set_keeper_pin(store, ACTOR, "MIA", "manager-pin-5")
    with pytest.raises(ConflictError) as excinfo:
        keepers.clear_keeper_pin(store, ACTOR, "ANA", manager_code="MIA")
    assert excinfo.value.code == "pin_required"
    with pytest.raises(ConflictError) as excinfo:
        keepers.clear_keeper_pin(
            store, ACTOR, "ANA", manager_code="MIA", current_pin=WRONG_PIN
        )
    assert excinfo.value.code == "pin_invalid"
    status = keepers.clear_keeper_pin(
        store, ACTOR, "ANA", manager_code="MIA", current_pin="manager-pin-5"
    )
    assert status["has_pin"] is False
    store.keeper_pin = None
    assert gated(store)["code"] == "ANA"
    # Clearing again is a conflict, and set/clear were audited.
    with pytest.raises(ConflictError) as excinfo:
        keepers.clear_keeper_pin(
            store, ACTOR, "ANA", manager_code="MIA", current_pin="manager-pin-5"
        )
    assert excinfo.value.code == "pin_not_set"
    actions = [
        row["action"]
        for row in store.all(
            "SELECT action FROM audit_log WHERE entity = 'keeper'"
            " AND entity_code = 'ANA' ORDER BY id"
        )
    ]
    assert "pin-set" in actions and "pin-clear" in actions


def test_manager_reset_unlocks_locked_keeper() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    store.keeper_pin = WRONG_PIN
    for _ in range(5):
        with pytest.raises(ConflictError):
            gated(store)
    assert keepers.credential_status(store, "ANA")["locked"] is True
    keepers.set_keeper_pin(store, ACTOR, "ANA", NEW_PIN, manager_code="MIA")
    status = keepers.credential_status(store, "ANA")
    assert status["locked"] is False
    assert status["failed_attempts"] == 0
    store.keeper_pin = NEW_PIN
    assert gated(store)["code"] == "ANA"


def test_weak_pins_rejected() -> None:
    store = seeded()
    for pin, code in [
        ("short", "pin_too_short"),
        ("x" * 65, "pin_too_long"),
        ("ANA", "pin_too_short"),
        ("aaaaaa", "pin_weak"),
        ("111111", "pin_weak"),
    ]:
        with pytest.raises(ValidationError) as excinfo:
            keepers.set_keeper_pin(store, ACTOR, "ANA", pin)
        assert excinfo.value.code == code
    # PIN equal to the keeper code (long enough code to pass length).
    keepers.create_keeper(store, ACTOR, code="LONGCODE", name="Lou", role="keeper")
    with pytest.raises(ValidationError) as excinfo:
        keepers.set_keeper_pin(store, ACTOR, "LONGCODE", "longcode")
    assert excinfo.value.code == "pin_weak"
    assert keepers.credential_status(store, "ANA")["has_pin"] is False


def test_hash_storage_and_salt_uniqueness() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    keepers.set_keeper_pin(store, ACTOR, "BEN", PIN)
    rows = store.all("SELECT * FROM keeper_credentials ORDER BY keeper_code")
    assert len(rows) == 2
    for row in rows:
        assert PIN not in row["pin_hash"]
        assert PIN not in row["salt"]
        assert len(row["pin_hash"]) == 64
        assert len(row["salt"]) == 32
        assert row["iterations"] == 1_000  # the monkeypatched test value
    # Same PIN, different salts, different hashes.
    assert rows[0]["salt"] != rows[1]["salt"]
    assert rows[0]["pin_hash"] != rows[1]["pin_hash"]
    # The PIN appears nowhere in the audit trail.
    assert (
        store.scalar(
            "SELECT COUNT(*) FROM audit_log WHERE detail LIKE ?", (f"%{PIN}%",)
        )
        == 0
    )
    assert ops.domain_violations(store) == []


def test_export_excludes_credentials_and_import_refuses_them() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    payload = ops.export_data(store)
    assert "keeper_credentials" not in payload["tables"]
    assert "keeper_credentials" not in payload["counts"]
    with pytest.raises(ValidationError) as excinfo:
        ops.export_data(store, table="keeper_credentials")
    assert excinfo.value.code == "table_not_exportable"

    # A crafted import carrying credentials is refused whole.
    crafted = ops.export_data(store)
    crafted["tables"]["keeper_credentials"] = [
        {
            "keeper_code": "ANA",
            "pin_hash": "0" * 64,
            "salt": "0" * 32,
            "iterations": 1,
            "failed_attempts": 0,
            "locked_until": None,
            "set_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }
    ]
    fresh = make_store()
    with pytest.raises(ValidationError) as excinfo:
        ops.import_data(fresh, ACTOR, crafted)
    assert excinfo.value.code == "import_invalid"

    # A clean export round-trips; the keeper simply has no PIN after.
    result = ops.import_data(fresh, ACTOR, ops.export_data(store))
    assert result["total_rows"] > 0
    assert keepers.credential_status(fresh, "ANA")["has_pin"] is False


def test_forced_import_wipes_existing_credentials() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    payload = ops.export_data(store)
    ops.import_data(store, ACTOR, payload, force=True)
    assert keepers.credential_status(store, "ANA")["has_pin"] is False
    assert ops.domain_violations(store) == []


def test_credential_invariant_catches_tampering() -> None:
    store = seeded()
    keepers.set_keeper_pin(store, ACTOR, "ANA", PIN)
    store.conn.execute(
        "UPDATE keeper_credentials SET pin_hash = 'short' WHERE keeper_code = 'ANA'"
    )
    violations = ops.domain_violations(store)
    assert any("keeper credential for ANA" in v for v in violations)


def test_inactive_keeper_cannot_enrol() -> None:
    store = seeded()
    keepers.set_keeper_status(store, ACTOR, "BEN", "inactive")
    with pytest.raises(ConflictError) as excinfo:
        keepers.set_keeper_pin(store, ACTOR, "BEN", PIN)
    assert excinfo.value.code == "keeper_not_active"


def test_cli_pin_commands(tmp_path, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*argv: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *argv])

    assert run("keeper", "create", "ANA", "--name", "Ana", "--role", "manager") == 0
    assert run("keeper", "create", "BEN", "--name", "Ben") == 0
    capsys.readouterr()

    # Missing REEFLY_NEW_PIN is unusable input (exit 2), PINs never argv.
    monkeypatch.delenv("REEFLY_NEW_PIN", raising=False)
    monkeypatch.delenv("REEFLY_PIN", raising=False)
    assert run("keeper", "set-pin", "BEN") == 2
    assert "REEFLY_NEW_PIN" in capsys.readouterr().err

    monkeypatch.setenv("REEFLY_NEW_PIN", PIN)
    assert run("keeper", "set-pin", "BEN") == 0
    assert "has_pin" in capsys.readouterr().out
    assert run("keeper", "pin-status", "BEN") == 0
    out = capsys.readouterr().out
    assert "yes" in out and PIN not in out

    monkeypatch.delenv("REEFLY_PIN", raising=False)
    assert run("keeper", "clear-pin", "BEN", "--manager", "ANA") == 0
    capsys.readouterr()
    assert run("keeper", "pin-status", "BEN") == 0
    assert "no" in capsys.readouterr().out


def test_cli_gated_command_uses_env_pin(tmp_path, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*argv: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *argv])

    assert (
        run("keeper", "create", "ANA", "--name", "Ana", "--role", "senior-keeper") == 0
    )
    monkeypatch.setenv("REEFLY_NEW_PIN", PIN)
    assert run("keeper", "set-pin", "ANA") == 0
    capsys.readouterr()

    # Water alert assignment is gated on the assignee keeper.
    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    assert (
        run(
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Tank",
            "--volume-litres",
            "10000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "100",
        )
        == 0
    )
    assert (
        run(
            "water",
            "record",
            "REEF-1",
            "--temperature",
            "25",
            "--ph",
            "8.1",
            "--ammonia",
            "2.0",
            "--salinity",
            "34",
        )
        == 0
    )
    capsys.readouterr()
    monkeypatch.delenv("REEFLY_PIN", raising=False)
    assert run("water", "assign", "1", "--keeper", "ANA") == 2
    assert "pin_required" in capsys.readouterr().err
    monkeypatch.setenv("REEFLY_PIN", WRONG_PIN)
    assert run("water", "assign", "1", "--keeper", "ANA") == 2
    assert "pin_invalid" in capsys.readouterr().err
    monkeypatch.setenv("REEFLY_PIN", PIN)
    assert run("water", "assign", "1", "--keeper", "ANA") == 0
    capsys.readouterr()
