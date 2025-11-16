"""Backup power: loads, exercise tests, outages and autonomy."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import power
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_generator(store: Store, **overrides: object) -> dict:
    seed_tank(store)
    kwargs: dict = {
        "code": "GEN-1",
        "rated_kw": 200,
        "derating_percent": 10,
        "fuel_capacity_litres": 2_000,
        "fuel_level_litres": 1_600,
        "ups_kwh": 20,
        "installed_on": "2026-01-01",
    }
    kwargs.update(overrides)
    return power.create_generator(store, ACTOR, **kwargs)


def loaded_generator(store: Store, **overrides: object) -> dict:
    make_generator(store, **overrides)
    power.add_load(
        store,
        ACTOR,
        "GEN-1",
        code="PUMPS",
        name="Life-support pumps",
        kw=80,
        priority="critical",
        tank_code="REEF-1",
        on_ups=True,
    )
    power.add_load(
        store,
        ACTOR,
        "GEN-1",
        code="HVAC",
        name="Gallery HVAC",
        kw=40,
        priority="essential",
    )
    power.add_load(
        store,
        ACTOR,
        "GEN-1",
        code="CAFE",
        name="Cafe",
        kw=30,
        priority="deferrable",
    )
    return power.get_generator(store, "GEN-1")


def pass_test(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "duration_minutes": 60,
        "load_kw": 120,
        "start_seconds": 8,
        "voltage_v": 400,
        "frequency_hz": 50,
        "coolant_temp_c": 85,
        "oil_pressure_bar": 4,
        "tested_on": "2026-01-15",
    }
    kwargs.update(overrides)
    return power.record_test(store, ACTOR, "GEN-1", **kwargs)


def test_physics_helpers() -> None:
    assert power.derated_capacity_kw(200, 10) == pytest.approx(180)
    # 1,600 L at 120 kW x 0.27 L/kWh = ~49 hours.
    assert power.autonomy_hours(1_600, 120, 0.27) == pytest.approx(49.38, abs=0.01)
    assert power.autonomy_hours(0, 120, 0) is None
    # 20 kWh UPS at 80% usable carrying 80 kW bridges 12 minutes.
    assert power.ups_bridge_minutes(20, 80) == pytest.approx(12)


def test_create_and_loads() -> None:
    store = make_store()
    generator = loaded_generator(store)
    assert generator["derated_capacity_kw"] == pytest.approx(180)
    assert generator["critical_kw"] == 80
    assert generator["committed_kw"] == 120
    assert generator["headroom_kw"] == pytest.approx(60)
    assert generator["fuel_percent"] == pytest.approx(80)
    assert generator["autonomy_hours"] == pytest.approx(49.38, abs=0.1)
    assert generator["ups_bridge_minutes"] == pytest.approx(12)
    assert len(power.list_loads(store, generator_code="GEN-1")) == 3
    with pytest.raises(NotFoundError):
        power.get_generator(store, "GEN-404")


def test_overload_refused_but_deferrable_allowed() -> None:
    store = make_store()
    loaded_generator(store)
    with pytest.raises(ValidationError) as exc:
        power.add_load(
            store,
            ACTOR,
            "GEN-1",
            code="BIG",
            name="Chiller",
            kw=70,
            priority="essential",
        )
    assert exc.value.code == "generator_overloaded"
    load = power.add_load(
        store,
        ACTOR,
        "GEN-1",
        code="BIG",
        name="Chiller",
        kw=70,
        priority="deferrable",
    )
    assert load["priority"] == "deferrable"


def test_create_gates() -> None:
    store = make_store()
    seed_tank(store)
    with pytest.raises(ValidationError) as exc:
        power.create_generator(store, ACTOR, code="GEN-9", rated_kw=100)
    assert exc.value.code == "fuel_capacity_required"
    with pytest.raises(ValidationError) as exc:
        power.create_generator(
            store,
            ACTOR,
            code="GEN-8",
            rated_kw=200,
            fuel_capacity_litres=2_000,
            fuel_level_litres=5_000,
        )
    assert exc.value.code == "fuel_over_capacity"
    gas = power.create_generator(
        store,
        ACTOR,
        code="GEN-GAS",
        fuel_type="natural-gas",
        rated_kw=100,
        installed_on="2026-01-01",
    )
    assert gas["fuel_percent"] is None
    assert gas["autonomy_hours"] is None


def test_passing_test_burns_fuel_and_hours() -> None:
    store = make_store()
    loaded_generator(store)
    test = pass_test(store)
    assert test["verdict"] == "pass"
    assert test["load_percent"] == pytest.approx(66.67, abs=0.1)
    # 120 kW x 1 h x 0.27 = 32.4 L.
    assert test["fuel_used_litres"] == pytest.approx(32.4)
    generator = power.get_generator(store, "GEN-1")
    assert generator["fuel_level_litres"] == pytest.approx(1_567.6)
    assert generator["run_hours"] == pytest.approx(1)
    assert generator["last_test_verdict"] == "pass"


def test_underloaded_diesel_test_is_marginal() -> None:
    store = make_store()
    loaded_generator(store)
    test = pass_test(store, load_kw=30)  # 17% of derated: wet stacking
    assert test["verdict"] == "marginal"
    assert power.list_incidents(store) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_seconds": 45},
        {"voltage_v": 300},
        {"frequency_hz": 46},
        {"coolant_temp_c": 115},
        {"oil_pressure_bar": 0.8},
        {"load_kw": 250},
    ],
)
def test_failed_test_degrades(overrides: dict) -> None:
    store = make_store()
    loaded_generator(store)
    test = pass_test(store, **overrides)
    assert test["verdict"] == "fail"
    assert test["generator_status"] == "degraded"
    incidents = power.list_incidents(store, status="open")
    assert incidents[0]["kind"] == "test-failure"


def test_recovery_needs_service_and_pass() -> None:
    store = make_store()
    loaded_generator(store)
    pass_test(store, start_seconds=45)
    # Passing test alone does not clear it.
    test = pass_test(store, tested_on="2026-01-16")
    assert test["generator_status"] == "degraded"
    power.service(store, ACTOR, "GEN-1", serviced_on="2026-01-17")
    test = pass_test(store, tested_on="2026-01-18")
    assert test["generator_status"] == "standby"
    assert power.list_incidents(store, status="closed")


def test_outage_outcomes() -> None:
    store = make_store()
    loaded_generator(store)
    outage = power.record_outage(
        store,
        ACTOR,
        "GEN-1",
        started_on="2026-02-01",
        duration_minutes=180,
        load_served_kw=120,
    )
    assert outage["outcome"] == "served"
    assert outage["fuel_used_litres"] == pytest.approx(97.2)
    outage = power.record_outage(
        store,
        ACTOR,
        "GEN-1",
        started_on="2026-02-02",
        duration_minutes=60,
        load_served_kw=50,
    )
    assert outage["outcome"] == "partial"
    outage = power.record_outage(
        store,
        ACTOR,
        "GEN-1",
        started_on="2026-02-03",
        duration_minutes=45,
        generator_started=False,
        cause="storm",
    )
    assert outage["outcome"] == "failed"
    assert outage["generator_status"] == "degraded"
    with pytest.raises(ValidationError) as exc:
        power.record_outage(
            store,
            ACTOR,
            "GEN-1",
            started_on="2026-02-04",
            duration_minutes=10,
            load_served_kw=500,
        )
    assert exc.value.code == "served_over_capacity"


def test_fuel_delivery_and_events() -> None:
    store = make_store()
    loaded_generator(store)
    with pytest.raises(ValidationError) as exc:
        power.deliver_fuel(store, ACTOR, "GEN-1", amount_litres=1_000)
    assert exc.value.code == "delivery_overfills"
    power.deliver_fuel(
        store,
        ACTOR,
        "GEN-1",
        amount_litres=400,
        delivered_on="2026-02-01",
    )
    assert power.get_generator(store, "GEN-1")["fuel_level_litres"] == 2_000
    power.polish_fuel(store, ACTOR, "GEN-1", polished_on="2026-02-02")
    power.replace_battery(store, ACTOR, "GEN-1", replaced_on="2026-02-03")
    generator = power.get_generator(store, "GEN-1")
    assert generator["next_fuel_polish_due_on"] == "2027-02-02"
    assert generator["next_battery_due_on"] == "2029-02-02"
    assert len(power.list_events(store, generator_code="GEN-1")) == 3


def test_plan_due_report() -> None:
    store = make_store()
    loaded_generator(store, fuel_level_litres=300)
    pass_test(store)
    plan = power.power_plan(store, "GEN-1", as_of="2026-01-15")
    assert plan["committed_kw"] == 120
    assert plan["autonomy_hours_critical_only"] is not None
    assert plan["next_due"] == "exercise"
    due = power.power_due(store, as_of="2026-06-01")
    kinds = {item["kind"] for item in due["due"]}
    assert "exercise-overdue" in kinds
    assert "fuel-low" in kinds
    report = power.power_report(store, as_of="2026-01-15")
    assert report["generators"] == 1
    assert report["tests_90d"] == {"pass": 1}
    assert report["min_autonomy_hours"] is not None
    with pytest.raises(ConflictError):
        power.set_status(store, ACTOR, "GEN-1", status="standby")
