"""RO/DI production: rejection, resin life, quality gates, storage."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store

from reefly import ops, rodi
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def unit(store, **overrides):  # type: ignore[no-untyped-def]
    # 2 x 4-inch tap-water membranes rated 800 l/h at 50% recovery,
    # 20 L resin (16 eq), 10 L carbon (200 g chlorine capacity),
    # 5,000 L store. Installed long ago so volume caps are roomy;
    # consumables fresh yesterday unless a test ages them.
    kwargs = {
        "code": "RO-1",
        "membrane_count": 2,
        "membrane_size_inches": 4.0,
        "rated_flow_lph": 800.0,
        "rated_recovery_percent": 50.0,
        "carbon_volume_litres": 10.0,
        "resin_volume_litres": 20.0,
        "storage_capacity_litres": 5000.0,
        "installed_on": day(-400),
        "prefilter_installed_on": day(-1),
        "carbon_installed_on": day(-1),
        "resin_installed_on": day(-1),
        "sanitized_on": day(-1),
    }
    kwargs.update(overrides)
    return rodi.create_unit(store, ACTOR, **kwargs)


def running(store, **overrides):  # type: ignore[no-untyped-def]
    unit(store, **overrides)
    return rodi.set_status(store, ACTOR, "RO-1", status="running")


def reading(store, **overrides):  # type: ignore[no-untyped-def]
    # Feed 400 ppm, product 8 ppm: rejection 98%, over the 95%
    # tap-water floor. 1,000 L at 8 ppm spends 0.16 eq of resin
    # (1% of 16 eq); feed volume 2,000 L at 0.5 mg/L chlorine
    # spends 1 g of the carbon's 200 g.
    kwargs = {
        "feed_tds_ppm": 400.0,
        "product_tds_ppm": 8.0,
        "di_tds_ppm": 0.2,
        "feed_pressure_bar": 4.0,
        "temperature_c": 25.0,
        "product_flow_lph": 800.0,
        "feed_flow_lph": 1600.0,
        "product_volume_litres": 1000.0,
        "feed_chlorine_mg_l": 0.5,
    }
    kwargs.update(overrides)
    return rodi.record_reading(store, ACTOR, "RO-1", **kwargs)


def test_migration_77_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 77
    for table in (
        "rodi_units",
        "rodi_readings",
        "rodi_events",
        "rodi_incidents",
        "rodi_draws",
    ):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (76)")
    for version, sql in MIGRATIONS:
        if version <= 76:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 77
        assert upgraded.table_exists("rodi_units")


def test_registration_gates() -> None:
    store = make_store()
    # Seawater recovery of 70% is outside the 25-55% band.
    with pytest.raises(ValidationError) as exc:
        unit(store, membrane_class="seawater", rated_recovery_percent=70.0)
    assert exc.value.code == "recovery_out_of_band"
    # 2 x 2.5-inch membranes cannot make 800 l/h (40 l/h each max).
    with pytest.raises(ValidationError) as exc:
        unit(store, membrane_size_inches=2.5)
    assert exc.value.code == "rated_flow_mismatch"
    with pytest.raises(ValidationError) as exc:
        unit(store, sediment_micron=50.0)
    assert exc.value.code == "prefilter_too_coarse"
    with pytest.raises(ValidationError) as exc:
        unit(store, baseline_rejection_percent=90.0)
    assert exc.value.code == "baseline_below_floor"
    with pytest.raises(ValidationError) as exc:
        unit(store, storage_level_litres=6000.0)
    assert exc.value.code == "storage_over_capacity"
    created = unit(store)
    assert created["status"] == "standby"
    assert created["resin_capacity_eq"] == 16.0
    assert created["resin_remaining_percent"] == 100.0
    assert created["rejection_floor_percent"] == 95.0
    with pytest.raises(ConflictError) as exc:
        unit(store)
    assert exc.value.code == "unit_exists"


def test_reading_arithmetic_and_freezing() -> None:
    assert rodi.rejection_percent(400, 8) == 98.0
    assert rodi.rejection_percent(35000, 175) == 99.5
    # 800 l/h at 35 C normalizes to 800 / 1.03**10 = 595.28 l/h.
    assert rodi.normalized_flow_lph(800, 35) == pytest.approx(595.28, abs=0.01)
    assert rodi.normalized_flow_lph(800, 25) == 800.0
    assert rodi.normalized_flow_lph(800, 15) == pytest.approx(1075.13, abs=0.01)
    # 8 ppm x 1,000 L / 50,000 mg-per-eq = 0.16 eq.
    assert rodi.resin_consumed_eq(8, 1000) == 0.16
    store = make_store()
    running(store)
    result = reading(store, temperature_c=35.0)
    assert result["verdict"] == "fit"
    assert result["rejection_percent"] == 98.0
    assert result["recovery_percent"] == 50.0
    assert result["normalized_flow_lph"] == pytest.approx(595.28, abs=0.01)
    assert result["resin_consumed_eq"] == 0.16
    assert result["resin_remaining_percent"] == 99.0
    assert result["carbon_remaining_percent"] == 99.5
    assert result["storage_level_after_litres"] == 1000.0
    assert result["product_water_fit"] is True
    shown = rodi.get_unit(store, "RO-1")
    # First fit reading establishes the rejection baseline.
    assert shown["baseline_rejection_percent"] == 98.0
    assert shown["storage_level_litres"] == 1000.0
    assert shown["total_product_litres"] == 1000.0
    assert ops.domain_violations(store) == []


def test_reading_refusals() -> None:
    store = make_store()
    unit(store)
    with pytest.raises(ConflictError) as exc:
        reading(store)
    assert exc.value.code == "unit_not_running"
    rodi.set_status(store, ACTOR, "RO-1", status="running")
    # 35,000 ppm feed on a tap-water unit: wrong class or meter.
    with pytest.raises(ValidationError) as exc:
        reading(store, feed_tds_ppm=35000.0)
    assert exc.value.code == "feed_tds_implausible"
    with pytest.raises(ValidationError) as exc:
        reading(store, product_tds_ppm=500.0)
    assert exc.value.code == "product_tds_implausible"
    with pytest.raises(ValidationError) as exc:
        reading(store, di_tds_ppm=20.0)
    assert exc.value.code == "di_tds_implausible"
    with pytest.raises(ValidationError) as exc:
        reading(store, feed_flow_lph=700.0)
    assert exc.value.code == "recovery_implausible"
    # 1,000 L in 10 minutes is not an 800 l/h unit.
    with pytest.raises(ValidationError) as exc:
        reading(store, run_hours=1 / 6)
    assert exc.value.code == "volume_implausible"
    # Storage holds 5,000 L; 6,000 L of production overflows it.
    with pytest.raises(ConflictError) as exc:
        reading(store, product_volume_litres=6000.0)
    assert exc.value.code == "storage_overflow"
    reading(store)
    # A second 1,000 L the next day is fine; 100,000 L is not
    # something this unit made since yesterday.
    with pytest.raises(ValidationError) as exc:
        reading(store, product_volume_litres=100000.0, read_on=day(0))
    assert exc.value.code == "volume_implausible"


def test_resin_breakthrough_degrades_and_recovers() -> None:
    store = make_store()
    running(store)
    reading(store)
    bad = reading(store, di_tds_ppm=4.0, product_volume_litres=500.0)
    assert bad["verdict"] == "resin-breakthrough"
    assert bad["incident_id"] is not None
    assert bad["unit_status"] == "degraded"
    assert bad["product_water_fit"] is False
    # Stored water is unfit: draws refused while degraded.
    with pytest.raises(ConflictError) as exc:
        rodi.draw_water(store, ACTOR, "RO-1", purpose="top-off", volume_litres=100)
    assert exc.value.code == "product_unfit"
    # A fit reading alone does not clear it: no corrective event.
    lucky = reading(store, product_volume_litres=100.0)
    assert lucky["verdict"] == "fit"
    assert lucky["recovered"] is False
    assert lucky["unit_status"] == "degraded"
    # Manual status moves cannot shortcut recovery either.
    with pytest.raises(ConflictError) as exc:
        rodi.set_status(store, ACTOR, "RO-1", status="running")
    assert exc.value.code == "status_move_refused"
    # Resin change in place (degraded units may be serviced),
    # then a fit reading closes the incident.
    rodi.change_resin(store, ACTOR, "RO-1")
    assert rodi.get_unit(store, "RO-1")["resin_remaining_percent"] == 100.0
    proof = reading(store, product_volume_litres=100.0)
    assert proof["recovered"] is True
    assert proof["unit_status"] == "running"
    incidents = rodi.list_incidents(store, unit_code="RO-1")
    assert incidents[0]["status"] == "closed"
    assert "resin-change" in incidents[0]["resolution"]
    assert ops.domain_violations(store) == []


def test_membrane_failure_and_cip_recovery() -> None:
    store = make_store()
    running(store)
    reading(store)
    # Product 30 ppm on 400 feed: rejection 92.5%, under the floor.
    bad = reading(
        store, product_tds_ppm=30.0, di_tds_ppm=1.5, product_volume_litres=200.0
    )
    assert bad["verdict"] == "membrane-failure"
    assert bad["unit_status"] == "degraded"
    # A resin change is not the corrective action for membranes.
    rodi.change_resin(store, ACTOR, "RO-1")
    assert reading(store, product_volume_litres=50.0)["recovered"] is False
    cip = rodi.clean_membranes(
        store,
        ACTOR,
        "RO-1",
        normalized_flow_before_lph=520.0,
        normalized_flow_after_lph=780.0,
    )
    assert cip["flow_recovery_percent"] == 150.0
    proof = reading(store, product_volume_litres=50.0)
    assert proof["recovered"] is True
    assert ops.domain_violations(store) == []


def test_prefilter_clog_and_chlorine_breakthrough() -> None:
    store = make_store()
    running(store)
    clogged = reading(
        store, prefilter_pressure_drop_bar=1.2, product_volume_litres=100.0
    )
    assert clogged["verdict"] == "prefilter-clogged"
    rodi.change_prefilter(store, ACTOR, "RO-1")
    assert reading(store, product_volume_litres=50.0)["recovered"] is True
    assert ops.domain_violations(store) == []

    store = make_store()
    # 0.1 L of carbon holds 2 g of chlorine; 3,000 L of product
    # at 50% recovery is 6,000 L of feed carrying 3 g at 0.5 mg/L.
    running(store, carbon_volume_litres=0.1)
    bad = reading(store, product_volume_litres=3000.0)
    assert bad["verdict"] == "chlorine-breakthrough"
    assert bad["carbon_remaining_percent"] == 0.0
    assert bad["unit_status"] == "degraded"
    rodi.change_carbon(store, ACTOR, "RO-1")
    assert reading(store, product_volume_litres=50.0)["recovered"] is True
    assert ops.domain_violations(store) == []


def test_storage_draws() -> None:
    store = make_store()
    running(store)
    reading(store)  # 1,000 L into the store
    with pytest.raises(ConflictError) as exc:
        rodi.draw_water(store, ACTOR, "RO-1", purpose="salt-mixing", volume_litres=1500)
    assert exc.value.code == "storage_insufficient"
    draw = rodi.draw_water(
        store, ACTOR, "RO-1", purpose="salt-mixing", volume_litres=600
    )
    assert draw["level_after_litres"] == 400.0
    rodi.draw_water(store, ACTOR, "RO-1", purpose="top-off", volume_litres=400)
    assert rodi.get_unit(store, "RO-1")["storage_level_litres"] == 0.0
    report = rodi.rodi_report(store)
    assert report["draws_by_purpose_litres"] == {
        "salt-mixing": 600.0,
        "top-off": 400.0,
    }
    assert report["total_produced_litres"] == 1000.0
    assert ops.domain_violations(store) == []


def test_service_refused_while_running_and_membrane_rebaseline() -> None:
    store = make_store()
    running(store)
    reading(store)
    with pytest.raises(ConflictError) as exc:
        rodi.change_resin(store, ACTOR, "RO-1")
    assert exc.value.code == "service_while_running"
    rodi.set_status(store, ACTOR, "RO-1", status="maintenance")
    rodi.replace_membranes(store, ACTOR, "RO-1")
    shown = rodi.get_unit(store, "RO-1")
    assert shown["baseline_rejection_percent"] is None
    assert shown["membrane_installed_on"] == day(0)
    rodi.set_status(store, ACTOR, "RO-1", status="standby")
    rodi.set_status(store, ACTOR, "RO-1", status="running")
    # New membranes reject 98.5%: that becomes the new baseline.
    reading(store, product_tds_ppm=6.0, product_volume_litres=100.0)
    assert rodi.get_unit(store, "RO-1")["baseline_rejection_percent"] == 98.5


def test_plan_due_report() -> None:
    store = make_store()
    # Small resin (0.2 L = 0.16 eq): one standard reading spends
    # it all, so the verdict is marginal and resin is due.
    # Prefilter and sanitization aged past their intervals.
    running(
        store,
        resin_volume_litres=0.2,
        prefilter_installed_on=day(-120),
        sanitized_on=day(-200),
        baseline_rejection_percent=98.5,
    )
    result = reading(store, read_on=day(-10))
    assert result["verdict"] == "marginal"
    assert result["resin_remaining_percent"] == 0.0
    # Rejection drifting: 97.8% against a 98.5% baseline.
    reading(store, product_tds_ppm=8.8, product_volume_litres=100.0, read_on=day(-9))
    reading(store, product_tds_ppm=8.8, product_volume_litres=100.0, read_on=day(-8))
    due = rodi.rodi_due(store)
    assert len(due["resin_near_exhaustion"]) == 1
    assert len(due["overdue_prefilters"]) == 1
    assert due["overdue_prefilters"][0]["days_overdue"] == 30
    assert len(due["overdue_sanitizations"]) == 1
    assert len(due["rejection_trending_down"]) == 1
    assert len(due["stale_readings"]) == 1
    plan = rodi.production_plan(store, "RO-1")
    assert plan["resin_remaining_percent"] == 0.0
    assert plan["resin_days_left"] == 0
    assert plan["next_consumable_due"] == "prefilter-change"
    # Rejection health: (97.8 - 95) / (98.5 - 95) = 80%; flow
    # health 100% (800 normalized against 800 rated).
    assert plan["membrane_health_percent"] == pytest.approx(80.0, abs=0.1)
    report = rodi.rodi_report(store)
    assert report["units"] == 1
    assert report["resin_near_exhaustion"] == 1
    assert report["rejection_trending_down"] == 1
    assert ops.domain_violations(store) == []


def test_cli_rodi_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str):  # type: ignore[no-untyped-def]
        assert main([*base, *argv]) == 0
        return json.loads(capsys.readouterr().out)

    run("init")
    created = run(
        "rodi",
        "unit-create",
        "RO-1",
        "--membrane-count",
        "2",
        "--membrane-size-inches",
        "4",
        "--rated-flow-lph",
        "800",
        "--rated-recovery-percent",
        "50",
        "--carbon-volume-litres",
        "10",
        "--resin-volume-litres",
        "20",
        "--storage-capacity-litres",
        "5000",
    )
    assert created["status"] == "standby"
    run("rodi", "status", "RO-1", "running")
    result = run(
        "rodi",
        "reading",
        "RO-1",
        "--feed-tds-ppm",
        "400",
        "--product-tds-ppm",
        "8",
        "--di-tds-ppm",
        "0.2",
        "--feed-pressure-bar",
        "4",
        "--temperature-c",
        "25",
        "--product-flow-lph",
        "800",
        "--product-volume-litres",
        "1000",
    )
    assert result["verdict"] == "fit"
    assert result["rejection_percent"] == 98.0
    draw = run(
        "rodi",
        "draw",
        "RO-1",
        "--purpose",
        "salt-mixing",
        "--volume-litres",
        "250",
    )
    assert draw["level_after_litres"] == 750.0
    plan = run("rodi", "plan", "RO-1")
    assert plan["resin_remaining_percent"] == 99.0
    units = run("rodi", "units")
    assert units[0]["code"] == "RO-1"
    report = run("rodi", "report")
    assert report["running"] == 1
