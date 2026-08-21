"""Grounds: tree risk clocks, nesting law, water budgets, tasks."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import grounds
from reefly.errors import ConflictError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_tree(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "OAK-1",
        "species": "English oak",
        "location": "entrance plaza",
        "target": "high",
        "height_m": 18.0,
        "canopy_spread_m": 14.0,
        "planted_on": "2005-04-01",
    }
    kwargs.update(overrides)
    return grounds.create_tree(store, ACTOR, **kwargs)


def test_inspection_clock_follows_risk() -> None:
    store = make_store()
    tree = seed_tree(store)
    assert tree["inspection_interval_days"] == 365
    grounds.inspect_tree(
        store,
        ACTOR,
        "OAK-1",
        condition="poor",
        inspector="Arborist Ann",
        inspected_on="2026-01-10",
        defects="deadwood over the queue",
        work_kind="deadwood-removal",
        work_severity="urgent",
    )
    tree = grounds.get_tree(store, "OAK-1", as_of="2026-01-10")
    assert tree["condition"] == "poor"
    assert tree["inspection_interval_days"] == 180
    assert tree["inspection_due_on"] == "2026-07-09"
    assert tree["open_work"] == 1
    work = grounds.list_work(store, open_only=True)[0]
    assert work["deadline_on"] == "2026-02-09"
    assert grounds.inspection_interval_days("low", "good") == 1095
    assert domain_violations(store) == []


def test_nesting_season_blocks_work() -> None:
    store = make_store()
    seed_tree(store)
    inspection = grounds.inspect_tree(
        store,
        ACTOR,
        "OAK-1",
        condition="fair",
        inspector="Ann",
        inspected_on="2026-04-01",
        work_kind="crown-lift",
    )
    work_id = int(inspection["work_id"])
    with pytest.raises(ConflictError) as exc:
        grounds.complete_work(store, ACTOR, work_id, completed_on="2026-04-10")
    assert exc.value.code == "nesting_check_required"
    grounds.record_nesting_check(
        store,
        ACTOR,
        "OAK-1",
        checked_on="2026-04-09",
        checker="Ecologist",
        active_nests=2,
    )
    with pytest.raises(ConflictError) as exc:
        grounds.complete_work(store, ACTOR, work_id, completed_on="2026-04-10")
    assert exc.value.code == "active_nests"
    grounds.record_nesting_check(
        store,
        ACTOR,
        "OAK-1",
        checked_on="2026-05-20",
        checker="Ecologist",
        active_nests=0,
    )
    done = grounds.complete_work(
        store,
        ACTOR,
        work_id,
        completed_on="2026-05-25",
        contractor="TreeCo",
        cost="850.00",
    )
    assert done["status"] == "completed"
    assert domain_violations(store) == []


def test_protected_tree_needs_consent() -> None:
    store = make_store()
    seed_tree(store, protected=True)
    inspection = grounds.inspect_tree(
        store,
        ACTOR,
        "OAK-1",
        condition="poor",
        inspector="Ann",
        inspected_on="2026-01-10",
        work_kind="crown-reduction",
    )
    work_id = int(inspection["work_id"])
    with pytest.raises(ConflictError) as exc:
        grounds.complete_work(store, ACTOR, work_id, completed_on="2026-01-20")
    assert exc.value.code == "consent_required"
    done = grounds.complete_work(
        store,
        ACTOR,
        work_id,
        completed_on="2026-01-20",
        consent_reference="TPO-2026-014",
    )
    assert done["status"] == "completed"
    assert domain_violations(store) == []


def test_storm_damage_raises_emergency_work() -> None:
    store = make_store()
    seed_tree(store)
    grounds.inspect_tree(
        store,
        ACTOR,
        "OAK-1",
        condition="good",
        inspector="Ann",
        inspected_on="2026-01-10",
    )
    work = grounds.report_storm_damage(
        store,
        ACTOR,
        "OAK-1",
        reported_on="2026-02-01",
        description="limb down over the path",
    )
    assert work["severity"] == "emergency"
    assert work["deadline_on"] == "2026-02-03"
    due = grounds.grounds_due(store, as_of="2026-02-02")
    assert [t["code"] for t in due["inspections_due"]] == ["OAK-1"]
    assert len(due["open_work"]) == 1


def test_felling_marks_tree() -> None:
    store = make_store()
    seed_tree(store, condition="dead")
    inspection = grounds.inspect_tree(
        store,
        ACTOR,
        "OAK-1",
        condition="dead",
        inspector="Ann",
        inspected_on="2026-01-10",
        work_kind="fell",
        work_severity="urgent",
    )
    grounds.complete_work(
        store,
        ACTOR,
        int(inspection["work_id"]),
        completed_on="2026-01-15",
        contractor="TreeCo",
        cost="2400.00",
    )
    assert grounds.get_tree(store, "OAK-1")["status"] == "felled"
    assert domain_violations(store) == []


def test_water_budget_by_bed_kind() -> None:
    store = make_store()
    grounds.create_bed(
        store,
        ACTOR,
        code="DRY-1",
        name="Mediterranean bed",
        kind="drought-tolerant",
        area_m2=50,
        planted_on="2025-05-01",
    )
    bed = grounds.get_bed(store, "DRY-1", as_of="2026-07-01")
    assert bed["weekly_budget_litres"] == 400.0
    watering = grounds.record_watering(
        store,
        ACTOR,
        "DRY-1",
        litres=300,
        watered_on="2026-07-01",
        source="rainwater",
    )
    assert watering["over_budget"] is False
    watering = grounds.record_watering(
        store,
        ACTOR,
        "DRY-1",
        litres=200,
        watered_on="2026-07-03",
        source="mains",
    )
    assert watering["over_budget"] is True
    due = grounds.grounds_due(store, as_of="2026-07-03")
    assert [b["code"] for b in due["beds_over_budget"]] == ["DRY-1"]
    report = grounds.grounds_report(store, as_of="2026-07-03")
    assert report["watering_litres"] == 500.0
    assert report["mains_share_percent"] == 40.0


def test_seasonal_tasks() -> None:
    store = make_store()
    task = grounds.create_task(
        store,
        ACTOR,
        kind="path-gritting",
        title="Grit entrance paths",
        due_on="2026-01-05",
        location="entrance",
    )
    due = grounds.grounds_due(store, as_of="2026-01-07")
    assert due["tasks_due"][0]["days_overdue"] == 2
    done = grounds.complete_task(
        store,
        ACTOR,
        int(task["id"]),
        completed_on="2026-01-07",
        completed_by="grounds team",
        cost="40.00",
    )
    assert done["overdue"] is True
    report = grounds.grounds_report(store, as_of="2026-01-08")
    assert report["tasks_completed"] == 1
    assert report["task_cost_cents"] == 4000
