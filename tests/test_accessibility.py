"""Accessibility: loans, deposits, quiet sessions, assistance."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import accessibility, events, experiences, keepers, ops
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_people(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MAX", name="Max", role="manager")


def seed_equipment(store, code: str = "WC-1", **overrides: object) -> dict:  # type: ignore[no-untyped-def]
    kwargs: dict = {
        "code": code,
        "kind": "wheelchair",
        "name": "Wheelchair 1",
        "deposit": "50.00",
        "exhibit_code": "REEF",
        "on": "2023-01-05",
    }
    kwargs.update(overrides)
    return accessibility.create_equipment(store, ACTOR, **kwargs)


def seed_live(store) -> None:  # type: ignore[no-untyped-def]
    seed_exhibit(store)
    seed_people(store)
    seed_equipment(store)


def loan(
    store, code: str = "LN-1", equipment: str = "WC-1", **overrides: object
) -> dict:  # type: ignore[no-untyped-def]
    kwargs: dict = {"code": code, "guest_name": "Sam", "on": "2023-02-01"}
    kwargs.update(overrides)
    return accessibility.loan_equipment(store, ACTOR, equipment, **kwargs)


def test_charge_math() -> None:
    charge = accessibility.loan_charge_cents
    assert charge(deposit_cap_cents=5000, days_late=0, damage_cents=0, lost=False) == 0
    assert (
        charge(deposit_cap_cents=5000, days_late=2, damage_cents=0, lost=False) == 1000
    )
    assert (
        charge(deposit_cap_cents=5000, days_late=2, damage_cents=1500, lost=False)
        == 2500
    )
    # Capped at the deposit however bad it gets.
    assert (
        charge(deposit_cap_cents=5000, days_late=90, damage_cents=9000, lost=False)
        == 5000
    )
    assert (
        charge(deposit_cap_cents=5000, days_late=0, damage_cents=0, lost=True) == 5000
    )


def test_equipment_and_loan_lifecycle() -> None:
    store = make_store()
    seed_live(store)
    with pytest.raises(ConflictError):
        seed_equipment(store)
    with pytest.raises(NotFoundError):
        accessibility.get_equipment(store, "WC-404")
    with pytest.raises(ValidationError) as exc:
        loan(store, deposit_collected="20.00")
    assert exc.value.code == "deposit_mismatch"
    created = loan(store)
    assert created["status"] == "active"
    assert created["due_on"] == created["loaned_on"] == "2023-02-01"
    assert accessibility.get_equipment(store, "WC-1")["status"] == "on-loan"
    # Cannot lend twice or change status behind the loan.
    with pytest.raises(ConflictError) as exc:
        loan(store, "LN-2")
    assert exc.value.code == "equipment_unavailable"
    with pytest.raises(ConflictError):
        accessibility.set_equipment_status(
            store, ACTOR, "WC-1", status="maintenance", reason="brake"
        )
    overdue = accessibility.list_loans(store, overdue_as_of="2023-02-03")
    assert [row["code"] for row in overdue] == ["LN-1"]
    assert overdue[0]["days_overdue"] == 2
    returned = accessibility.return_loan(store, ACTOR, "LN-1", on="2023-02-03")
    assert returned["charge_cents"] == 1000  # two late days
    assert returned["deposit_refunded_cents"] == 4000
    assert returned["equipment_status"] == "available"
    with pytest.raises(ConflictError):
        accessibility.return_loan(store, ACTOR, "LN-1", on="2023-02-03")
    assert ops.domain_violations(store) == []


def test_damage_loss_and_deposit_waiver() -> None:
    store = make_store()
    seed_live(store)
    seed_equipment(
        store, "SK-1", kind="sensory-kit", name="Sensory kit", deposit="20.00"
    )
    # Only a senior may waive the deposit.
    with pytest.raises(ConflictError) as exc:
        loan(store, "LN-W", equipment="SK-1", deposit_waived_by="EVE")
    assert exc.value.code == "senior_required"
    waived = loan(store, "LN-W", equipment="SK-1", deposit_waived_by="ANA")
    assert waived["deposit_collected_cents"] == 0
    damaged = accessibility.return_loan(
        store, ACTOR, "LN-W", condition="damaged", damage="35.00", on="2023-02-01"
    )
    assert damaged["charge_cents"] == 2000  # capped at deposit
    assert damaged["deposit_refunded_cents"] == 0
    assert damaged["equipment_status"] == "maintenance"
    # Maintenance blocks loans until serviced back to available.
    with pytest.raises(ConflictError):
        loan(store, "LN-X", equipment="SK-1")
    serviced = accessibility.set_equipment_status(
        store, ACTOR, "SK-1", status="available", on="2023-02-05"
    )
    assert serviced["last_maintenance_on"] == "2023-02-05"
    # Loss charges the whole deposit and retires the unit from use.
    loan(store, "LN-L")
    lost = accessibility.return_loan(
        store, ACTOR, "LN-L", condition="lost", on="2023-02-04"
    )
    assert lost["status"] == "lost"
    assert lost["charge_cents"] == 5000
    assert lost["equipment_status"] == "lost"
    with pytest.raises(ConflictError):
        accessibility.set_equipment_status(store, ACTOR, "WC-1", status="available")
    assert ops.domain_violations(store) == []


def test_maintenance_overdue_blocks_loan() -> None:
    store = make_store()
    seed_live(store)
    seed_equipment(
        store,
        "HL-1",
        kind="hearing-loop",
        name="Hearing loop",
        deposit="10.00",
        maintenance_interval_days=30,
        last_maintenance_on="2023-01-01",
        on="2023-01-05",
    )
    with pytest.raises(ConflictError) as exc:
        loan(store, "LN-H", equipment="HL-1", on="2023-02-01")
    assert exc.value.code == "maintenance_overdue"
    due = accessibility.due_accessibility(store, as_of="2023-02-01")
    assert any(row["code"] == "HL-1" and row["kind"] == "maintenance" for row in due)
    accessibility.set_equipment_status(
        store,
        ACTOR,
        "HL-1",
        status="maintenance",
        reason="annual service",
        on="2023-02-01",
    )
    accessibility.set_equipment_status(
        store, ACTOR, "HL-1", status="available", on="2023-02-02"
    )
    assert loan(store, "LN-H", equipment="HL-1", on="2023-02-02")["status"] == "active"


def test_quiet_session_clashes() -> None:
    store = make_store()
    seed_live(store)
    events.create_event(
        store,
        ACTOR,
        code="FEED-1",
        title="Reef feeding",
        kind="feeding-show",
        event_date="2023-02-02",
        start_time="11:00",
        duration_minutes=30,
        capacity=100,
        exhibit_code="REEF",
    )
    with pytest.raises(ConflictError) as exc:
        accessibility.schedule_quiet_session(
            store,
            ACTOR,
            code="Q-1",
            title="Sensory-friendly hour",
            session_date="2023-02-02",
            start_time="10:30",
            duration_minutes=60,
            exhibit_code="REEF",
            on="2023-01-05",
        )
    assert exc.value.code == "quiet_clash"
    quiet = accessibility.schedule_quiet_session(
        store,
        ACTOR,
        code="Q-1",
        title="Sensory-friendly hour",
        session_date="2023-02-02",
        start_time="09:00",
        duration_minutes=60,
        exhibit_code="REEF",
        on="2023-01-05",
    )
    assert quiet["ends_at"] == "10:00"
    # Another quiet session overlapping in the same exhibit clashes;
    # venue-wide would clash anywhere.
    with pytest.raises(ConflictError):
        accessibility.schedule_quiet_session(
            store,
            ACTOR,
            code="Q-2",
            title="Quiet hour",
            session_date="2023-02-02",
            start_time="09:30",
            on="2023-01-05",
        )
    # An experience session in the exhibit also breaks the quiet.
    experiences.create_experience(
        store,
        ACTOR,
        code="TOUR",
        name="Behind the scenes",
        kind="behind-the-scenes",
        capacity=6,
        price="25.00",
        on="2023-01-05",
    )
    experiences.schedule_session(
        store,
        ACTOR,
        "TOUR",
        code="TOUR-1",
        session_date="2023-02-03",
        start_time="09:00",
        exhibit_code="REEF",
        on="2023-01-05",
    )
    with pytest.raises(ConflictError):
        accessibility.schedule_quiet_session(
            store,
            ACTOR,
            code="Q-3",
            title="Quiet hour",
            session_date="2023-02-03",
            start_time="09:30",
            exhibit_code="REEF",
            on="2023-01-05",
        )
    with pytest.raises(ValidationError):
        accessibility.set_quiet_status(store, ACTOR, "Q-1", status="cancelled")
    done = accessibility.set_quiet_status(
        store, ACTOR, "Q-1", status="completed", on="2023-02-02"
    )
    assert done["status"] == "completed"
    assert ops.domain_violations(store) == []


def test_assistance_state_machine() -> None:
    store = make_store()
    seed_live(store)
    request = accessibility.create_assistance(
        store,
        ACTOR,
        code="AS-1",
        guest_name="Jo",
        kind="mobility",
        needed_on="2023-02-01",
        description="Wheelchair escort to the reef gallery",
        exhibit_code="REEF",
        start_time="10:00",
        on="2023-01-30",
    )
    assert request["status"] == "open"
    with pytest.raises(ConflictError):
        accessibility.set_assistance_status(
            store, ACTOR, "AS-1", status="completed", outcome="done"
        )
    assigned = accessibility.assign_assistance(store, ACTOR, "AS-1", "EVE")
    assert assigned["status"] == "assigned"
    assert assigned["keeper_code"] == "EVE"
    accessibility.set_assistance_status(store, ACTOR, "AS-1", status="in-progress")
    with pytest.raises(ValidationError) as exc:
        accessibility.set_assistance_status(store, ACTOR, "AS-1", status="completed")
    assert exc.value.code == "outcome_required"
    completed = accessibility.set_assistance_status(
        store,
        ACTOR,
        "AS-1",
        status="completed",
        outcome="Escorted to gallery and settled",
        on="2023-02-01",
    )
    assert completed["completed_on"] == "2023-02-01"
    with pytest.raises(ConflictError):
        accessibility.assign_assistance(store, ACTOR, "AS-1", "ANA")
    # Inactive keepers cannot take requests.
    keepers.set_keeper_status(store, ACTOR, "EVE", status="on-leave")
    accessibility.create_assistance(
        store,
        ACTOR,
        code="AS-2",
        guest_name="Rin",
        kind="visual",
        needed_on="2023-02-02",
        description="Audio-described tour",
        on="2023-01-30",
    )
    with pytest.raises(ConflictError) as exc:
        accessibility.assign_assistance(store, ACTOR, "AS-2", "EVE")
    assert exc.value.code == "keeper_not_active"
    cancelled = accessibility.set_assistance_status(
        store, ACTOR, "AS-2", status="cancelled", reason="guest cancelled visit"
    )
    assert cancelled["status"] == "cancelled"
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = make_store()
    seed_live(store)
    seed_equipment(store, "WC-2", name="Wheelchair 2")
    loan(store, "LN-1")
    loan(store, "LN-2", equipment="WC-2", guest_name="Rin")
    accessibility.return_loan(store, ACTOR, "LN-2", on="2023-02-01")
    accessibility.create_assistance(
        store,
        ACTOR,
        code="AS-1",
        guest_name="Jo",
        kind="hearing",
        needed_on="2023-02-03",
        description="Hearing loop fitting",
        on="2023-02-01",
    )
    accessibility.schedule_quiet_session(
        store,
        ACTOR,
        code="Q-1",
        title="Sensory-friendly hour",
        session_date="2023-02-04",
        start_time="09:00",
        exhibit_code="REEF",
        on="2023-02-01",
    )
    due = accessibility.due_accessibility(store, as_of="2023-02-03")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("LN-1", "overdue-loan") in kinds
    assert ("AS-1", "assistance") in kinds
    assert ("Q-1", "quiet-session") in kinds
    report = accessibility.accessibility_report(store, as_of="2023-02-03")
    assert report["units"] == 2
    assert report["on_loan"] == 1
    assert report["loans"] == 2
    assert report["overdue"] == 1
    assert report["assistance_requests"] == 1
    assert report["quiet_scheduled"] == 1
    wheelchair = report["by_kind"][0]
    assert wheelchair["kind"] == "wheelchair"
    assert wheelchair["loans_per_unit"] == 1.0
    assert wheelchair["utilisation_percent"] == 50.0


def test_import_validate_invariants() -> None:
    store = make_store()
    seed_live(store)
    loan(store)
    payload = ops.export_data(store)
    other = make_store()
    assert ops.import_data(other, ACTOR, payload)["domain_violations"] == []
    # Corrupt: equipment available while its loan is still active.
    store.conn.execute(
        "UPDATE access_equipment SET status = 'available' WHERE code = 'WC-1'"
    )
    violations = ops.domain_violations(store)
    assert any("active loans disagree" in v for v in violations)


def test_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["exhibit", "create", "REEF", "--name", "Reef"]) == 0
    assert (
        main(
            base
            + [
                "access",
                "equipment",
                "WC-1",
                "--kind",
                "wheelchair",
                "--name",
                "Wheelchair 1",
                "--deposit",
                "50.00",
                "--exhibit",
                "REEF",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "access",
                "loan",
                "WC-1",
                "--loan",
                "LN-1",
                "--guest-name",
                "Sam",
            ]
        )
        == 0
    )
    assert main(base + ["access", "return", "LN-1"]) == 0
    assert (
        main(
            base
            + [
                "access",
                "quiet",
                "Q-1",
                "--title",
                "Sensory-friendly hour",
                "--date",
                "2099-02-02",
                "--start-time",
                "09:00",
                "--exhibit",
                "REEF",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "access",
                "assistance",
                "AS-1",
                "--guest-name",
                "Jo",
                "--kind",
                "mobility",
                "--needed-on",
                "2099-02-02",
                "--description",
                "Escort to gallery",
            ]
        )
        == 0
    )
    assert main(base + ["keeper", "create", "EVE", "--name", "Eve"]) == 0
    assert main(base + ["access", "assign", "AS-1", "--keeper", "EVE"]) == 0
    assert (
        main(
            base
            + [
                "access",
                "assistance-status",
                "AS-1",
                "--status",
                "completed",
                "--outcome",
                "Escorted",
            ]
        )
        == 0
    )
    assert main(base + ["--json", "access", "report"]) == 0
    assert main(base + ["access", "due"]) == 0
    assert main(base + ["access", "equipment-list"]) == 0
    assert main(base + ["access", "loans"]) == 0
    assert main(base + ["access", "quiet-list"]) == 0
    assert main(base + ["access", "assistance-list"]) == 0
    out = capsys.readouterr().out
    assert "wheelchair" in out
    assert main(base + ["access", "loan-show", "LN-404"]) == 1
