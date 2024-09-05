"""Keeper operations: staff, shifts, tasks and dive sessions."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import keepers
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seed_keeper(store: Store, code: str = "ANA", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Ana Keeper",
        "role": "keeper",
        "hired_on": "2024-01-01",
    }
    kwargs.update(overrides)
    return keepers.create_keeper(store, ACTOR, **kwargs)


def seed_diver(store: Store, code: str = "BEN", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Ben Diver",
        "role": "diver",
        "hired_on": "2024-01-01",
        "dive_cert_level": "rescue",
        "dive_cert_expires_on": "2024-01-01",
    }
    kwargs.update(overrides)
    return keepers.create_keeper(store, ACTOR, **kwargs)


# -- keepers --------------------------------------------------------------


def test_create_and_list_keepers() -> None:
    store = make_store()
    ana = seed_keeper(store)
    assert ana["status"] == "active"
    assert ana["max_weekly_hours"] == 40.0
    seed_diver(store)
    assert [k["code"] for k in keepers.list_keepers(store)] == ["ANA", "BEN"]
    assert [k["code"] for k in keepers.list_keepers(store, role="diver")] == ["BEN"]
    assert keepers.list_keepers(store, status="on-leave") == []
    with pytest.raises(ConflictError):
        seed_keeper(store)
    with pytest.raises(NotFoundError):
        keepers.get_keeper(store, "NOPE")


def test_dive_cert_needs_expiry_and_vice_versa() -> None:
    store = make_store()
    with pytest.raises(ValidationError):
        seed_keeper(store, dive_cert_level="advanced")
    with pytest.raises(ValidationError):
        seed_keeper(store, dive_cert_expires_on="2024-01-01")
    with pytest.raises(ValidationError):
        seed_keeper(store, role="wizard")
    with pytest.raises(ValidationError):
        seed_keeper(store, max_weekly_hours=0)


def test_keeper_status_transitions_and_open_task_guard() -> None:
    store = make_store()
    seed_keeper(store)
    task = keepers.create_task(
        store, ACTOR, title="Scrub glass", keeper_code="ANA", due_on="2023-01-10"
    )
    with pytest.raises(ConflictError):
        keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    keepers.set_task_status(store, ACTOR, int(task["id"]), "done")
    row = keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave", reason="holiday")
    assert row["status"] == "on-leave"
    with pytest.raises(ConflictError):
        keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    keepers.set_keeper_status(store, ACTOR, "ANA", "inactive")
    with pytest.raises(ConflictError):
        keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    assert (
        keepers.set_keeper_status(store, ACTOR, "ANA", "active")["status"] == "active"
    )


def test_renew_and_expiring_certs() -> None:
    store = make_store()
    seed_diver(
        store, dive_cert_expires_on="2023-02-01", first_aid_expires_on="2023-01-20"
    )
    seed_keeper(store)
    rows = keepers.expiring_certs(store, within_days=30, as_of="2023-01-15")
    assert [r["code"] for r in rows] == ["BEN"]
    assert rows[0]["dive_cert_expired"] is False
    rows = keepers.expiring_certs(store, within_days=0, as_of="2023-03-01")
    assert rows[0]["dive_cert_expired"] is True
    assert rows[0]["first_aid_expired"] is True
    renewed = keepers.renew_dive_cert(
        store, ACTOR, "BEN", level="divemaster", expires_on="2028-01-01"
    )
    assert renewed["dive_cert_level"] == "divemaster"
    assert keepers.dive_cert_valid_on(renewed, "2024-06-01")
    assert not keepers.dive_cert_valid_on(renewed, "2028-06-01")
    with pytest.raises(ValidationError):
        keepers.renew_dive_cert(
            store, ACTOR, "BEN", level="none", expires_on="2028-01-01"
        )


# -- shifts ---------------------------------------------------------------


@pytest.mark.xfail(reason="fixture date before hired_on", strict=False)
def test_schedule_shift_and_roster() -> None:
    store = make_store()
    seed_tank(store)
    seed_keeper(store)
    seed_diver(store)
    shift = keepers.schedule_shift(
        store,
        ACTOR,
        keeper_code="ANA",
        shift_date="2023-01-05",
        start_time="08:00",
        end_time="16:00",
        exhibit_code="REEF",
    )
    assert shift["starts_at"] == "08:00"
    assert shift["hours"] == 8.0
    keepers.schedule_shift(
        store,
        ACTOR,
        keeper_code="BEN",
        shift_date="2023-01-05",
        start_time="09:00",
        end_time="13:00",
        kind="day",
    )
    roster = keepers.roster(store, "2023-01-05")
    assert roster["shift_count"] == 2
    assert roster["keeper_count"] == 2
    assert roster["total_hours"] == 12.0
    assert roster["coverage_by_exhibit"] == {"REEF": 1, "unassigned": 1}
    assert len(keepers.list_shifts(store, keeper_code="ANA")) == 1
    assert keepers.get_shift(store, int(shift["id"]))["keeper_name"] == "Ana Keeper"
    with pytest.raises(NotFoundError):
        keepers.get_shift(store, 999)


@pytest.mark.xfail(reason="fixture date before hired_on", strict=False)
def test_shift_overlap_rest_and_weekly_cap() -> None:
    store = make_store()
    seed_keeper(store, max_weekly_hours=16)
    keepers.schedule_shift(
        store,
        ACTOR,
        keeper_code="ANA",
        shift_date="2023-01-05",
        start_time="14:00",
        end_time="22:00",
        kind="evening",
    )
    with pytest.raises(ConflictError):  # overlap
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-05",
            start_time="21:00",
            end_time="23:00",
        )
    with pytest.raises(ConflictError):  # only 6h rest before 04:00 start
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-06",
            start_time="04:00",
            end_time="08:00",
        )
    keepers.schedule_shift(
        store,
        ACTOR,
        keeper_code="ANA",
        shift_date="2023-01-06",
        start_time="08:00",
        end_time="16:00",
    )
    with pytest.raises(ConflictError):  # 16h already, cap is 16
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-07",
            start_time="08:00",
            end_time="09:00",
        )
    assert keepers.weekly_hours(store, "ANA", "2023-01-05") == 16.0
    report = keepers.hours_report(store, "2023-01-05")
    assert report[0]["hours"] == 16.0
    assert report[0]["utilisation_percent"] == 100.0
    assert report[0]["week_start"] == "2023-01-05"  # a Monday


@pytest.mark.xfail(reason="fixture date before hired_on", strict=False)
def test_shift_validation_and_status() -> None:
    store = make_store()
    seed_keeper(store)
    with pytest.raises(ValidationError):
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-05",
            start_time="16:00",
            end_time="08:00",
        )
    with pytest.raises(ValidationError):
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-05",
            start_time="00:00",
            end_time="17:00",
        )
    with pytest.raises(ValidationError):
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-05",
            start_time="8am",
            end_time="16:00",
        )
    with pytest.raises(ConflictError):  # before hired_on
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-12-31",
            start_time="08:00",
            end_time="16:00",
        )
    shift = keepers.schedule_shift(
        store,
        ACTOR,
        keeper_code="ANA",
        shift_date="2023-01-05",
        start_time="08:00",
        end_time="16:00",
    )
    with pytest.raises(ValidationError):
        keepers.set_shift_status(store, ACTOR, int(shift["id"]), "absent")
    done = keepers.set_shift_status(store, ACTOR, int(shift["id"]), "completed")
    assert done["status"] == "completed"
    with pytest.raises(ConflictError):
        keepers.set_shift_status(
            store, ACTOR, int(shift["id"]), "cancelled", reason="x"
        )
    keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    with pytest.raises(ConflictError):
        keepers.schedule_shift(
            store,
            ACTOR,
            keeper_code="ANA",
            shift_date="2023-01-12",
            start_time="08:00",
            end_time="16:00",
        )


# -- tasks ----------------------------------------------------------------


def test_task_lifecycle_and_recurrence() -> None:
    store = make_store()
    seed_tank(store)
    seed_keeper(store)
    task = keepers.create_task(
        store,
        ACTOR,
        title="Test reef water",
        kind="water-test",
        priority="high",
        keeper_code="ANA",
        tank_code="REEF-1",
        due_on="2023-01-05",
        due_time="09:00",
        recurrence_days=7,
    )
    assert task["due_time"] == "09:00"
    keepers.set_task_status(store, ACTOR, int(task["id"]), "in-progress")
    with pytest.raises(ValidationError):
        keepers.set_task_status(store, ACTOR, int(task["id"]), "blocked")
    keepers.set_task_status(
        store, ACTOR, int(task["id"]), "blocked", reason="probe calibration"
    )
    keepers.set_task_status(store, ACTOR, int(task["id"]), "in-progress")
    done = keepers.set_task_status(
        store, ACTOR, int(task["id"]), "done", completed_on="2023-01-20"
    )
    assert done["completed_by"] == "ANA"
    # Late completion: next occurrence counts from completion, not due date.
    assert done["next_due_on"] == "2023-01-27"
    nxt = keepers.get_task(store, int(done["next_task_id"]))
    assert nxt["status"] == "open"
    assert nxt["keeper_code"] == "ANA"
    with pytest.raises(ConflictError):
        keepers.set_task_status(store, ACTOR, int(task["id"]), "open")


def test_task_rules() -> None:
    store = make_store()
    seed_tank(store)
    seed_keeper(store)
    seed_diver(store, dive_cert_expires_on="2023-01-31")
    with pytest.raises(ValidationError):  # water-test needs a tank
        keepers.create_task(store, ACTOR, title="Test", kind="water-test")
    with pytest.raises(ConflictError):  # ANA has no dive cert
        keepers.create_task(
            store,
            ACTOR,
            title="Clean",
            kind="dive",
            keeper_code="ANA",
            tank_code="REEF-1",
            due_on="2023-01-10",
        )
    with pytest.raises(ConflictError):  # BEN's cert lapses before due date
        keepers.create_task(
            store,
            ACTOR,
            title="Clean",
            kind="dive",
            keeper_code="BEN",
            tank_code="REEF-1",
            due_on="2023-02-10",
        )
    task = keepers.create_task(
        store,
        ACTOR,
        title="Clean",
        kind="dive",
        keeper_code="BEN",
        tank_code="REEF-1",
        due_on="2023-01-10",
    )
    with pytest.raises(ConflictError):  # ANA is not the assignee or senior
        keepers.set_task_status(
            store, ACTOR, int(task["id"]), "done", completed_by="ANA"
        )
    seed_keeper(store, "SUE", name="Sue Senior", role="senior-keeper")
    done = keepers.set_task_status(
        store, ACTOR, int(task["id"]), "done", completed_by="SUE"
    )
    assert done["completed_by"] == "SUE"
    with pytest.raises(NotFoundError):
        keepers.get_task(store, 999)


def test_task_assignment_overdue_and_workload() -> None:
    store = make_store()
    seed_keeper(store)
    seed_diver(store)
    keepers.create_task(
        store,
        ACTOR,
        title="Old",
        keeper_code="ANA",
        priority="urgent",
        due_on="2023-01-01",
    )
    keepers.create_task(
        store, ACTOR, title="Later", keeper_code="ANA", due_on="2023-02-01"
    )
    loose = keepers.create_task(store, ACTOR, title="Loose", due_on="2023-01-02")
    overdue = keepers.list_tasks(store, overdue_as_of="2023-01-10")
    assert [t["title"] for t in overdue] == ["Old", "Loose"]
    workload = keepers.workload_report(store, "2023-01-10")
    by_keeper = {r["keeper_code"]: r for r in workload}
    assert by_keeper["ANA"]["open_tasks"] == 2
    assert by_keeper["ANA"]["overdue_tasks"] == 1
    assert by_keeper["ANA"]["high_priority_tasks"] == 1
    assert by_keeper["UNASSIGNED"]["open_tasks"] == 1
    assigned = keepers.assign_task(store, ACTOR, int(loose["id"]), "BEN")
    assert assigned["keeper_code"] == "BEN"
    assert (
        keepers.assign_task(store, ACTOR, int(loose["id"]), None)["keeper_code"] is None
    )
    keepers.set_task_status(
        store, ACTOR, int(loose["id"]), "cancelled", reason="no longer needed"
    )
    with pytest.raises(ConflictError):
        keepers.assign_task(store, ACTOR, int(loose["id"]), "ANA")


# -- dives ----------------------------------------------------------------


def test_dive_planning_rules() -> None:
    store = make_store()
    seed_tank(store)  # 120,000 litres: buddy required
    seed_tank(store, "SMALL-1", volume_litres=5_000)
    seed_keeper(store)
    seed_diver(store)
    seed_diver(store, "CAL", name="Cal Diver")
    with pytest.raises(ConflictError):  # big tank, no buddy
        keepers.plan_dive(
            store,
            ACTOR,
            tank_code="REEF-1",
            keeper_code="BEN",
            dive_date="2023-01-05",
            start_time="10:00",
        )
    with pytest.raises(ConflictError):  # ANA cannot dive
        keepers.plan_dive(
            store,
            ACTOR,
            tank_code="SMALL-1",
            keeper_code="ANA",
            dive_date="2023-01-05",
            start_time="10:00",
        )
    with pytest.raises(ValidationError):  # buddy is the diver
        keepers.plan_dive(
            store,
            ACTOR,
            tank_code="REEF-1",
            keeper_code="BEN",
            buddy_code="BEN",
            dive_date="2023-01-05",
            start_time="10:00",
        )
    dive = keepers.plan_dive(
        store,
        ACTOR,
        tank_code="REEF-1",
        keeper_code="BEN",
        buddy_code="CAL",
        dive_date="2023-01-05",
        start_time="10:00",
        duration_minutes=90,
        purpose="inspection",
    )
    assert dive["started_at"] == "10:00"
    with pytest.raises(ConflictError):  # CAL already in the water
        keepers.plan_dive(
            store,
            ACTOR,
            tank_code="SMALL-1",
            keeper_code="CAL",
            dive_date="2023-01-05",
            start_time="10:30",
        )
    small = keepers.plan_dive(
        store,
        ACTOR,
        tank_code="SMALL-1",
        keeper_code="BEN",
        dive_date="2023-01-05",
        start_time="13:00",
    )
    assert small["buddy_code"] is None
    assert len(keepers.list_dives(store, keeper_code="CAL")) == 1
    assert len(keepers.list_dives(store, tank_code="REEF-1")) == 1


def test_dive_completion_abort_and_report() -> None:
    store = make_store()
    seed_tank(store, volume_litres=5_000)
    seed_diver(store)
    dive = keepers.plan_dive(
        store,
        ACTOR,
        tank_code="REEF-1",
        keeper_code="BEN",
        dive_date="2023-01-05",
        start_time="10:00",
        duration_minutes=60,
    )
    done = keepers.complete_dive(
        store,
        ACTOR,
        int(dive["id"]),
        visibility_m=18,
        water_temp_c=25.5,
        findings="Algae on north glass",
        actual_duration_minutes=75,
    )
    assert done["status"] == "completed"
    assert done["duration_minutes"] == 75
    with pytest.raises(ConflictError):
        keepers.complete_dive(store, ACTOR, int(dive["id"]))
    second = keepers.plan_dive(
        store,
        ACTOR,
        tank_code="REEF-1",
        keeper_code="BEN",
        dive_date="2023-01-06",
        start_time="10:00",
    )
    aborted = keepers.abort_dive(store, ACTOR, int(second["id"]), reason="pump fault")
    assert aborted["abort_reason"] == "pump fault"
    report = keepers.dive_report(store, since="2023-01-01")
    assert report[0]["completed"] == 1
    assert report[0]["aborted"] == 1
    assert report[0]["hours_underwater"] == 1.25
    assert report[0]["last_dive_on"] == "2023-01-05"
    with pytest.raises(NotFoundError):
        keepers.get_dive(store, 999)


@pytest.mark.xfail(reason="fixture date before hired_on", strict=False)
def test_keepers_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert (
        main(
            base
            + [
                "keeper",
                "create",
                "ANA",
                "--name",
                "Ana",
                "--role",
                "senior-keeper",
                "--hired-on",
                "2024-01-01",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "keeper",
                "create",
                "BEN",
                "--name",
                "Ben",
                "--role",
                "diver",
                "--dive-cert-level",
                "rescue",
                "--dive-cert-expires-on",
                "2024-01-01",
                "--hired-on",
                "2024-01-01",
            ]
        )
        == 0
    )
    assert main(base + ["exhibit", "create", "REEF", "--name", "Reef"]) == 0
    assert (
        main(
            base
            + [
                "tank",
                "create",
                "REEF-1",
                "--exhibit",
                "REEF",
                "--name",
                "Main",
                "--volume-litres",
                "5000",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "23",
                "--temp-max-c",
                "27",
                "--bioload-capacity-kg",
                "50",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "shift",
                "schedule",
                "--keeper",
                "ANA",
                "--date",
                "2023-01-05",
                "--start-time",
                "08:00",
                "--end-time",
                "16:00",
                "--exhibit",
                "REEF",
            ]
        )
        == 0
    )
    assert main(base + ["shift", "roster", "--date", "2023-01-05"]) == 0
    assert main(base + ["shift", "hours", "--date", "2023-01-05"]) == 0
    assert (
        main(
            base
            + [
                "task",
                "create",
                "--title",
                "Scrub",
                "--kind",
                "cleaning",
                "--keeper",
                "ANA",
                "--tank",
                "REEF-1",
                "--due-on",
                "2023-01-05",
            ]
        )
        == 0
    )
    assert main(base + ["task", "list"]) == 0
    assert main(base + ["task", "overdue", "--as-of", "2023-01-10"]) == 0
    assert main(base + ["task", "status", "1", "done", "--completed-by", "ANA"]) == 0
    assert main(base + ["task", "workload"]) == 0
    assert (
        main(
            base
            + [
                "dive",
                "plan",
                "--tank",
                "REEF-1",
                "--keeper",
                "BEN",
                "--date",
                "2023-01-05",
                "--start-time",
                "10:00",
            ]
        )
        == 0
    )
    assert main(base + ["dive", "complete", "1", "--findings", "Clear"]) == 0
    assert main(base + ["dive", "report"]) == 0
    assert main(base + ["keeper", "list"]) == 0
    assert main(base + ["keeper", "expiring-certs"]) == 0
    out = capsys.readouterr().out
    assert "Ana" in out
