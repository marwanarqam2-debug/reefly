"""Life-support outages: downtime records, tasks, placement gate, reports."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import equipment, keepers, ops, specimens
from reefly.errors import ConflictError
from reefly.store import Store


def seeded() -> Store:
    store = make_store()
    seed_tank(store)  # REEF-1, 120k litres, marine
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Return pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2026-01-01",
    )
    equipment.create_equipment(
        store,
        ACTOR,
        code="FILTER-1",
        name="Sand filter",
        kind="filter",
        tank_code="REEF-1",
        installed_on="2026-01-01",
    )
    return store


def test_migration_60_outage_table() -> None:
    store = make_store()
    assert store.schema_version() >= 60
    tables = {
        r["name"]
        for r in store.all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "equipment_outages" in tables


def test_critical_down_on_occupied_tank_opens_outage_and_task() -> None:
    store = seeded()
    summary = equipment.set_status(
        store, ACTOR, "PUMP-1", "down", reason="seal failure", on="2026-01-10"
    )
    assert summary["failure_count"] == 1
    outage = summary["open_outage"]
    assert outage is not None
    assert outage["went_down_on"] == "2026-01-10"
    assert outage["task_id"] is not None
    task = keepers.get_task(store, int(outage["task_id"]))
    assert task["priority"] == "urgent"
    assert task["kind"] == "maintenance"
    assert task["tank_code"] == "REEF-1"
    assert ops.domain_violations(store) == []


def test_placement_refused_while_critical_kind_lost() -> None:
    store = seeded()
    equipment.set_status(
        store, ACTOR, "PUMP-1", "down", reason="motor burnt", on="2026-01-10"
    )
    assert equipment.lost_critical_kinds(store, "REEF-1") == ["pump"]
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWNS-B",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=2,
        )
    assert exc.value.code == "life_support_down"
    # A running backup pump restores placement.
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-2",
        name="Backup pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2026-01-11",
    )
    assert equipment.lost_critical_kinds(store, "REEF-1") == []
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-B",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )


def test_maintenance_return_closes_outage_and_measures_downtime() -> None:
    store = seeded()
    equipment.set_status(
        store, ACTOR, "PUMP-1", "down", reason="seal failure", on="2026-01-10"
    )
    equipment.set_status(store, ACTOR, "PUMP-1", "maintenance", on="2026-01-11")
    report = equipment.outage_report(store, as_of="2026-01-13")
    assert report["open_count"] == 1
    assert report["open_outages"][0]["days_down"] == 3
    record = equipment.record_maintenance(
        store, ACTOR, "PUMP-1", kind="repair", done_on="2026-01-14"
    )
    assert record["equipment_status"] == "running"
    summary = equipment.equipment_summary(store, "PUMP-1")
    assert summary["open_outage"] is None
    report = equipment.outage_report(store, as_of="2026-01-20")
    assert report["open_count"] == 0
    assert report["closed_count"] == 1
    assert report["median_days_to_restore"] == 4.0
    assert report["downtime_days_by_kind"]["pump"] == 4
    assert ops.domain_violations(store) == []


def test_repeat_failures_and_noncritical_no_task() -> None:
    store = seeded()
    equipment.create_equipment(
        store,
        ACTOR,
        code="SKIM-1",
        name="Skimmer",
        kind="skimmer",
        tank_code="REEF-1",
        installed_on="2026-01-01",
    )
    summary = equipment.set_status(
        store, ACTOR, "SKIM-1", "down", reason="impeller jam", on="2026-01-05"
    )
    assert summary["open_outage"]["task_id"] is None  # not critical
    equipment.set_status(store, ACTOR, "SKIM-1", "maintenance", on="2026-01-06")
    equipment.record_maintenance(
        store, ACTOR, "SKIM-1", kind="repair", done_on="2026-01-06"
    )
    equipment.set_status(
        store,
        ACTOR,
        "SKIM-1",
        "down",
        reason="impeller jam again",
        on="2026-01-20",
    )
    report = equipment.outage_report(store, as_of="2026-01-22")
    assert report["repeat_failure_units"] == {"SKIM-1": 2}
    assert report["open_outages"][0]["days_down"] == 2


def test_redundancy_report_names_single_points_and_gaps() -> None:
    store = seeded()
    report = equipment.redundancy_report(store)
    tank = next(t for t in report["tanks"] if t["tank_code"] == "REEF-1")
    # 120k-litre marine tank needs pump, filter, backup-power, skimmer.
    assert tank["coverage"]["pump"]["state"] == "single-point"
    assert tank["coverage"]["filter"]["state"] == "single-point"
    assert tank["coverage"]["backup-power"]["state"] == "missing"
    assert tank["coverage"]["skimmer"]["state"] == "missing"
    assert report["single_points_of_failure"] == 2
    assert report["uncovered_required_kinds"] == 2
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-2",
        name="Backup pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2026-01-02",
    )
    equipment.set_status(
        store,
        ACTOR,
        "FILTER-1",
        "down",
        reason="media collapse",
        on="2026-01-03",
    )
    report = equipment.redundancy_report(store)
    tank = next(t for t in report["tanks"] if t["tank_code"] == "REEF-1")
    assert tank["coverage"]["pump"]["state"] == "redundant"
    assert tank["coverage"]["filter"]["state"] == "down"
    assert tank["lost_critical_kinds"] == ["filter"]
