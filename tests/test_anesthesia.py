"""Anesthesia: dose bands, fasting, approval, vitals, recovery."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import anesthesia, health, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store, min_group_size=1)
    for code, qty in (("SHARK-1", 1), ("CLOWNS-G", 4)):
        specimens.create_specimen(
            store,
            ACTOR,
            code=code,
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=qty,
            acquired_on=day(-400),
        )
    keepers.create_keeper(store, ACTOR, code="VET-1", name="Vera Vet", role="vet-tech")
    keepers.create_keeper(store, ACTOR, code="KEEP-1", name="Ken Keeper", role="keeper")
    return store


def plan(store, **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "specimen_code": "SHARK-1",
        "agent": "ms-222",
        "dose_rate": 100.0,
        "purpose": "health-check",
        "bath_litres": 50.0,
        "fasted_hours": 30.0,
    }
    kwargs.update(overrides)
    return anesthesia.plan_event(store, ACTOR, **kwargs)


def test_migration_70_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 70
    assert store.table_exists("anesthesia_events")
    assert store.table_exists("anesthesia_vitals")
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (69)")
    for version, sql in MIGRATIONS:
        if version <= 69:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 70
        assert upgraded.table_exists("anesthesia_events")


def test_dose_bands_and_computation() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        plan(store, dose_rate=1000.0)  # decimal-place error
    assert exc.value.code == "dose_out_of_band"
    with pytest.raises(ValidationError) as exc:
        plan(store, bath_litres=None)
    assert exc.value.code == "bath_volume_required"
    with pytest.raises(ValidationError) as exc:
        plan(store, specimen_code="CLOWNS-G")
    assert exc.value.code == "anesthesia_needs_individual"
    event = plan(store)
    assert event["route"] == "immersion"
    assert event["total_dose_mg"] == 5000.0  # 100 mg/L x 50 L
    assert event["fasting_met"] is True
    with pytest.raises(ConflictError) as exc:
        plan(store)
    assert exc.value.code == "anesthesia_already_open"


def test_injection_needs_fresh_weight() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        plan(
            store,
            agent="alfaxalone",
            dose_rate=5.0,
            bath_litres=None,
        )
    assert exc.value.code == "weight_required"
    health.record_check(
        store,
        ACTOR,
        "SHARK-1",
        condition="good",
        checked_on=day(-200),
        weight_kg=40.0,
    )
    with pytest.raises(ValidationError) as exc:
        plan(store, agent="alfaxalone", dose_rate=5.0, bath_litres=None)
    assert exc.value.code == "weight_stale"
    health.record_check(
        store,
        ACTOR,
        "SHARK-1",
        condition="good",
        checked_on=day(-5),
        weight_kg=42.0,
    )
    event = plan(store, agent="alfaxalone", dose_rate=5.0, bath_litres=None)
    assert event["weight_kg"] == 42.0
    assert event["total_dose_mg"] == 210.0


def test_approval_and_fasting_gates() -> None:
    store = seeded()
    event = plan(store, fasted_hours=4.0)
    with pytest.raises(ConflictError) as exc:
        anesthesia.approve_event(store, ACTOR, event["id"], approver="KEEP-1")
    assert exc.value.code == "approver_not_vet"
    approved = anesthesia.approve_event(store, ACTOR, event["id"], approver="VET-1")
    assert approved["status"] == "approved"
    with pytest.raises(ConflictError) as exc:
        anesthesia.start_event(store, ACTOR, event["id"])
    assert exc.value.code == "fasting_not_met"
    started = anesthesia.start_event(store, ACTOR, event["id"], fasted_hours=26.0)
    assert started["status"] == "in-progress"
    with pytest.raises(ConflictError) as exc:
        anesthesia.cancel_event(store, ACTOR, event["id"], reason="stop")
    assert exc.value.code == "anesthesia_not_cancellable"


def test_planner_cannot_approve_own_plan() -> None:
    store = seeded()
    event = anesthesia.plan_event(
        store,
        "VET-1",
        specimen_code="SHARK-1",
        agent="ms-222",
        dose_rate=100.0,
        purpose="tagging",
        bath_litres=50.0,
        fasted_hours=30.0,
    )
    with pytest.raises(ConflictError) as exc:
        anesthesia.approve_event(store, ACTOR, event["id"], approver="VET-1")
    assert exc.value.code == "approver_is_planner"


def test_vitals_adverse_and_recovery_flow() -> None:
    store = seeded()
    event = plan(store)
    anesthesia.approve_event(store, ACTOR, event["id"], approver="VET-1")
    anesthesia.start_event(store, ACTOR, event["id"])
    anesthesia.record_vitals(
        store,
        ACTOR,
        event["id"],
        elapsed_minutes=0,
        heart_rate_bpm=60.0,
        reflex_score=3,
    )
    with pytest.raises(ValidationError) as exc:
        anesthesia.record_vitals(
            store, ACTOR, event["id"], elapsed_minutes=0, reflex_score=1
        )
    assert exc.value.code == "vitals_out_of_order"
    bad = anesthesia.record_vitals(
        store,
        ACTOR,
        event["id"],
        elapsed_minutes=10,
        heart_rate_bpm=30.0,  # 50% below baseline
        reflex_score=0,
    )
    assert bad["adverse"] is True
    assert anesthesia.get_event(store, event["id"])["adverse_open"] is True
    anesthesia.begin_recovery(store, ACTOR, event["id"])
    anesthesia.record_vitals(
        store,
        ACTOR,
        event["id"],
        elapsed_minutes=30,
        heart_rate_bpm=55.0,
        reflex_score=3,
    )
    with pytest.raises(ConflictError) as exc:
        anesthesia.complete_event(store, ACTOR, event["id"], recovery_score=8)
    assert exc.value.code == "adverse_unreviewed"
    with pytest.raises(ConflictError) as exc:
        anesthesia.review_adverse(
            store,
            ACTOR,
            event["id"],
            review="dose high",
            reviewer="KEEP-1",
        )
    assert exc.value.code == "reviewer_not_vet"
    anesthesia.review_adverse(
        store,
        ACTOR,
        event["id"],
        review="transient bradycardia, resolved in recovery water",
        reviewer="VET-1",
    )
    with pytest.raises(ValidationError) as exc:
        anesthesia.complete_event(store, ACTOR, event["id"], recovery_score=5)
    assert exc.value.code == "observation_note_required"
    done = anesthesia.complete_event(
        store,
        ACTOR,
        event["id"],
        recovery_score=5,
        observation_note="keeper watches hourly until evening",
    )
    assert done["status"] == "completed"
    report = anesthesia.anesthesia_report(store)
    assert report["completed"] == 1
    assert report["adverse_events"] == 1
    assert report["avg_recovery_score"] == 5.0
    # Cooldown: a fresh plan inside a week is refused...
    with pytest.raises(ConflictError) as exc:
        plan(store)
    assert exc.value.code == "anesthesia_cooldown"
    # ...unless it is a reasoned emergency.
    emergency = plan(
        store,
        purpose="emergency",
        emergency=True,
        emergency_reason="hooked line removal",
        fasted_hours=1.0,
    )
    assert emergency["emergency"] is True
    cancelled = anesthesia.cancel_event(
        store, ACTOR, emergency["id"], reason="line shed itself"
    )
    assert cancelled["status"] == "cancelled"
    due = anesthesia.anesthesia_due(store)
    assert due["open_adverse"] == []
    assert ops.domain_violations(store) == []


def test_emergency_and_lookup_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        plan(store, emergency=True)
    assert exc.value.code == "emergency_reason_required"
    with pytest.raises(ValidationError) as exc:
        plan(store, purpose="emergency")
    assert exc.value.code == "emergency_flag_required"
    with pytest.raises(NotFoundError):
        anesthesia.get_event(store, 999)
    assert anesthesia.list_events(store, status="planned") == []


def test_cli_anesthesia_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str) -> dict:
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
    run(
        "species",
        "create",
        "CLOWN",
        "--common-name",
        "Clown",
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
        "semi-aggressive",
        "--adult-size-cm",
        "11",
        "--min-group-size",
        "1",
        "--bioload-kg",
        "0.05",
    )
    run("specimen", "create", "SHARK-1", "--species", "CLOWN", "--tank", "REEF-1")
    run(
        "keeper",
        "create",
        "VET-1",
        "--name",
        "Vera Vet",
        "--role",
        "vet-tech",
    )
    event = run(
        "health-check",
        "anesthesia-plan",
        "--specimen",
        "SHARK-1",
        "--agent",
        "ms-222",
        "--dose-rate",
        "100",
        "--purpose",
        "health-check",
        "--bath-litres",
        "50",
        "--fasted-hours",
        "30",
    )
    assert event["total_dose_mg"] == 5000.0
    run(
        "health-check",
        "anesthesia-approve",
        str(event["id"]),
        "--approver",
        "VET-1",
    )
    run("health-check", "anesthesia-start", str(event["id"]))
    run(
        "health-check",
        "anesthesia-vitals",
        str(event["id"]),
        "--elapsed-minutes",
        "0",
        "--heart-rate",
        "60",
        "--reflex-score",
        "3",
    )
    run("health-check", "anesthesia-recover", str(event["id"]))
    run(
        "health-check",
        "anesthesia-vitals",
        str(event["id"]),
        "--elapsed-minutes",
        "20",
        "--heart-rate",
        "58",
        "--reflex-score",
        "3",
    )
    done = run(
        "health-check",
        "anesthesia-complete",
        str(event["id"]),
        "--recovery-score",
        "9",
    )
    assert done["status"] == "completed"
    report = run("health-check", "anesthesia-report")
    assert report["completed"] == 1
