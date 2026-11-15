"""Life-support equipment, readings, maintenance and tank risk."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import equipment, specimens
from reefly.errors import ConflictError, ValidationError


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
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Main return pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2023-01-01",
        purchase_cost="4500.00",
    )
    return store


def test_create_defaults_and_owner_rule():
    store = seeded()
    row = equipment.equipment_summary(store, "PUMP-1")
    assert row["critical"] is True  # pumps are critical by default
    assert row["maintenance_interval_days"] == 90
    assert row["next_maintenance_on"] == "2023-04-01"
    assert row["purchase_cost"] == "$4,500.00"
    with pytest.raises(ValidationError):
        equipment.create_equipment(
            store,
            ACTOR,
            code="X-1",
            name="x",
            kind="pump",
        )
    with pytest.raises(ValidationError):
        equipment.create_equipment(
            store,
            ACTOR,
            code="X-1",
            name="x",
            kind="pump",
            tank_code="REEF-1",
            exhibit_code="REEF",
        )
    with pytest.raises(ConflictError):
        equipment.create_equipment(
            store,
            ACTOR,
            code="PUMP-1",
            name="dup",
            kind="pump",
            tank_code="REEF-1",
        )
    light = equipment.create_equipment(
        store,
        ACTOR,
        code="LIGHT-1",
        name="Reef light",
        kind="light",
        exhibit_code="REEF",
        installed_on="2023-01-01",
    )
    assert light["critical"] is False
    assert len(equipment.list_equipment(store, tank_code="REEF-1")) == 1


def test_out_of_band_reading_degrades():
    store = seeded()
    ok = equipment.record_reading(
        store,
        ACTOR,
        "PUMP-1",
        kind="flow-lpm",
        value=800,
        expected_min=600,
        expected_max=1000,
        read_on="2023-01-10",
    )
    assert ok["in_band"] is True
    assert ok["equipment_status"] == "running"
    bad = equipment.record_reading(
        store,
        ACTOR,
        "PUMP-1",
        kind="flow-lpm",
        value=300,
        expected_min=600,
        expected_max=1000,
        read_on="2023-01-11",
    )
    assert bad["in_band"] is False
    assert bad["equipment_status"] == "degraded"
    summary = equipment.equipment_summary(store, "PUMP-1")
    assert summary["latest_readings"][0]["value"] == 300
    assert len(equipment.list_readings(store, "PUMP-1", kind="flow-lpm")) == 2


def test_failure_maintenance_and_return():
    store = seeded()
    with pytest.raises(ValidationError):
        equipment.set_status(store, ACTOR, "PUMP-1", "down")
    equipment.set_status(store, ACTOR, "PUMP-1", "down", reason="seal failure, leaking")
    with pytest.raises(ConflictError):
        equipment.set_status(store, ACTOR, "PUMP-1", "running")
    record = equipment.record_maintenance(
        store,
        ACTOR,
        "PUMP-1",
        kind="repair",
        done_on="2023-01-12",
        cost="320.50",
        downtime_hours=6,
    )
    assert record["equipment_status"] == "running"
    assert record["next_maintenance_on"] == "2023-04-12"
    assert record["cost"] == "$320.50"
    summary = equipment.equipment_summary(store, "PUMP-1")
    assert summary["maintenance_count"] == 1
    assert summary["maintenance_cost"] == "$320.50"
    assert equipment.maintenance_history(store, "PUMP-1")[0]["kind"] == "repair"


def test_maintenance_due_and_tank_risk():
    store = seeded()
    equipment.create_equipment(
        store,
        ACTOR,
        code="SKIM-1",
        name="Skimmer",
        kind="skimmer",
        tank_code="REEF-1",
        installed_on="2023-01-01",
    )
    due = equipment.maintenance_due(store, on="2023-02-01")
    assert [d["code"] for d in due] == ["SKIM-1"]  # 14-day interval
    assert due[0]["days_overdue"] == 17
    risk = equipment.tank_risk_report(store, on="2023-02-01")
    assert risk["tanks_at_risk"][0]["risk"] == "medium"
    equipment.set_status(store, ACTOR, "PUMP-1", "down", reason="motor burnt")
    risk = equipment.tank_risk_report(store, on="2023-02-01")
    entry = risk["tanks_at_risk"][0]
    assert entry["risk"] == "critical"  # critical pump down, animals inside
    assert entry["down"] == ["PUMP-1"]
    assert entry["resident_count"] == 10


def test_decommissioned_is_final():
    store = seeded()
    equipment.set_status(store, ACTOR, "PUMP-1", "decommissioned", reason="replaced")
    with pytest.raises(ConflictError):
        equipment.set_status(store, ACTOR, "PUMP-1", "running")
    with pytest.raises(ConflictError):
        equipment.record_reading(store, ACTOR, "PUMP-1", kind="flow-lpm", value=1)
    with pytest.raises(ConflictError):
        equipment.record_maintenance(store, ACTOR, "PUMP-1", kind="repair")
    assert equipment.maintenance_due(store, on="2024-01-01") == []
