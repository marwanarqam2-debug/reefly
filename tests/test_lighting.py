"""Lighting: fixtures, schedules, PAR audit, lamp life."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import lighting, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def _fixture(store, code="LED-1", **overrides):
    if not store.one("SELECT code FROM tanks WHERE code = 'REEF-1'"):
        seed_tank(store)
    kwargs = {
        "code": code,
        "tank_code": "REEF-1",
        "name": "Reef LED bar",
        "kind": "led",
        "wattage": 200,
        "par_at_surface": 400,
    }
    kwargs.update(overrides)
    return lighting.create_fixture(store, ACTOR, **kwargs)


def _schedule(store, **overrides):
    kwargs = {
        "tank_code": "REEF-1",
        "name": "Reef day",
        "lights_on": "08:00",
        "lights_off": "20:00",
    }
    kwargs.update(overrides)
    return lighting.create_schedule(store, ACTOR, **kwargs)


# -- pure calculations -------------------------------------------------------


def test_photoperiod_wraps_midnight():
    assert lighting.photoperiod_hours(8 * 60, 20 * 60) == 12.0
    assert lighting.photoperiod_hours(20 * 60, 8 * 60) == 12.0
    assert lighting.photoperiod_hours(0, 90) == 1.5


def test_effective_peak_hours_trapezoid():
    # 12h photoperiod, 1h ramps, 80% peak -> (12-1)*0.8
    assert lighting.effective_peak_hours(12.0, 60, 80.0) == pytest.approx(8.8)
    assert lighting.effective_peak_hours(0.5, 60, 100.0) == 0.0


def test_daily_light_integral():
    # 200 PAR for 10 effective hours = 7.2 mol/m2/day
    assert lighting.daily_light_integral(200, 10) == pytest.approx(7.2)


def test_par_at_depth_attenuates():
    surface = lighting.par_at_depth(400, 0, "marine")
    deep = lighting.par_at_depth(400, 100, "marine")
    assert surface == 400
    assert 0 < deep < surface
    # Fresh water attenuates faster than clear marine water.
    assert lighting.par_at_depth(400, 100, "fresh") < deep


def test_depreciation_and_lamp_state():
    assert lighting.depreciation_factor(0, 1000) == 1.0
    assert lighting.depreciation_factor(1000, 1000) == pytest.approx(0.70)
    assert lighting.depreciation_factor(5000, 1000) == pytest.approx(0.55)
    assert lighting.lamp_state(100, 1000) == "ok"
    assert lighting.lamp_state(950, 1000) == "due-soon"
    assert lighting.lamp_state(1000, 1000) == "overdue"


def test_seasonal_photoperiod_swings():
    summer = lighting.seasonal_photoperiod(12.0, "2023-06-21")
    winter = lighting.seasonal_photoperiod(12.0, "2023-12-21")
    assert summer > 12.0 > winter


# -- fixtures ------------------------------------------------------------------


def test_create_fixture_defaults_lamp_life_by_kind():
    store = make_store()
    led = _fixture(store)
    assert led["lamp_life_hours"] == 50_000
    assert led["lamp_state"] == "ok"
    halide = _fixture(store, code="MH-1", kind="metal-halide")
    assert halide["lamp_life_hours"] == 6_000


def test_create_fixture_validation():
    store = make_store()
    seed_tank(store)
    with pytest.raises(NotFoundError):
        lighting.create_fixture(
            store,
            ACTOR,
            code="LED-9",
            tank_code="NOPE",
            name="x",
            kind="led",
            wattage=10,
            par_at_surface=10,
        )
    with pytest.raises(ValidationError):
        _fixture(store, kind="candle")
    with pytest.raises(ValidationError):
        _fixture(store, wattage=0)
    with pytest.raises(ValidationError):
        _fixture(store, installed_on="2999-01-01")
    _fixture(store)
    with pytest.raises(ConflictError):
        _fixture(store)


def test_fixture_status_transitions():
    store = make_store()
    _fixture(store)
    failed = lighting.set_fixture_status(store, ACTOR, "LED-1", status="failed")
    assert failed["status"] == "failed"
    with pytest.raises(ConflictError):
        lighting.set_fixture_status(store, ACTOR, "LED-1", status="active")
    lighting.set_fixture_status(store, ACTOR, "LED-1", status="maintenance")
    back = lighting.set_fixture_status(store, ACTOR, "LED-1", status="active")
    assert back["status"] == "active"
    with pytest.raises(ValidationError):
        lighting.set_fixture_status(store, ACTOR, "LED-1", status="retired")
    retired = lighting.set_fixture_status(
        store, ACTOR, "LED-1", status="retired", reason="replaced by LED-2"
    )
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        lighting.set_fixture_status(store, ACTOR, "LED-1", status="active", reason="x")
    with pytest.raises(NotFoundError):
        lighting.get_fixture(store, "NOPE-1")


def test_log_hours_and_replace_lamp():
    store = make_store()
    _fixture(store, kind="metal-halide", lamp_life_hours=100)
    lighting.log_fixture_hours(store, ACTOR, "LED-1", hours=95)
    due = lighting.list_fixtures(store, lamp_due=True)
    assert [f["code"] for f in due] == ["LED-1"]
    assert due[0]["lamp_state"] == "due-soon"
    with pytest.raises(ValidationError):
        lighting.log_fixture_hours(store, ACTOR, "LED-1", hours=0)
    replaced = lighting.replace_lamp(
        store, ACTOR, "LED-1", reason="scheduled", cost_cents="45.50"
    )
    assert replaced["hours_used"] == 0
    assert replaced["replaced_hours"] == 95
    assert replaced["replacement_cost_cents"] == 4550
    history = lighting.list_lamp_replacements(store, fixture_code="LED-1")
    assert len(history) == 1
    assert history[0]["cost_cents"] == 4550
    with pytest.raises(ValidationError):
        lighting.replace_lamp(store, ACTOR, "LED-1", cost_cents="-1.00")


# -- schedules -----------------------------------------------------------------


def test_schedule_creation_and_activation():
    store = make_store()
    seed_tank(store)
    first = _schedule(store)
    assert first["photoperiod_hours"] == 12.0
    assert first["active"] is True
    second = _schedule(store, name="Winter", lights_off="18:00")
    assert second["active"] is True
    assert lighting.get_schedule(store, first["id"])["active"] is False
    assert lighting.active_schedule(store, "REEF-1")["id"] == second["id"]
    lighting.set_schedule_active(store, ACTOR, first["id"], active=True)
    assert lighting.active_schedule(store, "REEF-1")["id"] == first["id"]
    with pytest.raises(ConflictError):
        lighting.set_schedule_active(store, ACTOR, first["id"], active=True)
    lighting.set_schedule_active(store, ACTOR, first["id"], active=False)
    assert lighting.active_schedule(store, "REEF-1") is None


def test_schedule_validation():
    store = make_store()
    seed_tank(store)
    with pytest.raises(ValidationError):
        _schedule(store, lights_on="08:00", lights_off="08:00")
    with pytest.raises(ValidationError):
        _schedule(store, lights_on="00:00", lights_off="23:00")
    with pytest.raises(ValidationError):
        _schedule(store, ramp_minutes=400)
    with pytest.raises(ValidationError):
        _schedule(store, peak_percent=0)
    with pytest.raises(ValidationError):
        _schedule(store, moonlight_percent=100)
    with pytest.raises(NotFoundError):
        lighting.get_schedule(store, 999)


# -- readings, needs, audit ------------------------------------------------------


def test_readings_and_species_needs():
    store = make_store()
    _fixture(store)
    seed_species(store)
    reading = lighting.record_reading(
        store,
        ACTOR,
        tank_code="REEF-1",
        par=180,
        fixture_code="LED-1",
        depth_cm=50,
        position="centre",
    )
    assert reading["par_at_surface_estimate"] > 180
    assert len(lighting.list_readings(store, tank_code="REEF-1")) == 1
    seed_tank(store, code="REEF-2")
    with pytest.raises(ConflictError):
        lighting.record_reading(
            store, ACTOR, tank_code="REEF-2", par=10, fixture_code="LED-1"
        )
    need = lighting.set_species_need(
        store,
        ACTOR,
        species_code="CLOWN",
        par_min=50,
        par_max=300,
        photoperiod_min_hours=10,
        photoperiod_max_hours=14,
    )
    assert need["par_min"] == 50
    updated = lighting.set_species_need(
        store,
        ACTOR,
        species_code="CLOWN",
        par_min=60,
        par_max=300,
        photoperiod_min_hours=10,
        photoperiod_max_hours=14,
    )
    assert updated["par_min"] == 60
    assert len(lighting.list_species_needs(store)) == 1
    with pytest.raises(ValidationError):
        lighting.set_species_need(
            store,
            ACTOR,
            species_code="CLOWN",
            par_min=400,
            par_max=300,
            photoperiod_min_hours=10,
            photoperiod_max_hours=14,
        )


def test_tank_light_audit_ok_and_warnings():
    store = make_store()
    _fixture(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    # No schedule yet -> warning, species unknown without a need.
    audit = lighting.tank_light_audit(store, "REEF-1")
    assert audit["status"] == "warning"
    assert audit["species_checks"][0]["status"] == "unknown"
    _schedule(store)
    lighting.set_species_need(
        store,
        ACTOR,
        species_code="CLOWN",
        par_min=50,
        par_max=500,
        photoperiod_min_hours=10,
        photoperiod_max_hours=14,
    )
    audit = lighting.tank_light_audit(store, "REEF-1", depth_cm=50)
    assert audit["status"] == "ok"
    assert audit["estimated_par_surface"] == 400
    assert audit["daily_light_integral"] > 0
    assert audit["species_checks"][0]["status"] == "ok"
    # A need the tank cannot meet surfaces as a problem.
    lighting.set_species_need(
        store,
        ACTOR,
        species_code="CLOWN",
        par_min=900,
        par_max=1200,
        photoperiod_min_hours=10,
        photoperiod_max_hours=14,
    )
    audit = lighting.tank_light_audit(store, "REEF-1")
    assert audit["species_checks"][0]["status"] == "problem"
    assert any("CLOWN" in w for w in audit["warnings"])


def test_lighting_report():
    store = make_store()
    _fixture(store)
    _fixture(store, code="MH-1", kind="metal-halide", lamp_life_hours=10)
    lighting.log_fixture_hours(store, ACTOR, "MH-1", hours=12)
    _schedule(store, moonlight_percent=2)
    seed_tank(store, code="REEF-2")
    report = lighting.lighting_report(store)
    assert report["fixtures"] == 2
    assert report["lamps_overdue"] == ["MH-1"]
    assert report["estimated_energy_kwh_per_day"] > 0
    assert report["tanks_without_fixtures"] == ["REEF-2"]
    assert report["tanks_without_schedule"] == ["REEF-2"]


def test_lighting_cli(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef",
                "--visitor-capacity",
                "10",
            ]
        )
        == 0
    )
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
                "1000",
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
                "lighting",
                "fixture-create",
                "LED-1",
                "--tank",
                "REEF-1",
                "--name",
                "Bar",
                "--wattage",
                "200",
                "--par",
                "400",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "lighting",
                "schedule-create",
                "--tank",
                "REEF-1",
                "--name",
                "Day",
                "--lights-on",
                "08:00",
                "--lights-off",
                "20:00",
            ]
        )
        == 0
    )
    assert main(base + ["lighting", "fixtures"]) == 0
    assert main(base + ["--json", "lighting", "audit", "REEF-1"]) == 0
    assert main(base + ["lighting", "report"]) == 0
    out = capsys.readouterr().out
    assert "LED-1" in out
    assert main(base + ["lighting", "fixture", "NOPE-1"]) == 1
