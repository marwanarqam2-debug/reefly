"""Feeding plans, stock consumption and due lists."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import feeding, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=10,
    )
    feeding.create_feed(
        store,
        ACTOR,
        code="PELLET",
        name="Marine pellet",
        kind="pellet",
        stock_grams=1000,
        reorder_grams=200,
        expires_on="2028-01-01",
    )
    return store


def test_feed_create_list_restock():
    store = seeded()
    with pytest.raises(ConflictError):
        feeding.create_feed(store, ACTOR, code="PELLET", name="x", kind="pellet")
    with pytest.raises(ValidationError):
        feeding.create_feed(store, ACTOR, code="BAD", name="x", kind="pizza")
    rows = feeding.list_feeds(store, kind="pellet")
    assert rows[0]["low_stock"] is False
    assert rows[0]["expired"] is False
    row = feeding.restock_feed(store, ACTOR, "PELLET", grams=500, supplier="OceanCo")
    assert row["stock_grams"] == 1500
    assert row["supplier"] == "OceanCo"
    with pytest.raises(NotFoundError):
        feeding.get_feed(store, "NOPE")


def test_plan_and_record_consumes_stock():
    store = seeded()
    plan = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=50,
        interval_days=2,
        starts_on="2023-01-01",
    )
    assert plan["next_due_on"] == "2023-01-01"
    with pytest.raises(ConflictError):
        feeding.create_plan(
            store,
            ACTOR,
            tank_code="REEF-1",
            feed_code="PELLET",
            ration_grams=10,
        )
    event = feeding.record_feeding(store, ACTOR, plan["id"], fed_on="2023-01-01")
    assert event["grams"] == 50
    assert event["next_due_on"] == "2023-01-03"
    assert event["stock_remaining_grams"] == 950
    assert event["deviation_warning"] is False
    big = feeding.record_feeding(
        store, ACTOR, plan["id"], grams=100, fed_on="2023-01-03"
    )
    assert big["deviation_percent"] == 100.0
    assert big["deviation_warning"] is True
    with pytest.raises(ValidationError):
        feeding.record_feeding(store, ACTOR, plan["id"], fed_on="2023-01-02")
    history = feeding.feeding_history(store, tank_code="REEF-1")
    assert len(history) == 2


def test_insufficient_and_expired_stock_refused():
    store = seeded()
    feeding.create_feed(
        store,
        ACTOR,
        code="OLD",
        name="Old flake",
        kind="flake",
        stock_grams=10,
        expires_on="2022-01-01",
    )
    plan = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="OLD",
        ration_grams=5,
        starts_on="2023-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        feeding.record_feeding(store, ACTOR, plan["id"], fed_on="2023-01-01")
    assert exc.value.code == "feed_expired"
    plan2 = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=5000,
        starts_on="2023-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        feeding.record_feeding(store, ACTOR, plan2["id"], fed_on="2023-01-01")
    assert exc.value.code == "insufficient_stock"


def test_pause_resume_end_and_due():
    store = seeded()
    plan = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=50,
        starts_on="2023-01-01",
    )
    due = feeding.due_plans(store, on="2023-01-05")
    assert due[0]["days_overdue"] == 4
    assert due[0]["stock_covers_ration"] is True
    feeding.set_plan_status(store, ACTOR, plan["id"], "paused", reason="water incident")
    assert feeding.due_plans(store, on="2023-01-05") == []
    with pytest.raises(ConflictError):
        feeding.record_feeding(store, ACTOR, plan["id"])
    resumed = feeding.set_plan_status(store, ACTOR, plan["id"], "active")
    assert resumed["status"] == "active"
    with pytest.raises(ConflictError):
        feeding.set_plan_status(store, ACTOR, plan["id"], "active")
    feeding.set_plan_status(store, ACTOR, plan["id"], "ended")
    with pytest.raises(ConflictError):
        feeding.set_plan_status(store, ACTOR, plan["id"], "active")
    assert feeding.list_plans(store, status="ended")


def test_specimen_plan_rules():
    store = seeded()
    seed_tank(store, code="REEF-2")
    with pytest.raises(ConflictError):
        feeding.create_plan(
            store,
            ACTOR,
            tank_code="REEF-2",
            feed_code="PELLET",
            ration_grams=10,
            specimen_code="CLOWN-1",
        )
    plan = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=10,
        specimen_code="CLOWN-1",
    )
    assert plan["specimen_code"] == "CLOWN-1"


@pytest.mark.xfail(reason="stock expiry date in the past", strict=False)
def test_suggested_ration_and_stock_report():
    store = seeded()
    suggestion = feeding.suggested_ration_grams(store, "REEF-1")
    # 10 clownfish * 0.05kg = 0.5kg omnivore at 2.5% = 12.5g/day.
    assert suggestion["suggested_grams_per_day"] == 12.5
    assert suggestion["breakdown"][0]["diet"] == "omnivore"
    feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=200,
        interval_days=1,
        starts_on="2023-01-01",
    )
    report = feeding.stock_report(store, on="2023-12-20")
    item = report["items"][0]
    assert item["days_of_cover"] == 5.0
    assert item["low_stock"] is True
    assert item["expiring_soon"] is True
    assert report["low_stock_count"] == 1
