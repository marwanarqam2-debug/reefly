"""Protein skimmer physics, faults, recovery and planning."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import skimmer
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_unit(store: Store, **overrides: object) -> dict:
    seed_tank(store)
    kwargs: dict = {
        "code": "SK-1",
        "tank_code": "REEF-1",
        "rated_tank_volume_litres": 150_000,
        "neck_diameter_cm": 30,
        "body_diameter_cm": 60,
        "pump_flow_lph": 10_000,
        "rated_air_lph": 6_000,
        "cup_capacity_litres": 200,
        "installed_on": "2023-01-01",
    }
    kwargs.update(overrides)
    return skimmer.create_unit(store, ACTOR, **kwargs)


def running_unit(store: Store, **overrides: object) -> dict:
    make_unit(store, **overrides)
    return skimmer.set_status(store, ACTOR, "SK-1", status="running")


def fit_reading(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "air_lph": 5_700,
        "water_flow_lph": 10_000,
        "skimmate_litres": 14,
        "salinity_ppt": 35,
        "foam_height_cm": 10,
        "period_days": 7,
        "read_on": "2023-01-08",
    }
    kwargs.update(overrides)
    return skimmer.record_reading(store, ACTOR, "SK-1", **kwargs)


def test_physics_helpers() -> None:
    assert skimmer.neck_area_cm2(20) == pytest.approx(314.16, abs=0.01)
    assert skimmer.salt_loss_kg(14, 35) == pytest.approx(0.49)
    # 24 L/day of skimmate replaced by RO water on 120,000 L at
    # 35 ppt slides salinity 0.007 ppt a day.
    assert skimmer.salinity_drift_ppt_per_day(24, 120_000, 35) == (pytest.approx(0.007))


def test_create_and_decorate() -> None:
    store = make_store()
    unit = make_unit(store)
    assert unit["status"] == "standby"
    assert unit["rated_ratio"] == pytest.approx(1.25)
    assert unit["cup_percent"] == 0
    assert unit["next_neck_clean_due_on"] == "2023-01-08"
    assert skimmer.list_units(store, tank_code="REEF-1")[0]["code"] == "SK-1"
    with pytest.raises(ConflictError) as exc:
        skimmer.create_unit(
            store,
            ACTOR,
            code="SK-1",
            tank_code="REEF-1",
            rated_tank_volume_litres=150_000,
            neck_diameter_cm=30,
            body_diameter_cm=60,
            pump_flow_lph=10_000,
            rated_air_lph=6_000,
            cup_capacity_litres=200,
        )
    assert exc.value.code == "unit_exists"
    with pytest.raises(NotFoundError):
        skimmer.get_unit(store, "SK-404")


def test_create_refuses_freshwater_tank() -> None:
    store = make_store()
    seed_tank(store, code="FRESH-1", salinity_class="fresh")
    with pytest.raises(ValidationError) as exc:
        skimmer.create_unit(
            store,
            ACTOR,
            code="SK-9",
            tank_code="FRESH-1",
            rated_tank_volume_litres=150_000,
            neck_diameter_cm=30,
            body_diameter_cm=60,
            pump_flow_lph=10_000,
            rated_air_lph=6_000,
            cup_capacity_litres=200,
        )
    assert exc.value.code == "foam_fractionation_freshwater"


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"rated_tank_volume_litres": 10_000}, "rated_volume_mismatch"),
        ({"rated_tank_volume_litres": 900_000}, "rated_volume_mismatch"),
        ({"neck_diameter_cm": 60}, "neck_not_narrower_than_body"),
        ({"rated_air_lph": 100}, "neck_loading_out_of_band"),
        ({"pump_flow_lph": 100}, "turnover_out_of_band"),
        ({"cup_level_litres": 500}, "cup_over_capacity"),
        ({"installed_on": "2999-01-01"}, "date_in_future"),
    ],
)
def test_create_sizing_gates(overrides: dict, code: str) -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        make_unit(store, **overrides)
    assert exc.value.code == code


def test_status_moves() -> None:
    store = make_store()
    make_unit(store)
    with pytest.raises(ConflictError) as exc:
        skimmer.set_status(store, ACTOR, "SK-1", status="degraded")
    assert exc.value.code == "status_move_refused"
    skimmer.set_status(store, ACTOR, "SK-1", status="running")
    with pytest.raises(ConflictError) as exc:
        skimmer.set_status(store, ACTOR, "SK-1", status="running")
    assert exc.value.code == "status_unchanged"


def test_reading_requires_running() -> None:
    store = make_store()
    make_unit(store)
    with pytest.raises(ConflictError) as exc:
        fit_reading(store)
    assert exc.value.code == "unit_not_running"


def test_fit_reading_freezes_physics() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(store)
    assert reading["verdict"] == "fit"
    assert reading["air_health_percent"] == pytest.approx(95.0)
    assert reading["skimmate_rate_litres_day"] == pytest.approx(2.0)
    assert reading["salt_loss_kg"] == pytest.approx(0.49)
    assert reading["turnover_per_day"] == pytest.approx(2.0)
    assert reading["cup_level_after"] == pytest.approx(14)
    assert reading["unit_status"] == "running"
    unit = skimmer.get_unit(store, "SK-1")
    assert unit["cup_level_litres"] == pytest.approx(14)
    assert unit["last_verdict"] == "fit"


def test_air_loss_degrades_and_recovers_with_airline_clean() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(store, air_lph=2_000)
    assert reading["verdict"] == "air-loss"
    assert reading["unit_status"] == "degraded"
    incidents = skimmer.list_incidents(store, status="open")
    assert incidents[0]["kind"] == "air-loss"
    # A fit reading alone does not clear it.
    reading = fit_reading(store, read_on="2023-01-09")
    assert reading["verdict"] == "fit"
    assert reading["unit_status"] == "degraded"
    skimmer.clean_airline(store, ACTOR, "SK-1", cleaned_on="2023-01-10")
    reading = fit_reading(store, read_on="2023-01-11")
    assert reading["unit_status"] == "running"
    assert skimmer.list_incidents(store, status="closed")


def test_cup_overflow_measures_excess_and_recovers() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(
        store, skimmate_litres=250, period_days=30, read_on="2023-01-31"
    )
    assert reading["verdict"] == "cup-overflow"
    assert reading["overflow_litres"] == pytest.approx(50)
    assert reading["cup_level_after"] == pytest.approx(200)
    event = skimmer.empty_cup(store, ACTOR, "SK-1", emptied_on="2023-02-01")
    assert event["cup_level_before"] == pytest.approx(200)
    assert skimmer.get_unit(store, "SK-1")["cup_level_litres"] == 0
    reading = fit_reading(store, read_on="2023-02-02")
    assert reading["unit_status"] == "running"


def test_over_skimming_degrades_and_adjustment_recovers() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(store, skimmate_litres=70, period_days=2)
    assert reading["verdict"] == "over-skimming"
    assert reading["unit_status"] == "degraded"
    skimmer.adjust_foam(
        store, ACTOR, "SK-1", foam_height_cm=7, adjusted_on="2023-01-09"
    )
    reading = fit_reading(store, foam_height_cm=7, read_on="2023-01-10")
    assert reading["verdict"] == "fit"
    assert reading["unit_status"] == "running"


def test_under_skimming_degrades_and_neck_clean_recovers() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(store, skimmate_litres=0.1, foam_height_cm=3)
    assert reading["verdict"] == "under-skimming"
    skimmer.clean_neck(store, ACTOR, "SK-1", cleaned_on="2023-01-09")
    reading = fit_reading(store, read_on="2023-01-10")
    assert reading["unit_status"] == "running"


def test_marginal_reading_does_not_degrade() -> None:
    store = make_store()
    running_unit(store)
    reading = fit_reading(store, air_lph=4_000)  # 67% of rated
    assert reading["verdict"] == "marginal"
    assert reading["unit_status"] == "running"
    assert skimmer.list_incidents(store) == []


def test_plan_projects_cup_and_salt() -> None:
    store = make_store()
    running_unit(store)
    fit_reading(store)
    plan = skimmer.skimmer_plan(store, "SK-1", as_of="2023-01-08")
    assert plan["skimmate_rate_litres_day"] == pytest.approx(2.0)
    assert plan["cup_days_left"] == pytest.approx(93.0)
    assert plan["salt_loss_kg_per_week"] == pytest.approx(0.49)
    assert plan["air_health_percent"] == pytest.approx(95.0)
    assert plan["next_due"] == "neck-clean"


def test_due_and_report() -> None:
    store = make_store()
    running_unit(store, cup_level_litres=190)
    fit_reading(store, skimmate_litres=1, period_days=1)
    due = skimmer.skimmer_due(store, as_of="2023-03-01")
    kinds = {item["kind"] for item in due["due"]}
    assert "cup-nearly-full" in kinds
    assert "neck-clean-overdue" in kinds
    assert "reading-stale" in kinds
    report = skimmer.skimmer_report(store, as_of="2023-01-08")
    assert report["units"] == 1
    assert report["by_status"] == {"running": 1}
    assert report["readings_30d"] == 1
    assert report["verdicts_30d"] == {"marginal": 1}


def test_events_and_service_dates() -> None:
    store = make_store()
    running_unit(store)
    skimmer.service_pump(store, ACTOR, "SK-1", serviced_on="2023-02-01")
    unit = skimmer.get_unit(store, "SK-1")
    assert unit["last_pump_serviced_on"] == "2023-02-01"
    assert unit["next_pump_service_due_on"] == "2023-07-31"
    events = skimmer.list_events(store, unit_code="SK-1", kind="pump-service")
    assert len(events) == 1
    with pytest.raises(ValidationError):
        skimmer.adjust_foam(store, ACTOR, "SK-1", foam_height_cm=0)
