"""Drip acclimation: plan maths, pace flags, completion gates."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import acclimation, ops, specimens, water
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store)  # CLOWN, marine
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on=day(-10),
    )
    return store


def plan(store, **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "specimen_code": "CLOWNS-1",
        "tank_code": "REEF-1",
        "source_salinity": 30.0,
        "source_temperature": 24.0,
        "source_ph": 8.0,
        "container_litres": 10.0,
        "target_salinity": 34.0,
        "target_temperature": 25.0,
        "target_ph": 8.2,
    }
    kwargs.update(overrides)
    return acclimation.plan_session(store, ACTOR, **kwargs)


def test_migration_67_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 67
    assert store.table_exists("acclimation_sessions")
    assert store.table_exists("acclimation_readings")


def test_migration_67_upgrades_a_66_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (66)")
    for version, sql in MIGRATIONS:
        if version <= 66:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as store:
        assert store.schema_version() >= 67
        assert store.table_exists("acclimation_sessions")


def test_plan_duration_drivers_and_floor() -> None:
    salinity = acclimation.plan_duration(
        sensitivity="standard",
        source_salinity=30,
        target_salinity=34,
        source_temperature=24,
        target_temperature=25,
        source_ph=8.0,
        target_ph=8.2,
    )
    # 4 ppt at 2 ppt/h = 120 min beats 1C/1.5 = 40 and 0.2/0.3 = 40.
    assert salinity["required_minutes"] == 120
    assert salinity["driving_parameter"] == "salinity"
    fragile = acclimation.plan_duration(
        sensitivity="fragile",
        source_salinity=30,
        target_salinity=34,
        source_temperature=24,
        target_temperature=25,
        source_ph=8.0,
        target_ph=8.2,
    )
    assert fragile["required_minutes"] == 480
    identical = acclimation.plan_duration(
        sensitivity="standard",
        source_salinity=34,
        target_salinity=34,
        source_temperature=25,
        target_temperature=25,
        source_ph=8.2,
        target_ph=8.2,
    )
    assert identical["required_minutes"] == acclimation.MIN_MINUTES
    with pytest.raises(ValidationError) as exc:
        acclimation.plan_duration(
            sensitivity="fragile",
            source_salinity=10,
            target_salinity=35,
            source_temperature=20,
            target_temperature=25,
            source_ph=7.0,
            target_ph=8.2,
        )
    assert exc.value.code == "transition_too_long"


def test_plan_computes_drip_rate_and_refuses_second_open() -> None:
    store = seeded()
    session = plan(store)
    assert session["status"] == "planned"
    assert session["required_minutes"] == 120
    # 10 L x 3 exchanges over 120 min = 250 ml/min.
    assert session["drip_ml_per_min"] == 250.0
    with pytest.raises(ConflictError) as exc:
        plan(store)
    assert exc.value.code == "session_already_open"
    acclimation.abort_session(store, ACTOR, session["id"], reason="bag leaked")
    again = plan(store)
    assert again["id"] != session["id"]


def test_plan_refusals() -> None:
    store = seeded()
    seed_tank(store, code="FRESH-1", salinity_class="fresh")
    with pytest.raises(ConflictError) as exc:
        plan(store, tank_code="FRESH-1")
    assert exc.value.code == "salinity_class_mismatch"
    with pytest.raises(ValidationError) as exc:
        plan(store, source_salinity=20.0)  # 14 ppt gap, standard
    assert exc.value.code == "gap_too_large_for_standard"
    sensitive = plan(store, source_salinity=20.0, sensitivity="sensitive")
    assert sensitive["required_minutes"] == 840
    with pytest.raises(NotFoundError):
        acclimation.get_session(store, 9999)


def test_targets_come_from_latest_water_test() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        plan(
            store,
            target_salinity=None,
            target_temperature=None,
            target_ph=None,
        )
    assert exc.value.code == "target_unknown"
    water.record_test(
        store,
        ACTOR,
        "REEF-1",
        temperature=25.0,
        ph=8.2,
        salinity=34.0,
    )
    session = plan(store, target_salinity=None, target_temperature=None, target_ph=None)
    assert session["target_salinity_ppt"] == 34.0
    assert session["required_minutes"] == 120


def test_readings_flag_pace_and_overshoot() -> None:
    store = seeded()
    session = plan(store)
    with pytest.raises(ConflictError) as exc:
        acclimation.record_reading(
            store, ACTOR, session["id"], elapsed_minutes=10, salinity=31.0
        )
    assert exc.value.code == "session_not_running"
    acclimation.start_session(store, ACTOR, session["id"])
    on_pace = acclimation.record_reading(
        store, ACTOR, session["id"], elapsed_minutes=60, salinity=32.0
    )
    assert on_pace["flagged"] is False
    assert on_pace["expected"]["salinity_ppt"] == 32.0
    with pytest.raises(ValidationError) as exc:
        acclimation.record_reading(
            store, ACTOR, session["id"], elapsed_minutes=30, salinity=31.0
        )
    assert exc.value.code == "elapsed_before_last"
    with pytest.raises(ValidationError) as exc:
        acclimation.record_reading(store, ACTOR, session["id"], elapsed_minutes=70)
    assert exc.value.code == "reading_empty"
    fast = acclimation.record_reading(
        store, ACTOR, session["id"], elapsed_minutes=70, salinity=33.9
    )
    assert fast["flagged"] is True
    assert "ahead of the planned pace" in fast["flag_reason"]
    over = acclimation.record_reading(
        store, ACTOR, session["id"], elapsed_minutes=80, salinity=35.0
    )
    assert "overshot" in over["flag_reason"]
    readings = acclimation.list_readings(store, session["id"])
    assert [r["elapsed_minutes"] for r in readings] == [60, 70, 80]
    shown = acclimation.get_session(store, session["id"])
    assert shown["flagged_readings"] == 2
    assert shown["progress_percent"] == pytest.approx(66.7, abs=0.1)


def test_completion_gates_and_extend() -> None:
    store = seeded()
    session = plan(store)
    acclimation.start_session(store, ACTOR, session["id"])
    with pytest.raises(ConflictError) as exc:
        acclimation.complete_session(
            store,
            ACTOR,
            session["id"],
            elapsed_minutes=90,
            final_salinity=34.0,
            final_temperature=25.0,
            final_ph=8.2,
        )
    assert exc.value.code == "completed_too_early"
    with pytest.raises(ConflictError) as exc:
        acclimation.complete_session(
            store,
            ACTOR,
            session["id"],
            elapsed_minutes=120,
            final_salinity=32.0,
            final_temperature=25.0,
            final_ph=8.2,
        )
    assert exc.value.code == "final_out_of_tolerance"
    extended = acclimation.extend_session(
        store, ACTOR, session["id"], extra_minutes=30, reason="still cloudy"
    )
    assert extended["planned_minutes"] == 150
    done = acclimation.complete_session(
        store,
        ACTOR,
        session["id"],
        elapsed_minutes=155,
        final_salinity=33.8,
        final_temperature=25.2,
        final_ph=8.15,
        outcome="released calmly",
    )
    assert done["status"] == "completed"
    assert done["actual_minutes"] == 155
    with pytest.raises(ConflictError):
        acclimation.abort_session(store, ACTOR, session["id"], reason="late")
    report = acclimation.acclimation_report(store)
    assert report["completed"] == 1
    assert report["avg_actual_minutes"] == 155.0
    assert report["readings"] == 1  # the final reading
    assert ops.domain_violations(store) == []


def test_list_filters_and_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    store = seeded()
    session = plan(store)
    assert len(acclimation.list_sessions(store, status="planned")) == 1
    assert acclimation.list_sessions(store, status="completed") == []
    assert len(acclimation.list_sessions(store, specimen_code="CLOWNS-1")) == 1

    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str) -> dict:
        assert main([*base, *argv]) == 0
        return json.loads(capsys.readouterr().out)

    run("init")
    run(
        "exhibit",
        "create",
        "REEF",
        "--name",
        "Reef",
        "--theme",
        "reef",
        "--visitor-capacity",
        "100",
        "--opened-on",
        "2024-01-01",
    )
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
        "2",
        "--bioload-kg",
        "0.05",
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
        "2",
    )
    planned = run(
        "health-check",
        "acclimation-plan",
        "--specimen",
        "CLOWNS-1",
        "--tank",
        "REEF-1",
        "--source-salinity",
        "30",
        "--source-temperature",
        "24",
        "--source-ph",
        "8.0",
        "--container-litres",
        "10",
        "--target-salinity",
        "34",
        "--target-temperature",
        "25",
        "--target-ph",
        "8.2",
    )
    assert planned["required_minutes"] == 120
    sid = str(planned["id"])
    run("health-check", "acclimation-start", sid)
    reading = run(
        "health-check",
        "acclimation-reading",
        sid,
        "--elapsed-minutes",
        "60",
        "--salinity",
        "32",
    )
    assert reading["flagged"] is False
    done = run(
        "health-check",
        "acclimation-complete",
        sid,
        "--elapsed-minutes",
        "120",
        "--final-salinity",
        "34",
        "--final-temperature",
        "25",
        "--final-ph",
        "8.2",
    )
    assert done["status"] == "completed"
    report = run("health-check", "acclimation-report")
    assert report["completed"] == 1
    assert session["id"] == 1
