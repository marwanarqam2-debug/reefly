"""Alkalinity dosing: reactor, kalkwasser and two-part arithmetic."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import alkalinity
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_reactor(store: Store, **overrides: object) -> dict:
    seed_tank(store)
    kwargs: dict = {
        "code": "CR-1",
        "tank_code": "REEF-1",
        "method": "calcium-reactor",
        "demand_dkh_day": 1.0,
        "consumable_capacity": 200,
        "chamber_volume_litres": 100,
        "co2_cylinder_kg": 30,
        "installed_on": "2026-01-01",
    }
    kwargs.update(overrides)
    return alkalinity.create_system(store, ACTOR, **kwargs)


def running_reactor(store: Store, **overrides: object) -> dict:
    make_reactor(store, **overrides)
    return alkalinity.set_status(store, ACTOR, "CR-1", status="running")


def fit_reading(store: Store, **overrides: object) -> dict:
    # Effluent 25 dKH at 294 l/h into 120,000 L at 8 dKH delivers
    # ~1.0 dKH/day, matching demand.
    kwargs: dict = {
        "alk_dkh": 8.0,
        "calcium_ppm": 420,
        "ph": 8.1,
        "effluent_alk_dkh": 25,
        "effluent_flow_lph": 294,
        "chamber_ph": 6.6,
        "period_days": 7,
        "read_on": "2026-01-08",
    }
    kwargs.update(overrides)
    return alkalinity.record_reading(store, ACTOR, "CR-1", **kwargs)


def test_physics_helpers() -> None:
    assert alkalinity.required_meq_day(1.0, 120_000) == pytest.approx(42_840)
    assert alkalinity.delivery_dkh_day(42_840, 120_000) == pytest.approx(1.0)
    # 1,500 L/day evaporation caps kalk at ~1.4 dKH/day here.
    assert alkalinity.kalk_max_delivery_dkh_day(1_500, 120_000) == (
        pytest.approx(1.4, abs=0.01)
    )


def test_create_reactor_and_decorate() -> None:
    store = make_store()
    system = make_reactor(store)
    assert system["status"] == "standby"
    assert system["consumable_kind"] == "media"
    assert system["consumable_percent"] == 100
    assert system["co2_remaining_kg"] == 30
    assert alkalinity.list_systems(store, tank_code="REEF-1")
    with pytest.raises(NotFoundError):
        alkalinity.get_system(store, "CR-404")


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"chamber_volume_litres": None}, "reactor_spec_incomplete"),
        ({"co2_cylinder_kg": None}, "reactor_spec_incomplete"),
        ({"consumable_level": 500}, "consumable_over_capacity"),
        ({"target_alk_dkh": 14}, "validation_error"),
        ({"demand_dkh_day": 9}, "validation_error"),
    ],
)
def test_create_gates(overrides: dict, code: str) -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        make_reactor(store, **overrides)
    assert exc.value.code == code


def test_kalk_cannot_meet_demand_refused() -> None:
    store = make_store()
    seed_tank(store)
    with pytest.raises(ValidationError) as exc:
        alkalinity.create_system(
            store,
            ACTOR,
            code="KW-1",
            tank_code="REEF-1",
            method="kalkwasser",
            demand_dkh_day=2.0,
            consumable_capacity=50,
            evaporation_litres_day=500,
        )
    assert exc.value.code == "kalk_cannot_meet_demand"


def test_freshwater_refused() -> None:
    store = make_store()
    seed_tank(store, code="FRESH-1", salinity_class="fresh")
    with pytest.raises(ValidationError) as exc:
        alkalinity.create_system(
            store,
            ACTOR,
            code="TP-1",
            tank_code="FRESH-1",
            method="two-part",
            demand_dkh_day=0.5,
            consumable_capacity=100,
            solution_meq_per_litre=1000,
        )
    assert exc.value.code == "alkalinity_freshwater"


def test_fit_reading_freezes_delivery_and_burns_media() -> None:
    store = make_store()
    running_reactor(store)
    reading = fit_reading(store)
    assert reading["verdict"] == "fit"
    assert reading["delivery_dkh_day"] == pytest.approx(1.0, abs=0.01)
    assert reading["balance_dkh_day"] == pytest.approx(0.0, abs=0.01)
    # 42,840 meq/day x 50 mg x 7 days = ~15 kg of media.
    assert reading["consumable_used"] == pytest.approx(15.0, abs=0.2)
    assert reading["co2_used_kg"] == pytest.approx(6.6, abs=0.2)
    system = alkalinity.get_system(store, "CR-1")
    assert system["consumable_level"] == pytest.approx(185.0, abs=0.2)
    assert system["last_verdict"] == "fit"


def test_under_delivery_degrades_and_adjustment_recovers() -> None:
    store = make_store()
    running_reactor(store)
    reading = fit_reading(store, effluent_flow_lph=100)
    assert reading["verdict"] == "under-delivery"
    assert reading["system_status"] == "degraded"
    # Fit reading alone does not clear it.
    reading = fit_reading(store, read_on="2026-01-09")
    assert reading["system_status"] == "degraded"
    alkalinity.adjust_demand(
        store, ACTOR, "CR-1", demand_dkh_day=1.0, adjusted_on="2026-01-10"
    )
    reading = fit_reading(store, read_on="2026-01-11")
    assert reading["system_status"] == "running"
    assert alkalinity.list_incidents(store, status="closed")


def test_over_delivery_and_ph_risk() -> None:
    store = make_store()
    running_reactor(store)
    reading = fit_reading(store, effluent_flow_lph=600)
    assert reading["verdict"] == "over-delivery"
    store2 = make_store()
    running_reactor(store2)
    reading = fit_reading(store2, chamber_ph=6.0)
    assert reading["verdict"] == "ph-risk"
    store3 = make_store()
    running_reactor(store3)
    reading = fit_reading(store3, ph=8.8)
    assert reading["verdict"] == "ph-risk"


def test_consumable_exhaustion_and_refill_recovery() -> None:
    store = make_store()
    running_reactor(store, consumable_level=5)
    reading = fit_reading(store)  # needs ~15 kg, holds 5
    assert reading["verdict"] == "consumable-exhausted"
    assert alkalinity.get_system(store, "CR-1")["consumable_level"] == 0
    with pytest.raises(ValidationError) as exc:
        alkalinity.refill(store, ACTOR, "CR-1", amount=500)
    assert exc.value.code == "refill_overfills"
    alkalinity.refill(store, ACTOR, "CR-1", amount=100, refilled_on="2026-01-09")
    reading = fit_reading(store, read_on="2026-01-10", period_days=1)
    assert reading["system_status"] == "running"


def test_kalkwasser_dose_over_evaporation_is_ph_risk() -> None:
    store = make_store()
    seed_tank(store)
    alkalinity.create_system(
        store,
        ACTOR,
        code="KW-1",
        tank_code="REEF-1",
        method="kalkwasser",
        demand_dkh_day=1.0,
        consumable_capacity=50,
        evaporation_litres_day=1_500,
        installed_on="2026-01-01",
    )
    alkalinity.set_status(store, ACTOR, "KW-1", status="running")
    # 1,071 L/day of saturated kalk meets 1.0 dKH/day.
    reading = alkalinity.record_reading(
        store,
        ACTOR,
        "KW-1",
        alk_dkh=8.0,
        calcium_ppm=420,
        ph=8.2,
        dose_litres_day=1_071,
        period_days=7,
        read_on="2026-01-08",
    )
    assert reading["verdict"] == "fit"
    assert reading["delivery_dkh_day"] == pytest.approx(1.0, abs=0.01)
    reading = alkalinity.record_reading(
        store,
        ACTOR,
        "KW-1",
        alk_dkh=8.4,
        calcium_ppm=440,
        ph=8.5,
        dose_litres_day=2_000,
        period_days=1,
        read_on="2026-01-09",
    )
    assert reading["verdict"] == "ph-risk"
    plan = alkalinity.alkalinity_plan(store, "KW-1", as_of="2026-01-09")
    assert plan["required_dose_litres_day"] == pytest.approx(1_071, abs=1)
    assert plan["max_delivery_dkh_day"] == pytest.approx(1.4, abs=0.01)


def test_two_part_plan_salt_creep() -> None:
    store = make_store()
    seed_tank(store)
    alkalinity.create_system(
        store,
        ACTOR,
        code="TP-1",
        tank_code="REEF-1",
        method="two-part",
        demand_dkh_day=1.0,
        consumable_capacity=500,
        solution_meq_per_litre=1_000,
        installed_on="2026-01-01",
    )
    alkalinity.set_status(store, ACTOR, "TP-1", status="running")
    reading = alkalinity.record_reading(
        store,
        ACTOR,
        "TP-1",
        alk_dkh=8.0,
        calcium_ppm=420,
        ph=8.1,
        dose_litres_day=42.84,
        period_days=7,
        read_on="2026-01-08",
    )
    assert reading["verdict"] == "fit"
    assert reading["consumable_used"] == pytest.approx(299.88, abs=0.1)
    plan = alkalinity.alkalinity_plan(store, "TP-1", as_of="2026-01-08")
    assert plan["required_dose_litres_day"] == pytest.approx(42.84, abs=0.1)
    assert plan["salt_creep_kg_per_month"] > 50


def test_reactor_plan_solves_effluent_flow() -> None:
    store = make_store()
    running_reactor(store)
    fit_reading(store)
    plan = alkalinity.alkalinity_plan(store, "CR-1", as_of="2026-01-08")
    assert plan["required_effluent_flow_lph"] == pytest.approx(294, abs=2)
    assert plan["media_burn_kg_day"] == pytest.approx(2.14, abs=0.05)
    assert plan["co2_days_left"] is not None
    assert plan["projected_alk_7d_dkh"] == pytest.approx(8.0, abs=0.1)


def test_co2_change_and_calibrations() -> None:
    store = make_store()
    running_reactor(store)
    fit_reading(store)
    assert alkalinity.get_system(store, "CR-1")["co2_remaining_kg"] < 30
    alkalinity.change_co2(store, ACTOR, "CR-1", changed_on="2026-01-09")
    assert alkalinity.get_system(store, "CR-1")["co2_remaining_kg"] == 30
    alkalinity.calibrate_probe(store, ACTOR, "CR-1", calibrated_on="2026-01-09")
    alkalinity.calibrate_pump(store, ACTOR, "CR-1", calibrated_on="2026-01-09")
    system = alkalinity.get_system(store, "CR-1")
    assert system["next_probe_cal_due_on"] == "2026-02-08"
    assert system["next_pump_cal_due_on"] == "2026-04-09"
    assert len(alkalinity.list_events(store, system_code="CR-1")) == 3


def test_due_and_report() -> None:
    store = make_store()
    running_reactor(store, consumable_level=20)
    fit_reading(store, effluent_flow_lph=100)
    due = alkalinity.alkalinity_due(store, as_of="2026-03-01")
    kinds = {item["kind"] for item in due["due"]}
    assert "degraded" in kinds
    assert "probe-calibration-overdue" in kinds
    assert "reading-stale" in kinds
    assert "balance-off" in kinds
    report = alkalinity.alkalinity_report(store, as_of="2026-01-08")
    assert report["systems"] == 1
    assert report["by_method"] == {"calcium-reactor": 1}
    assert report["verdicts_30d"] == {"under-delivery": 1}
    with pytest.raises(ConflictError):
        alkalinity.set_status(store, ACTOR, "CR-1", status="running")
