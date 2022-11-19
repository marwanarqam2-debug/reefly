"""Cultures: vessels, batch growth, crash detection and harvests."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import cultures, feeding
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    cultures.create_vessel(
        store,
        ACTOR,
        code="CONE-1",
        name="Rotifer cone 1",
        kind="cone",
        volume_litres=100,
        location="culture room",
    )
    cultures.create_vessel(
        store,
        ACTOR,
        code="CARBOY-1",
        name="Phyto carboy",
        kind="carboy",
        volume_litres=20,
    )
    return store


def rotifers(store, **kwargs):
    return cultures.start_batch(
        store,
        ACTOR,
        code="ROT-1",
        vessel_code="CONE-1",
        organism="rotifer",
        strain="Brachionus plicatilis",
        started_on="2026-07-01",
        inoculum_density=10,
        target_density=200,
        **kwargs,
    )


def test_vessel_and_batch_guards():
    store = seeded()
    with pytest.raises(ConflictError, match="already exists"):
        cultures.create_vessel(
            store, ACTOR, code="CONE-1", name="dup", volume_litres=10
        )
    batch = rotifers(store)
    assert batch["status"] == "growing"
    assert batch["latest_density"] == 10
    assert batch["volume_litres"] == 100
    with pytest.raises(ConflictError, match="already holds"):
        cultures.start_batch(
            store,
            ACTOR,
            code="ROT-2",
            vessel_code="CONE-1",
            organism="rotifer",
            target_density=100,
        )
    with pytest.raises(ConflictError, match="live batch"):
        cultures.set_vessel_status(store, ACTOR, "CONE-1", "maintenance")
    with pytest.raises(ValidationError, match="above the harvest target"):
        cultures.start_batch(
            store,
            ACTOR,
            code="PHY-1",
            vessel_code="CARBOY-1",
            organism="phytoplankton",
            inoculum_density=500,
            target_density=100,
        )
    with pytest.raises(ConflictError, match="capacity"):
        cultures.start_batch(
            store,
            ACTOR,
            code="PHY-1",
            vessel_code="CARBOY-1",
            organism="phytoplankton",
            target_density=100,
            volume_litres=30,
        )
    with pytest.raises(NotFoundError):
        cultures.get_batch(store, "NOPE-1")
    vessel = cultures.get_vessel(store, "CONE-1")
    assert vessel["live_batch"] == "ROT-1"


def test_growth_forecast_and_readiness():
    store = seeded()
    rotifers(store)
    count = cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=40, counted_on="2026-07-03"
    )
    assert count["growth_rate_per_day"] == pytest.approx(0.6931, abs=0.001)
    stats = cultures.growth_stats(store, "ROT-1")
    assert stats["doubling_time_days"] == pytest.approx(1.0, abs=0.05)
    assert stats["days_to_target"] == pytest.approx(2.3, abs=0.1)
    assert stats["forecast_ready_on"] == "2026-07-06"
    ready = cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=220, counted_on="2026-07-05"
    )
    assert ready["batch_status"] == "ready"
    # A dip below target (but not a crash) returns it to growing.
    dip = cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=150, counted_on="2026-07-06"
    )
    assert dip["batch_status"] == "growing"
    assert dip["crashed"] is False


def test_crash_detection_blocks_harvest():
    store = seeded()
    rotifers(store)
    cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=250, counted_on="2026-07-04"
    )
    crash = cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=60, counted_on="2026-07-05"
    )
    assert crash["crashed"] is True
    assert crash["batch_status"] == "crashed"
    with pytest.raises(ConflictError, match="crashed"):
        cultures.record_harvest(store, ACTOR, "ROT-1", volume_litres=10)
    with pytest.raises(ConflictError, match="counts are closed"):
        cultures.record_count(store, ACTOR, "ROT-1", density_per_ml=70)
    ended = cultures.end_batch(
        store, ACTOR, "ROT-1", reason="crashed, sterilised", on="2026-07-06"
    )
    assert ended["status"] == "ended"
    # Vessel is free again.
    assert cultures.get_vessel(store, "CONE-1")["live_batch"] is None
    cultures.set_vessel_status(store, ACTOR, "CONE-1", "maintenance")
    with pytest.raises(ConflictError, match="only in active vessels"):
        cultures.start_batch(
            store,
            ACTOR,
            code="ROT-9",
            vessel_code="CONE-1",
            organism="rotifer",
            target_density=100,
        )


def test_harvest_reserve_topup_and_feed_credit():
    store = seeded()
    feeding.create_feed(
        store,
        ACTOR,
        code="ROTIFER-LIVE",
        name="Live rotifers",
        kind="live",
        stock_grams=100,
    )
    rotifers(store, feed_code="ROTIFER-LIVE")
    with pytest.raises(ConflictError, match="harvest waits"):
        cultures.record_harvest(store, ACTOR, "ROT-1", volume_litres=10)
    cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=200, counted_on="2026-07-04"
    )
    with pytest.raises(ConflictError, match="reserve"):
        cultures.record_harvest(store, ACTOR, "ROT-1", volume_litres=85)
    harvest = cultures.record_harvest(
        store,
        ACTOR,
        "ROT-1",
        volume_litres=50,
        harvested_on="2026-07-04",
        tank_code="REEF-1",
        credit_grams=400,
    )
    assert harvest["estimated_count"] == 50 * 1000 * 200
    assert harvest["batch_volume_litres"] == 50
    assert feeding.get_feed(store, "ROTIFER-LIVE")["stock_grams"] == 500
    batch = cultures.get_batch(store, "ROT-1")
    assert batch["status"] == "harvesting"
    assert batch["harvested_litres"] == 50
    # Top-up restores volume, capped at vessel capacity.
    cultures.record_input(
        store,
        ACTOR,
        "ROT-1",
        kind="fertiliser",
        amount=25,
        unit="ml",
        on="2026-07-04",
    )
    topup = cultures.record_input(
        store,
        ACTOR,
        "ROT-1",
        kind="top-up",
        amount=80,
        unit="litres",
        on="2026-07-04",
    )
    assert topup["batch_volume_litres"] == 100
    assert len(cultures.list_inputs(store, "ROT-1")) == 2
    assert len(cultures.list_harvests(store, batch_code="ROT-1")) == 1


def test_feed_link_must_be_live():
    store = seeded()
    feeding.create_feed(
        store,
        ACTOR,
        code="PELLET",
        name="Pellet",
        kind="pellet",
        stock_grams=1000,
    )
    with pytest.raises(ConflictError, match="only live feed"):
        rotifers(store, feed_code="PELLET")


def test_demand_and_culture_report():
    store = seeded()
    feeding.create_feed(
        store,
        ACTOR,
        code="ROTIFER-LIVE",
        name="Live rotifers",
        kind="live",
        stock_grams=0,
    )
    feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="ROTIFER-LIVE",
        ration_grams=70,
        interval_days=1,
        starts_on="2026-07-01",
    )
    rotifers(store, feed_code="ROTIFER-LIVE")
    cultures.record_count(
        store, ACTOR, "ROT-1", density_per_ml=200, counted_on="2026-07-04"
    )
    cultures.record_harvest(
        store,
        ACTOR,
        "ROT-1",
        volume_litres=40,
        harvested_on="2026-07-04",
        credit_grams=245,
    )
    demand = cultures.demand_report(store, as_of="2026-07-05")
    assert demand["demand_grams_per_day"] == 70
    assert demand["demand_grams_per_week"] == 490
    assert demand["credited_grams_last_week"] == 245
    assert demand["coverage_percent"] == 50.0
    report = cultures.culture_report(store, as_of="2026-07-05")
    assert report["vessels"] == 2
    assert report["vessels_occupied"] == 1
    assert report["batches_by_status"] == {"harvesting": 1}
    assert report["forecasts"][0]["batch_code"] == "ROT-1"
    assert cultures.list_batches(store, organism="rotifer")[0]["code"] == "ROT-1"
    assert cultures.list_vessels(store, status="active")
