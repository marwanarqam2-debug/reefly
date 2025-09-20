"""UV dose control: physics, degradation, trips, lamp life."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, specimens, uv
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


def unit(store, **overrides):  # type: ignore[no-untyped-def]
    # 4 x 40 W: at 6,000 l/h, new and clean at 90% UVT, the dose is
    # 90 * 4 * (1000/6000) = 60 mJ/cm2, exactly the disinfection
    # target. Installed long ago so lamp-hour counters are plausible;
    # sleeve cleaned yesterday so fouling starts near 1.
    kwargs = {
        "code": "UV-1",
        "tank_code": "REEF-1",
        "lamp_count": 4,
        "lamp_watts_each": 40.0,
        "chamber_litres": 80.0,
        "min_flow_lph": 2000.0,
        "pre_filtration": True,
        "installed_on": day(-400),
        "lamp_installed_on": day(-400),
        "sleeve_cleaned_on": day(-1),
    }
    kwargs.update(overrides)
    return uv.create_unit(store, ACTOR, **kwargs)


def running(store, **overrides):  # type: ignore[no-untyped-def]
    unit(store, **overrides)
    return uv.set_status(store, ACTOR, "UV-1", status="running")


def test_migration_76_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 76
    for table in ("uv_units", "uv_readings", "uv_events", "uv_incidents"):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (75)")
    for version, sql in MIGRATIONS:
        if version <= 75:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 76
        assert upgraded.table_exists("uv_units")


def test_registration_gates() -> None:
    store = seeded()
    # 1 x 15 W at its 2,000 l/h minimum delivers at most
    # 90 * (15/40) * 0.5 = 16.9 mJ/cm2: under even clarifying.
    with pytest.raises(ValidationError) as exc:
        unit(
            store,
            lamp_count=1,
            lamp_watts_each=15.0,
            target_class="clarifying",
        )
    assert exc.value.code == "unit_undersized"
    with pytest.raises(ConflictError) as exc:
        unit(store, target_class="protozoa", pre_filtration=False)
    assert exc.value.code == "pre_filtration_required"
    # Rated 10,000 l/h would deliver 25.2 mJ/cm2 at end of lamp
    # life, nowhere near the 60 target.
    with pytest.raises(ValidationError) as exc:
        unit(store, rated_flow_lph=10_000.0)
    assert exc.value.code == "rated_flow_overstated"
    created = unit(store, rated_flow_lph=4000.0)
    assert created["status"] == "standby"
    assert created["target_dose_mj_cm2"] == 60.0
    # End-of-life rated flow: 90*4*1000*0.7/60 = 4,200 l/h.
    assert created["rated_flow_eol_lph"] == 4200.0
    with pytest.raises(ConflictError) as exc:
        unit(store)
    assert exc.value.code == "unit_exists"


def test_dose_physics_ageing_fouling_uvt() -> None:
    assert uv.lamp_age_factor(0, 9000) == 1.0
    assert uv.lamp_age_factor(4500, 9000) == 0.85
    assert uv.lamp_age_factor(9000, 9000) == 0.7
    assert uv.fouling_factor(10, "marine", True) == 0.9
    assert uv.fouling_factor(10, "marine", False) == 0.8
    assert uv.fouling_factor(10, "fresh", True) == 0.97
    assert uv.fouling_factor(500, "marine", True) == 0.5
    store = seeded()
    running(store)
    meets = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=90,
        lamp_hours=0,
        read_on=day(-1),
    )
    # Sleeve cleaned day(-1), read day(-1): fouling 1.0, dose 60.
    assert meets["delivered_dose_mj_cm2"] == 60.0
    assert meets["verdict"] == "meets"
    marginal = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=7000,
        uvt_percent=90,
        lamp_hours=24,
        read_on=day(0),
    )
    # 360000/7000 * 0.9992 age * 0.99 fouling = 50.9: marginal.
    assert marginal["verdict"] == "marginal"
    assert 48.0 <= marginal["delivered_dose_mj_cm2"] < 60.0
    assert uv.get_unit(store, "UV-1")["status"] == "running"


def test_under_dose_degrades_and_recovery_needs_corrective() -> None:
    store = seeded()
    running(store)
    # Murky water: UVT 70% cuts the 60 mJ/cm2 design dose to 46.7.
    under = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=70,
        lamp_hours=100,
        read_on=day(-2),
    )
    assert under["verdict"] == "under-dosed"
    assert under["unit_status"] == "degraded"
    assert under["incident_id"] is not None
    # Degraded cannot sneak back through a manual status move.
    with pytest.raises(ConflictError) as exc:
        uv.set_status(store, ACTOR, "UV-1", status="running")
    assert exc.value.code == "status_move_refused"
    # A meets reading at the same flow with no corrective action
    # (here: a clear-water day, UVT 95%) does not clear the
    # incident -- nothing was actually fixed.
    lucky = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=95,
        lamp_hours=124,
        read_on=day(-1),
    )
    assert lucky["verdict"] == "meets"
    assert lucky["recovered"] is False
    assert lucky["unit_status"] == "degraded"
    # Clean the sleeve in place (degraded units may be serviced),
    # then prove dose again.
    uv.clean_sleeve(store, ACTOR, "UV-1", cleaned_on=day(-1))
    proof = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=95,
        lamp_hours=148,
        read_on=day(0),
    )
    assert proof["verdict"] == "meets"
    assert proof["recovered"] is True
    assert proof["unit_status"] == "running"
    incidents = uv.list_incidents(store, status="closed")
    assert len(incidents) == 1
    assert incidents[0]["kind"] == "under-dose"
    assert ops.domain_violations(store) == []


def test_flow_cut_alone_recovers_degraded() -> None:
    store = seeded()
    running(store, sleeve_cleaned_on=day(-40))
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=90,
        lamp_hours=100,
        read_on=day(-2),
    )
    assert uv.get_unit(store, "UV-1")["status"] == "degraded"
    # Halving flow doubles dose: 60 * 2 * ~0.59 = ~70, meets, and
    # the flow reduction itself is the corrective action.
    proof = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=3000,
        uvt_percent=90,
        lamp_hours=124,
        read_on=day(-1),
    )
    assert proof["verdict"] == "meets"
    assert proof["recovered"] is True
    assert ops.domain_violations(store) == []


def test_counter_rules_and_lamp_replacement() -> None:
    store = seeded()
    running(store)
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=5000,
        uvt_percent=90,
        lamp_hours=8000,
        read_on=day(-2),
    )
    with pytest.raises(ConflictError) as exc:
        uv.record_reading(
            store,
            ACTOR,
            "UV-1",
            flow_lph=5000,
            uvt_percent=90,
            lamp_hours=7000,
            read_on=day(-1),
        )
    assert exc.value.code == "counter_backwards"
    # Lamps are never swapped on a running unit, and mercury lamps
    # never leave without a disposal reference.
    with pytest.raises(ConflictError) as exc:
        uv.replace_lamp(store, ACTOR, "UV-1", disposal_ref="HW-2026-118")
    assert exc.value.code == "service_while_running"
    uv.set_status(store, ACTOR, "UV-1", status="standby")
    with pytest.raises(ValidationError):
        uv.replace_lamp(store, ACTOR, "UV-1", disposal_ref="  ")
    event = uv.replace_lamp(
        store,
        ACTOR,
        "UV-1",
        disposal_ref="HW-2026-118",
        replaced_on=day(-1),
    )
    assert event["lamp_hours_before"] == 8000
    refreshed = uv.get_unit(store, "UV-1")
    assert refreshed["lamp_hours"] == 0
    assert refreshed["lamp_age_factor"] == 1.0
    # The counter may legitimately restart after replacement.
    uv.set_status(store, ACTOR, "UV-1", status="running")
    reading = uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=5000,
        uvt_percent=90,
        lamp_hours=10,
        read_on=day(0),
    )
    assert reading["verdict"] == "meets"
    assert ops.domain_violations(store) == []


def test_no_flow_trip_and_restart_gates() -> None:
    store = seeded()
    running(store)
    trip = uv.record_reading(
        store,
        "KEEPER-1",
        "UV-1",
        flow_lph=500,
        uvt_percent=90,
        lamp_hours=100,
        read_on=day(-5),
    )
    assert trip["verdict"] == "trip"
    assert trip["unit_status"] == "tripped"
    assert trip["incident_id"] is not None
    with pytest.raises(ConflictError) as exc:
        uv.record_reading(
            store,
            ACTOR,
            "UV-1",
            flow_lph=6000,
            uvt_percent=90,
            lamp_hours=124,
            read_on=day(-4),
        )
    assert exc.value.code == "unit_tripped"
    with pytest.raises(ConflictError) as exc:
        uv.restart_unit(store, ACTOR, "UV-1", cause="pump failed", approver="KEEPER-1")
    assert exc.value.code == "approver_role"
    with pytest.raises(ConflictError) as exc:
        uv.restart_unit(store, ACTOR, "UV-1", cause="pump failed", approver="SENIOR-1")
    assert exc.value.code == "safe_reading_required"
    # Prove flow restored with lamps still off.
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=90,
        lamp_hours=100,
        lamps_on=False,
        read_on=day(-4),
    )
    restarted = uv.restart_unit(
        store,
        ACTOR,
        "UV-1",
        cause="return pump replaced, flow proven",
        approver="SENIOR-1",
        restarted_on=day(-4),
    )
    assert restarted["status"] == "running"
    incidents = uv.list_incidents(store, status="closed")
    assert incidents[0]["approved_by"] == "SENIOR-1"
    assert ops.domain_violations(store) == []


def test_tripper_cannot_approve_restart() -> None:
    store = seeded()
    running(store)
    uv.record_reading(
        store,
        "SENIOR-1",
        "UV-1",
        flow_lph=0,
        uvt_percent=90,
        lamp_hours=100,
        read_on=day(-5),
    )
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=90,
        lamp_hours=100,
        lamps_on=False,
        read_on=day(-4),
    )
    with pytest.raises(ConflictError) as exc:
        uv.restart_unit(store, ACTOR, "UV-1", cause="valve closed", approver="SENIOR-1")
    assert exc.value.code == "approver_is_tripper"


def test_dose_plan_max_flow_and_projection() -> None:
    store = seeded()
    running(store)
    with pytest.raises(ConflictError) as exc:
        uv.dose_plan(store, "UV-1")
    assert exc.value.code == "reading_required"
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=5000,
        uvt_percent=90,
        lamp_hours=4500,
        read_on=day(-1),
    )
    plan = uv.dose_plan(store, "UV-1", as_of=day(-1))
    # Age factor 0.85, fouling 1.0 on the cleaning day: dose at
    # 5,000 l/h is 72 * 0.85 = 61.2, and max compliant flow is
    # 360000 * 0.85 / 60 = 5,100 l/h.
    assert plan["lamp_age_factor"] == 0.85
    assert plan["current_dose_mj_cm2"] == 61.2
    assert plan["max_flow_meeting_target_lph"] == 5100.0
    assert plan["verdict"] == "meets"
    # Fouling alone (1%/day marine) breaks target within days.
    assert plan["projected_under_target_on"] is not None
    assert plan["projected_under_target_on"] > day(-1)
    assert plan["already_under_target"] is False
    fast = uv.dose_plan(store, "UV-1", flow_lph=9000, as_of=day(-1))
    assert fast["verdict"] == "under-dosed"
    assert fast["already_under_target"] is True


def test_due_and_report() -> None:
    store = seeded()
    # Old lamps, sleeve 40 days uncleaned, never read: cleaning
    # overdue, lamps past life once projected, stale, and the
    # occupied tank has cover only while running.
    running(
        store,
        sleeve_cleaned_on=day(-40),
        initial_lamp_hours=8500,
    )
    due = uv.uv_due(store)
    assert len(due["overdue_sleeve_cleanings"]) == 1
    assert len(due["stale_readings"]) == 1
    assert len(due["lamps_near_rated_life"]) == 1
    assert due["occupied_tanks_without_uv_cover"] == []
    uv.set_status(store, ACTOR, "UV-1", status="standby")
    due = uv.uv_due(store)
    assert len(due["occupied_tanks_without_uv_cover"]) == 1
    report = uv.uv_report(store)
    assert report["units"] == 1
    assert report["overdue_sleeve_cleanings"] == 1


def test_projected_under_dose_in_due() -> None:
    store = seeded()
    running(store)
    uv.record_reading(
        store,
        ACTOR,
        "UV-1",
        flow_lph=6000,
        uvt_percent=90,
        lamp_hours=0,
        read_on=day(-20),
    )
    # Twenty marine days of fouling since: factor 0.80, projected
    # dose 48 -- drifted under target with no new reading, and the
    # reading itself is stale.
    due = uv.uv_due(store)
    assert len(due["projected_under_dose"]) == 1
    assert due["projected_under_dose"][0]["projected_dose_mj_cm2"] < 60.0
    assert len(due["stale_readings"]) == 1


def test_cli_uv_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
        "uv",
        "unit-create",
        "UV-1",
        "--tank",
        "REEF-1",
        "--lamp-count",
        "4",
        "--lamp-watts",
        "40",
        "--chamber-litres",
        "80",
        "--min-flow-lph",
        "2000",
        "--pre-filtration",
    )
    assert created["status"] == "standby"
    run("uv", "status", "UV-1", "running")
    reading = run(
        "uv",
        "reading",
        "UV-1",
        "--flow-lph",
        "5000",
        "--uvt-percent",
        "90",
        "--lamp-hours",
        "10",
    )
    assert reading["verdict"] == "meets"
    plan = run("uv", "flow-plan", "UV-1")
    assert plan["max_flow_meeting_target_lph"] > 5000
    report = run("uv", "report")
    assert report["running"] == 1
