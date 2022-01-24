"""Exhibits and tanks: creation rules and status machines."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_tank

from reefly import exhibits, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError


def test_exhibit_lifecycle() -> None:
    store = make_store()
    row = seed_exhibit(store)
    assert row["status"] == "open"
    with pytest.raises(ConflictError):
        seed_exhibit(store)
    moved = exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance")
    assert moved["status"] == "maintenance"
    with pytest.raises(ConflictError):
        exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance")
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "open")
    summary = exhibits.exhibit_summary(store, "REEF")
    assert summary["tank_count"] == 0
    with pytest.raises(NotFoundError):
        exhibits.get_exhibit(store, "NOPE")


def test_cannot_close_exhibit_with_active_tanks() -> None:
    store = make_store()
    seed_tank(store)
    with pytest.raises(ConflictError) as exc:
        exhibits.set_exhibit_status(store, ACTOR, "REEF", "closed")
    assert exc.value.code == "exhibit_has_active_tanks"
    tanks.set_tank_status(store, ACTOR, "REEF-1", "maintenance")
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "closed")
    with pytest.raises(ConflictError):
        seed_tank(store, code="REEF-2")


def test_tank_validation() -> None:
    store = make_store()
    seed_exhibit(store)
    with pytest.raises(ValidationError):
        seed_tank(store, temp_min_c=28, temp_max_c=24)
    with pytest.raises(ValidationError):
        seed_tank(store, volume_litres=0)
    with pytest.raises(ConflictError):
        seed_tank(store, status="decommissioned")
    row = seed_tank(store)
    assert row["salinity_class"] == "marine"
    with pytest.raises(ConflictError):
        seed_tank(store)


def test_tank_status_machine_is_final_at_decommission() -> None:
    store = make_store()
    seed_tank(store)
    tanks.set_tank_status(store, ACTOR, "REEF-1", "quarantine")
    tanks.set_tank_status(store, ACTOR, "REEF-1", "active")
    tanks.set_tank_status(store, ACTOR, "REEF-1", "decommissioned")
    with pytest.raises(ConflictError) as exc:
        tanks.set_tank_status(store, ACTOR, "REEF-1", "active")
    assert exc.value.code == "invalid_transition"


def test_tank_summary_bioload() -> None:
    store = make_store()
    seed_tank(store)
    summary = tanks.tank_summary(store, "REEF-1")
    assert summary["resident_count"] == 0
    assert summary["bioload_percent"] == 0.0
    assert summary["bioload_headroom_kg"] == 250


def test_list_filters() -> None:
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="QT-1", status="quarantine", name="Quarantine 1")
    assert len(tanks.list_tanks(store, status="quarantine")) == 1
    assert len(tanks.list_tanks(store, salinity_class="marine")) == 2
    assert len(exhibits.list_exhibits(store, status="open")) == 1
    assert exhibits.list_exhibits(store)[0]["tank_count"] == 2
