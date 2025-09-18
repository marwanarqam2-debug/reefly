"""Ozone control: bands, residual trips, interlocks, restart gates."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, ozone, specimens
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store, volume_litres=50_000)
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-200),
    )
    keepers.create_keeper(
        store,
        ACTOR,
        code="SENIOR-1",
        name="Sana Senior",
        role="senior-keeper",
        hired_on=day(-500),
    )
    keepers.create_keeper(
        store,
        ACTOR,
        code="KEEPER-1",
        name="Kai Keeper",
        role="keeper",
        hired_on=day(-500),
    )
    return store


def system(store, **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "code": "OZ-1",
        "tank_code": "REEF-1",
        "capacity_g_h": 5.0,
        "contactor_litres": 2000.0,
        "installed_on": day(-100),
    }
    kwargs.update(overrides)
    return ozone.create_system(store, ACTOR, **kwargs)


def running(store):  # type: ignore[no-untyped-def]
    system(store)
    return ozone.set_status(store, ACTOR, "OZ-1", status="running")


def test_migration_75_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 75
    for table in (
        "ozone_systems",
        "ozone_readings",
        "ozone_interlock_tests",
        "ozone_incidents",
    ):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (74)")
    for version, sql in MIGRATIONS:
        if version <= 74:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 75
        assert upgraded.table_exists("ozone_systems")


def test_registration_gates() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        system(store, orp_min_mv=450.0, orp_max_mv=600.0)
    assert exc.value.code == "orp_band_implausible"
    with pytest.raises(ConflictError) as exc:
        system(store, carbon_polishing=False)
    assert exc.value.code == "carbon_polishing_required"
    with pytest.raises(ValidationError) as exc:
        system(store, capacity_g_h=100.0)  # 2 mg/L/h on 50 kL
    assert exc.value.code == "generator_oversized"
    created = system(store)
    assert created["status"] == "standby"
    assert created["orp_min_mv"] == 300.0
    with pytest.raises(ConflictError) as exc:
        system(store)
    assert exc.value.code == "system_exists"


def test_reading_verdicts_and_dose_gates() -> None:
    store = seeded()
    system(store)
    with pytest.raises(ConflictError) as exc:
        ozone.record_reading(
            store,
            ACTOR,
            "OZ-1",
            orp_mv=350,
            residual_mg_l=0.01,
            dose_g_h=2.0,
        )
    assert exc.value.code == "dose_while_not_running"
    ozone.set_status(store, ACTOR, "OZ-1", status="running")
    with pytest.raises(ValidationError) as exc:
        ozone.record_reading(
            store,
            ACTOR,
            "OZ-1",
            orp_mv=350,
            residual_mg_l=0.01,
            dose_g_h=9.0,
        )
    assert exc.value.code == "dose_over_capacity"
    ok = ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=350,
        residual_mg_l=0.01,
        dose_g_h=2.0,
        read_on=day(-10),
    )
    assert ok["verdict"] == "in-band"
    assert ok["dose_mg_l_h"] == 0.04
    low = ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=250,
        residual_mg_l=0.01,
        dose_g_h=2.0,
        read_on=day(-9),
    )
    assert low["verdict"] == "orp-low"
    high_residual = ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=380,
        residual_mg_l=0.08,
        dose_g_h=2.0,
        read_on=day(-8),
    )
    assert high_residual["verdict"] == "residual-high"
    assert ozone.get_system(store, "OZ-1")["status"] == "running"


def test_residual_trip_and_restart_gates() -> None:
    store = seeded()
    running(store)
    trip = ozone.record_reading(
        store,
        "KEEPER-1",
        "OZ-1",
        orp_mv=420,
        residual_mg_l=0.25,
        dose_g_h=4.0,
        read_on=day(-5),
    )
    assert trip["verdict"] == "trip"
    assert trip["system_status"] == "tripped"
    assert trip["incident_id"] is not None
    # A tripped system cannot sneak back through standby.
    with pytest.raises(ConflictError) as exc:
        ozone.set_status(store, ACTOR, "OZ-1", status="standby")
    assert exc.value.code == "status_move_refused"
    # Nor dose while tripped.
    with pytest.raises(ConflictError) as exc:
        ozone.record_reading(
            store,
            ACTOR,
            "OZ-1",
            orp_mv=350,
            residual_mg_l=0.01,
            dose_g_h=1.0,
            read_on=day(-4),
        )
    assert exc.value.code == "system_tripped"
    # Restart needs senior approval, interlock pass, safe reading.
    with pytest.raises(ConflictError) as exc:
        ozone.restart_system(
            store,
            ACTOR,
            "OZ-1",
            cause="carbon exhausted",
            approver="KEEPER-1",
        )
    assert exc.value.code == "approver_role"
    with pytest.raises(ConflictError) as exc:
        ozone.restart_system(
            store,
            ACTOR,
            "OZ-1",
            cause="carbon exhausted",
            approver="SENIOR-1",
        )
    assert exc.value.code == "interlock_test_required"
    ozone.record_interlock_test(
        store,
        ACTOR,
        "OZ-1",
        flow_switch=True,
        residual_sensor=True,
        carbon_bed=True,
        vent_destruct=True,
        tested_on=day(-4),
    )
    with pytest.raises(ConflictError) as exc:
        ozone.restart_system(
            store,
            ACTOR,
            "OZ-1",
            cause="carbon exhausted",
            approver="SENIOR-1",
        )
    assert exc.value.code == "safe_reading_required"
    ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=310,
        residual_mg_l=0.01,
        dose_g_h=0.0,
        read_on=day(-3),
    )
    restarted = ozone.restart_system(
        store,
        ACTOR,
        "OZ-1",
        cause="carbon bed replaced",
        approver="SENIOR-1",
        restarted_on=day(-3),
    )
    assert restarted["status"] == "running"
    incidents = ozone.list_incidents(store, status="closed")
    assert len(incidents) == 1
    assert incidents[0]["approved_by"] == "SENIOR-1"
    assert ops.domain_violations(store) == []


def test_tripper_cannot_approve_restart() -> None:
    store = seeded()
    running(store)
    ozone.record_reading(
        store,
        "SENIOR-1",
        "OZ-1",
        orp_mv=470,
        residual_mg_l=0.01,
        dose_g_h=4.0,
        read_on=day(-5),
    )
    assert ozone.get_system(store, "OZ-1")["status"] == "tripped"
    ozone.record_interlock_test(
        store,
        ACTOR,
        "OZ-1",
        flow_switch=True,
        residual_sensor=True,
        carbon_bed=True,
        vent_destruct=True,
        tested_on=day(-4),
    )
    ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=310,
        residual_mg_l=0.0,
        dose_g_h=0.0,
        read_on=day(-4),
    )
    with pytest.raises(ConflictError) as exc:
        ozone.restart_system(
            store,
            ACTOR,
            "OZ-1",
            cause="probe drift",
            approver="SENIOR-1",
        )
    assert exc.value.code == "approver_is_tripper"


def test_failed_interlock_trips_running_system() -> None:
    store = seeded()
    running(store)
    result = ozone.record_interlock_test(
        store,
        ACTOR,
        "OZ-1",
        flow_switch=False,
        residual_sensor=True,
        carbon_bed=True,
        vent_destruct=True,
        tested_on=day(-2),
    )
    assert result["passed"] is False
    assert result["failed_checks"] == "flow-switch"
    assert ozone.get_system(store, "OZ-1")["status"] == "tripped"
    due = ozone.ozone_due(store)
    assert len(due["tripped_systems"]) == 1
    assert len(due["open_incidents"]) == 1


def test_due_and_report() -> None:
    store = seeded()
    running(store)
    due = ozone.ozone_due(store)
    # Installed 100 days ago, never tested: overdue. Running with no
    # readings: stale.
    assert len(due["overdue_interlock_tests"]) == 1
    assert len(due["stale_readings"]) == 1
    ozone.record_interlock_test(
        store,
        ACTOR,
        "OZ-1",
        flow_switch=True,
        residual_sensor=True,
        carbon_bed=True,
        vent_destruct=True,
        tested_on=day(-1),
    )
    ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=350,
        residual_mg_l=0.01,
        dose_g_h=2.0,
        read_on=day(-1),
    )
    due = ozone.ozone_due(store)
    assert due["overdue_interlock_tests"] == []
    assert due["stale_readings"] == []
    report = ozone.ozone_report(store)
    assert report["running"] == 1
    assert report["in_band_percent"] == 100.0
    assert report["interlock_pass_percent"] == 100.0


def test_dose_plan_scales_and_caps() -> None:
    store = seeded()
    running(store)
    with pytest.raises(ConflictError) as exc:
        ozone.dose_plan(store, "OZ-1")
    assert exc.value.code == "reading_required"
    ozone.record_reading(
        store,
        ACTOR,
        "OZ-1",
        orp_mv=300,
        residual_mg_l=0.01,
        dose_g_h=2.0,
        read_on=day(-1),
    )
    plan = ozone.dose_plan(store, "OZ-1")
    # Target is mid-band 350; deficit 50 mV is two 25 mV steps at a
    # tenth of the 5 g/h capacity each: 1.0 g/h.
    assert plan["target_orp_mv"] == 350.0
    assert plan["deficit_mv"] == 50.0
    assert plan["suggested_dose_g_h"] == 1.0
    assert plan["capped_by"] == "deficit"
    at_target = ozone.dose_plan(store, "OZ-1", current_orp_mv=360)
    assert at_target["suggested_dose_g_h"] == 0.0
    deep = ozone.dose_plan(store, "OZ-1", current_orp_mv=50)
    # Uncapped would be 6 g/h; the volume cap is 25 g/h here, so
    # capacity is the binding cap.
    assert deep["suggested_dose_g_h"] == 5.0
    assert deep["capped_by"] == "capacity"


def test_cli_ozone_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
        "50000",
        "--salinity-class",
        "marine",
        "--temp-min-c",
        "23",
        "--temp-max-c",
        "27",
        "--bioload-capacity-kg",
        "100",
    )
    created = run(
        "ozone",
        "system-create",
        "OZ-1",
        "--tank",
        "REEF-1",
        "--capacity-g-h",
        "5",
        "--contactor-litres",
        "2000",
    )
    assert created["status"] == "standby"
    run("ozone", "status", "OZ-1", "running")
    reading = run(
        "ozone",
        "reading",
        "OZ-1",
        "--orp-mv",
        "350",
        "--residual-mg-l",
        "0.01",
        "--dose-g-h",
        "2",
    )
    assert reading["verdict"] == "in-band"
    report = run("ozone", "report")
    assert report["running"] == 1
