"""Utilities: meters, readings, rollover, budgets, anomaly detection."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import utilities
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def _meter(store, code="ELEC-1", **overrides):
    kwargs = {
        "code": code,
        "name": "Main electricity",
        "kind": "electricity",
        "tariff_cents_per_unit": 15.0,
        "installed_on": "2026-01-01",
        "initial_reading": 1000.0,
    }
    kwargs.update(overrides)
    return utilities.create_meter(store, ACTOR, **kwargs)


def test_consumption_between_rollover():
    assert utilities.consumption_between(100, 250) == 150
    assert utilities.consumption_between(250, 100) is None
    # 4-digit dial wraps at 10000: 9900 -> 150 is 250 units.
    assert utilities.consumption_between(9900, 150, dial_digits=4) == 250
    assert utilities.consumption_between(150, 150) == 0


def test_month_bounds():
    assert utilities.month_bounds("2026-02") == ("2026-02-01", "2026-02-28")
    assert utilities.month_bounds("2024-02") == ("2024-02-01", "2024-02-29")
    assert utilities.month_bounds("2026-12") == ("2026-12-01", "2026-12-31")
    with pytest.raises(ValidationError):
        utilities.month_bounds("2026-13")


def test_create_meter_defaults():
    store = make_store()
    meter = _meter(store)
    assert meter["unit"] == "kWh"
    assert meter["emission_kg_per_unit"] == 0.42
    assert meter["last_reading_value"] == 1000.0
    water = _meter(store, code="WATER-1", kind="water")
    assert water["unit"] == "m3"
    with pytest.raises(ConflictError):
        _meter(store)
    with pytest.raises(NotFoundError):
        utilities.get_meter(store, "NOPE-1")


def test_reading_computes_consumption_cost_co2():
    store = make_store()
    _meter(store)
    reading = utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=1600, on="2026-01-31"
    )
    assert reading["consumption"] == 600
    assert reading["days"] == 30
    assert reading["cost_cents"] == 9000  # 600 kWh x 15c
    assert reading["co2_kg"] == pytest.approx(252.0)
    assert reading["daily_rate"] == 20.0
    with pytest.raises(ConflictError):
        utilities.record_reading(
            store, ACTOR, meter_code="ELEC-1", value=1700, on="2026-01-31"
        )


def test_dial_backwards_rejected_unless_baseline():
    store = make_store()
    _meter(store)
    with pytest.raises(ConflictError):
        utilities.record_reading(
            store, ACTOR, meter_code="ELEC-1", value=10, on="2026-02-01"
        )
    baseline = utilities.record_reading(
        store,
        ACTOR,
        meter_code="ELEC-1",
        value=10,
        on="2026-02-01",
        baseline=True,
        notes="meter replaced",
    )
    assert baseline["consumption"] is None
    nxt = utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=110, on="2026-03-01"
    )
    assert nxt["consumption"] == 100


def test_rollover_reading():
    store = make_store()
    _meter(
        store,
        code="WATER-1",
        kind="water",
        dial_digits=4,
        initial_reading=9900.0,
        tariff_cents_per_unit=200.0,
    )
    reading = utilities.record_reading(
        store, ACTOR, meter_code="WATER-1", value=150, on="2026-02-01"
    )
    assert reading["consumption"] == 250
    with pytest.raises(ValidationError):
        utilities.record_reading(
            store, ACTOR, meter_code="WATER-1", value=10000, on="2026-03-01"
        )


def test_tariff_change_does_not_rewrite_history():
    store = make_store()
    _meter(store)
    first = utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=1100, on="2026-01-15"
    )
    assert first["cost_cents"] == 1500
    utilities.set_tariff(
        store, ACTOR, "ELEC-1", tariff_cents_per_unit=20.0, on="2026-01-16"
    )
    second = utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=1200, on="2026-01-31"
    )
    assert second["cost_cents"] == 2000
    readings = utilities.list_readings(store, meter_code="ELEC-1")
    costs = {r["read_on"]: r["cost_cents"] for r in readings}
    assert costs["2026-01-15"] == 1500


def test_anomaly_detection():
    store = make_store()
    _meter(store, initial_reading=0.0)
    value = 0.0
    for month in range(1, 6):
        value += 300  # steady 10/day
        utilities.record_reading(
            store,
            ACTOR,
            meter_code="ELEC-1",
            value=value,
            on=f"2026-0{month + 1}-01",
        )
    check = utilities.anomaly_check(store, "ELEC-1")
    assert check["status"] == "ok"
    utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=value + 1500, on="2026-07-01"
    )
    check = utilities.anomaly_check(store, "ELEC-1")
    assert check["status"] == "anomaly"
    assert check["ratio"] > 1.5


def test_anomaly_insufficient_data():
    store = make_store()
    _meter(store)
    check = utilities.anomaly_check(store, "ELEC-1")
    assert check["status"] == "insufficient-data"


def test_budget_status():
    store = make_store()
    _meter(store)
    utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=1600, on="2026-01-31"
    )
    utilities.set_budget(
        store,
        ACTOR,
        kind="electricity",
        year_month="2026-01",
        budget_cents="100.00",
        budget_units=500,
    )
    status = utilities.budget_status(store, "2026-01")
    line = status["budgets"][0]
    assert line["actual_cost_cents"] == 9000
    assert line["cost_percent_of_budget"] == 90.0
    assert line["actual_units"] == 600
    assert line["over_budget"] is False
    utilities.set_budget(
        store,
        ACTOR,
        kind="electricity",
        year_month="2026-01",
        budget_cents="50.00",
    )
    assert utilities.budget_status(store, "2026-01")["budgets"][0]["over_budget"]
    with pytest.raises(ValidationError):
        utilities.set_budget(
            store,
            ACTOR,
            kind="electricity",
            year_month="2026-13",
            budget_cents=100,
        )


def test_consumption_and_utilities_report():
    store = make_store()
    seed_exhibit(store)
    _meter(store, exhibit_code="REEF")
    _meter(store, code="WATER-1", kind="water", tariff_cents_per_unit=200.0)
    utilities.record_reading(
        store, ACTOR, meter_code="ELEC-1", value=1600, on="2026-01-31"
    )
    utilities.record_reading(
        store, ACTOR, meter_code="WATER-1", value=1050, on="2026-01-31"
    )
    report = utilities.consumption_report(
        store, date_from="2026-01-01", date_to="2026-01-31"
    )
    assert report["total_cost_cents"] == 9000 + 10000
    assert {r["kind"] for r in report["by_kind"]} == {"electricity", "water"}
    assert report["by_exhibit"][0]["exhibit_code"] in ("REEF", "(site)")
    monthly = utilities.utilities_report(store, year_month="2026-01")
    assert monthly["active_meters"] == 2
    assert monthly["meters_without_reading_this_month"] == []
    february = utilities.utilities_report(store, year_month="2026-02")
    assert set(february["meters_without_reading_this_month"]) == {
        "ELEC-1",
        "WATER-1",
    }


def test_meter_status_transitions():
    store = make_store()
    _meter(store)
    utilities.set_meter_status(store, ACTOR, "ELEC-1", status="faulty")
    utilities.set_meter_status(store, ACTOR, "ELEC-1", status="active")
    with pytest.raises(ValidationError):
        utilities.set_meter_status(store, ACTOR, "ELEC-1", status="retired")
    utilities.set_meter_status(
        store, ACTOR, "ELEC-1", status="retired", reason="replaced"
    )
    with pytest.raises(ConflictError):
        utilities.record_reading(
            store, ACTOR, meter_code="ELEC-1", value=2000, on="2026-02-01"
        )
    with pytest.raises(ConflictError):
        utilities.set_meter_status(store, ACTOR, "ELEC-1", status="active")


def test_utilities_cli(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "utility",
                "meter-create",
                "ELEC-1",
                "--name",
                "Main",
                "--kind",
                "electricity",
                "--tariff-cents",
                "15",
                "--installed-on",
                "2026-01-01",
                "--initial-reading",
                "1000",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "utility",
                "reading",
                "ELEC-1",
                "--value",
                "1600",
                "--on",
                "2026-01-31",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "utility",
                "budget-set",
                "--kind",
                "electricity",
                "--month",
                "2026-01",
                "--budget",
                "100.00",
            ]
        )
        == 0
    )
    assert main(base + ["--json", "utility", "report", "--month", "2026-01"]) == 0
    out = capsys.readouterr().out
    assert "9000" in out
    assert main(base + ["utility", "meter", "NOPE-1"]) == 1
