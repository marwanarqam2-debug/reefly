"""Preventive-health calendar: protocols, generation, escalation."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import health, ops, preventive, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store)  # CLOWN
    seed_species(
        store,
        code="TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on=day(-400),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TANGS-1",
        species_code="TANG",
        tank_code="REEF-1",
        quantity=2,
        acquired_on=day(-10),
    )
    return store


def bloodwork(store, **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "code": "BLOOD-CLOWN",
        "name": "Annual clownfish bloodwork",
        "kind": "bloodwork",
        "interval_days": 365,
        "species_code": "CLOWN",
        "grace_days": 14,
        "initial_offset_days": 30,
        "priority": "important",
        "requires_vet": True,
    }
    kwargs.update(overrides)
    return preventive.create_protocol(store, ACTOR, **kwargs)


def test_migration_66_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 66
    assert store.table_exists("preventive_protocols")
    assert store.table_exists("preventive_tasks")


def test_migration_66_upgrades_a_65_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (65)")
    for version, sql in MIGRATIONS:
        if version <= 65:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as store:
        assert store.schema_version() >= 66
        assert store.table_exists("preventive_tasks")


def test_generate_is_idempotent_and_species_scoped() -> None:
    store = seeded()
    bloodwork(store)
    preventive.create_protocol(
        store,
        ACTOR,
        code="WEIGH-ALL",
        name="Quarterly weigh-in",
        kind="weight-review",
        interval_days=90,
        initial_offset_days=90,
    )
    result = preventive.generate_tasks(store, ACTOR, horizon_days=30)
    # Clown bloodwork long overdue (acquired -400 + 30); weigh-in for
    # clowns due -310; tang weigh-in due +80, outside the horizon.
    assert result["created"] == 2
    assert preventive.generate_tasks(store, ACTOR, horizon_days=30)["created"] == 0
    due = preventive.due_tasks(store)
    assert {t["specimen_code"] for t in due} == {"CLOWNS-1"}
    # Weigh-in is a full interval late (escalated); annual bloodwork
    # is past grace but not yet a full interval late (overdue).
    assert {t["escalation"] for t in due} == {"escalated", "overdue"}
    schedule = preventive.specimen_schedule(store, "TANGS-1")
    assert [p["protocol_code"] for p in schedule["protocols"]] == ["WEIGH-ALL"]
    assert schedule["protocols"][0]["next_due_on"] == day(80)


def test_complete_vet_protocol_writes_health_check() -> None:
    store = seeded()
    bloodwork(store)
    preventive.generate_tasks(store, ACTOR)
    task = preventive.due_tasks(store)[0]
    with pytest.raises(ValidationError) as exc:
        preventive.complete_task(store, ACTOR, task["id"])
    assert exc.value.code == "condition_required"
    done = preventive.complete_task(
        store,
        ACTOR,
        task["id"],
        condition="good",
        weight_kg=0.04,
        outcome="panel normal",
    )
    assert done["status"] == "completed"
    assert done["health_check_id"] is not None
    assert done["next_due_on"] == day(365)
    checks = health.list_checks(store, "CLOWNS-1")
    assert checks[0]["kind"] == "vet"
    assert checks[0]["weight_kg"] == pytest.approx(0.04)
    with pytest.raises(ConflictError):
        preventive.complete_task(store, ACTOR, task["id"], condition="good")
    # Next cycle generates only inside its horizon.
    assert preventive.generate_tasks(store, ACTOR, horizon_days=30)["created"] == 0
    assert preventive.generate_tasks(store, ACTOR, horizon_days=400)["created"] == 1


def test_defer_caps_and_skip_cycle_basis() -> None:
    store = seeded()
    preventive.create_protocol(
        store,
        ACTOR,
        code="DEWORM",
        name="Deworming",
        kind="deworming",
        interval_days=180,
        species_code="CLOWN",
        initial_offset_days=0,
        grace_days=7,
    )
    preventive.generate_tasks(store, ACTOR)
    task = preventive.due_tasks(store)[0]
    due_on = task["due_on"]
    with pytest.raises(ValidationError):
        preventive.defer_task(store, ACTOR, task["id"], until=due_on, reason="x")
    with pytest.raises(ValidationError) as exc:
        preventive.defer_task(store, ACTOR, task["id"], until=day(200), reason="later")
    assert exc.value.code == "defer_too_far"
    deferred = preventive.defer_task(
        store,
        ACTOR,
        task["id"],
        until=(date.fromisoformat(due_on) + timedelta(days=10)).isoformat(),
        reason="tank under treatment",
    )
    assert deferred["status"] == "deferred"
    assert deferred["defer_count"] == 1
    skipped = preventive.skip_task(
        store, ACTOR, task["id"], reason="vet advised against this cycle"
    )
    # Next cycle runs from the original due date, not from today.
    assert (
        skipped["next_due_on"]
        == (date.fromisoformat(due_on) + timedelta(days=180)).isoformat()
    )


def test_pause_retire_and_escalation_levels() -> None:
    store = seeded()
    bloodwork(store, priority="routine", initial_offset_days=390)
    preventive.generate_tasks(store, ACTOR)
    due = preventive.due_tasks(store)
    assert due[0]["escalation"] == "due"  # 10d past due, inside grace
    preventive.set_protocol_status(store, ACTOR, "BLOOD-CLOWN", "paused")
    assert preventive.due_tasks(store) == []
    with pytest.raises(ConflictError):
        preventive.generate_tasks(store, ACTOR, protocol_code="BLOOD-CLOWN")
    preventive.set_protocol_status(store, ACTOR, "BLOOD-CLOWN", "active")
    retired = preventive.set_protocol_status(
        store, ACTOR, "BLOOD-CLOWN", "retired", reason="superseded"
    )
    assert retired["open_tasks"] == 0
    with pytest.raises(ConflictError):
        preventive.set_protocol_status(store, ACTOR, "BLOOD-CLOWN", "active")
    with pytest.raises(NotFoundError):
        preventive.get_protocol(store, "NOPE-1")


def test_report_compliance_and_calendar() -> None:
    store = seeded()
    preventive.create_protocol(
        store,
        ACTOR,
        code="EYE-ALL",
        name="Eye screen",
        kind="eye",
        interval_days=180,
        initial_offset_days=0,
        grace_days=14,
    )
    preventive.generate_tasks(store, ACTOR, horizon_days=0)
    tasks = preventive.due_tasks(store)
    assert len(tasks) == 2
    clown = next(t for t in tasks if t["specimen_code"] == "CLOWNS-1")
    tang = next(t for t in tasks if t["specimen_code"] == "TANGS-1")
    preventive.complete_task(store, ACTOR, tang["id"], on=day(0))
    preventive.complete_task(store, ACTOR, clown["id"], on=day(0))
    report = preventive.preventive_report(store)
    assert report["completed"] == 2
    # Tang due day(-10), completed today: inside 14d grace, on time.
    # Clown due day(-400): very late.
    assert report["compliance_percent"] == pytest.approx(50.0)
    assert report["per_protocol"][0]["late"] == 1
    assert preventive.calendar(store, days=30) == []
    assert ops.domain_violations(store) == []


def test_ops_invariant_catches_species_mismatch() -> None:
    store = seeded()
    bloodwork(store)
    preventive.generate_tasks(store, ACTOR)
    store.conn.execute("UPDATE preventive_tasks SET specimen_code = 'TANGS-1'")
    violations = ops.domain_violations(store)
    assert any("preventive task" in v for v in violations)


def test_cli_preventive_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str):  # type: ignore[no-untyped-def]
        assert main([*base, *argv]) == 0
        return json.loads(capsys.readouterr().out)

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef", "--visitor-capacity", "100")
    run(
        "tank",
        "create",
        "REEF-1",
        "--exhibit",
        "REEF",
        "--name",
        "Main",
        "--volume-litres",
        "120000",
        "--salinity-class",
        "marine",
        "--temp-min-c",
        "23",
        "--temp-max-c",
        "27",
        "--bioload-capacity-kg",
        "250",
    )
    run(
        "species",
        "create",
        "CLOWN",
        "--common-name",
        "Clownfish",
        "--scientific-name",
        "Amphiprion ocellaris",
        "--salinity-class",
        "marine",
        "--temp-min-c",
        "24",
        "--temp-max-c",
        "26",
        "--ph-min",
        "7.9",
        "--ph-max",
        "8.4",
        "--salinity-min-ppt",
        "30",
        "--salinity-max-ppt",
        "36",
        "--diet",
        "omnivore",
        "--temperament",
        "peaceful",
        "--adult-size-cm",
        "11",
        "--min-group-size",
        "2",
    )
    run(
        "specimen",
        "create",
        "CLOWNS-1",
        "--species",
        "CLOWN",
        "--tank",
        "REEF-1",
        "--quantity",
        "4",
    )
    run(
        "health-check",
        "protocol-create",
        "DEWORM",
        "--name",
        "Deworming",
        "--kind",
        "deworming",
        "--interval-days",
        "180",
        "--species",
        "CLOWN",
        "--initial-offset-days",
        "0",
    )
    generated = run("health-check", "preventive-generate")
    assert generated["created"] == 1
    due = run("health-check", "preventive-due")
    assert len(due) == 1
    done = run(
        "health-check",
        "preventive-complete",
        str(due[0]["id"]),
        "--condition",
        "good",
    )
    assert done["status"] == "completed"
    report = run("health-check", "preventive-report")
    assert report["completed"] == 1
