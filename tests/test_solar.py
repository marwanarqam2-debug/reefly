"""Solar: expectation, verdicts, savings, faults, payback."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import solar, utilities
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_array(store: Store, **overrides: object) -> dict:
    utilities.create_meter(
        store,
        ACTOR,
        code="GRID",
        name="Grid import",
        kind="electricity",
        tariff_cents_per_unit=30.0,
        emission_kg_per_unit=0.42,
        installed_on="2025-01-01",
    )
    kwargs: dict = {
        "code": "ROOF",
        "name": "Main roof array",
        "panel_count": 250,
        "panel_watt_peak": 400.0,
        "inverter_kw": 90.0,
        "installed_on": "2026-01-01",
        "install_cost": "120000.00",
        "export_tariff_cents_per_kwh": 8.0,
        "meter_code": "GRID",
    }
    kwargs.update(overrides)
    return solar.create_array(store, ACTOR, **kwargs)


def test_array_registration_and_inverter_sizing() -> None:
    store = make_store()
    array = seed_array(store)
    assert array["capacity_kwp"] == 100.0
    assert array["dc_ac_ratio"] == 1.111
    with pytest.raises(ValidationError) as exc:
        solar.create_array(
            store,
            ACTOR,
            code="SMALL-INV",
            name="Clipped",
            panel_count=250,
            inverter_kw=50.0,
            installed_on="2026-01-01",
        )
    assert exc.value.code == "inverter_undersized"
    with pytest.raises(ValidationError) as exc:
        utilities.create_meter(
            store,
            ACTOR,
            code="WATER",
            name="Water",
            kind="water",
            installed_on="2025-01-01",
        )
        solar.create_array(
            store,
            ACTOR,
            code="WET",
            name="Wet",
            panel_count=10,
            inverter_kw=5.0,
            meter_code="WATER",
            installed_on="2026-01-01",
        )
    assert exc.value.code == "meter_kind"


def test_orientation_and_expectation() -> None:
    assert solar.orientation_factor(35.0, 180.0) == 1.0
    assert solar.orientation_factor(0.0, 180.0) == pytest.approx(0.86)
    assert solar.orientation_factor(35.0, 90.0) == pytest.approx(0.82)
    store = make_store()
    seed_array(store)
    array = solar.get_array(store, "ROOF")
    june = solar.expected_kwh(array, "2026-06-01", "2026-07-01")
    december = solar.expected_kwh(array, "2026-12-01", "2027-01-01")
    # 100 kWp at optimal orientation: June 134 kWh/kWp, Dec 36.
    assert june == pytest.approx(13400.0, rel=0.01)
    assert december == pytest.approx(3600.0, rel=0.01)
    assert solar.verdict_for_ratio(0.49) == "fault-suspect"
    assert solar.verdict_for_ratio(0.79) == "underperforming"
    assert solar.verdict_for_ratio(1.0) == "ok"
    assert solar.verdict_for_ratio(1.2) == "overperforming"


def test_readings_judged_and_savings_frozen() -> None:
    store = make_store()
    seed_array(store)
    baseline = solar.record_reading(
        store,
        ACTOR,
        "ROOF",
        read_on="2026-06-01",
        cumulative_kwh=20000.0,
        cumulative_exported_kwh=4000.0,
    )
    assert baseline["verdict"] == "baseline"
    june = solar.record_reading(
        store,
        ACTOR,
        "ROOF",
        read_on="2026-07-01",
        cumulative_kwh=20000.0 + 13400.0,
        cumulative_exported_kwh=4000.0 + 3400.0,
    )
    assert june["generation_kwh"] == 13400.0
    assert june["verdict"] == "ok"
    # 10,000 self-consumed at 30c + 3,400 exported at 8c.
    assert june["savings_cents"] == 300000 + 27200
    assert june["carbon_avoided_kg"] == pytest.approx(13400 * 0.42)
    weak = solar.record_reading(
        store,
        ACTOR,
        "ROOF",
        read_on="2026-08-01",
        cumulative_kwh=33400.0 + 4000.0,
        cumulative_exported_kwh=7400.0,
    )
    # July expectation is 13,000 kWh; 4,000 is fault territory.
    assert weak["verdict"] == "fault-suspect"
    with pytest.raises(ValidationError) as exc:
        solar.record_reading(
            store,
            ACTOR,
            "ROOF",
            read_on="2026-09-01",
            cumulative_kwh=37000.0,
        )
    assert exc.value.code == "dial_fell"
    with pytest.raises(ValidationError) as exc:
        solar.record_reading(
            store,
            ACTOR,
            "ROOF",
            read_on="2026-09-01",
            cumulative_kwh=38000.0,
            cumulative_exported_kwh=9000.0,
        )
    assert exc.value.code == "export_exceeds_generation"
    assert domain_violations(store) == []


def test_faults_drive_status_and_close_with_evidence() -> None:
    store = make_store()
    seed_array(store)
    fault = solar.open_fault(
        store, ACTOR, "ROOF", kind="inverter-trip", opened_on="2026-07-15"
    )
    assert solar.get_array(store, "ROOF")["status"] == "faulty"
    with pytest.raises(ConflictError) as exc:
        solar.open_fault(
            store, ACTOR, "ROOF", kind="inverter-trip", opened_on="2026-07-16"
        )
    assert exc.value.code == "fault_already_open"
    resolved = solar.resolve_fault(
        store,
        ACTOR,
        int(fault["id"]),
        resolution="replaced DC isolator",
        resolved_on="2026-07-20",
        cost="450.00",
    )
    assert resolved["downtime_days"] == 5
    assert solar.get_array(store, "ROOF")["status"] == "active"
    assert domain_violations(store) == []


def test_due_and_report() -> None:
    store = make_store()
    seed_array(store)
    solar.record_reading(
        store,
        ACTOR,
        "ROOF",
        read_on="2026-06-01",
        cumulative_kwh=20000.0,
        cumulative_exported_kwh=4000.0,
    )
    solar.record_reading(
        store,
        ACTOR,
        "ROOF",
        read_on="2026-07-01",
        cumulative_kwh=33400.0,
        cumulative_exported_kwh=7400.0,
    )
    due = solar.solar_due(store, as_of="2026-09-01")
    assert [a["code"] for a in due["readings_overdue"]] == ["ROOF"]
    assert [a["code"] for a in due["cleaning_overdue"]] == ["ROOF"]
    solar.record_cleaning(store, ACTOR, "ROOF", cleaned_on="2026-09-02", cost="600.00")
    due = solar.solar_due(store, as_of="2026-09-03")
    assert due["cleaning_overdue"] == []
    report = solar.solar_report(store, as_of="2026-09-03")
    assert report["total_capacity_kwp"] == 100.0
    assert report["generation_kwh"] == 33400.0
    assert report["self_consumption_percent"] == pytest.approx(77.8, abs=0.1)
    assert report["maintenance_cost_cents"] == 60000
    assert report["payback_percent"] > 0
