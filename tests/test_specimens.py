"""Specimens: placement rules, transfers, mortality."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import quarantine, species, specimens, tanks
from reefly.errors import ConflictError


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store)
    return store


def test_direct_placement_and_group_rule() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWN-1",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=1,
        )
    assert exc.value.code == "min_group_size"
    row = specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=6,
        source="captive-bred supplier",
    )
    assert row["status"] == "resident"
    summary = tanks.tank_summary(store, "REEF-1")
    assert summary["resident_count"] == 6
    assert summary["bioload_kg"] == pytest.approx(0.3)


def test_placement_refuses_wrong_class_and_incompatible() -> None:
    store = seeded()
    seed_tank(store, code="FRESH-1", name="Amazon", salinity_class="fresh")
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWNS-A",
            species_code="CLOWN",
            tank_code="FRESH-1",
            quantity=2,
        )
    assert exc.value.code == "tank_fit"
    seed_species(
        store,
        code="LION",
        common_name="Lionfish",
        scientific_name="Pterois volitans",
        diet="carnivore",
        temperament="aggressive",
        adult_size_cm=38,
        bioload_kg=0.8,
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    species.add_incompatibility(store, ACTOR, "CLOWN", "LION", reason="predation")
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="LION-1",
            species_code="LION",
            tank_code="REEF-1",
            quantity=1,
        )
    assert exc.value.code == "incompatible_resident"


def test_bioload_capacity_enforced() -> None:
    store = make_store()
    seed_tank(store, bioload_capacity_kg=0.2)
    seed_species(store)
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWNS-A",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=6,
        )
    assert exc.value.code == "bioload_capacity"


def test_transfer_rules() -> None:
    store = seeded()
    seed_tank(store, code="REEF-2", name="Reef Annex")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    moved = specimens.transfer_specimen(
        store, ACTOR, "CLOWNS-A", "REEF-2", reason="display rotation"
    )
    assert moved["tank_code"] == "REEF-2"
    history = specimens.specimen_history(store, "CLOWNS-A")
    assert len(history["transfers"]) == 1
    with pytest.raises(ConflictError):
        specimens.transfer_specimen(store, ACTOR, "CLOWNS-A", "REEF-2")
    with pytest.raises(ConflictError) as exc:
        tanks.set_tank_status(store, ACTOR, "REEF-2", "maintenance")
    assert exc.value.code == "tank_occupied"


def test_mortality_partial_and_full() -> None:
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    with pytest.raises(ConflictError):
        specimens.record_death(store, ACTOR, "CLOWNS-A", quantity=5)
    row = specimens.record_death(
        store, ACTOR, "CLOWNS-A", quantity=1, cause="jumped, found on floor"
    )
    assert row["quantity"] == 3
    row = specimens.record_death(store, ACTOR, "CLOWNS-A", quantity=3)
    assert row["status"] == "deceased"
    assert row["tank_code"] is None
    with pytest.raises(ConflictError):
        specimens.record_death(store, ACTOR, "CLOWNS-A", quantity=1)


def test_quarantine_intake_via_specimen_create() -> None:
    store = seeded()
    seed_tank(store, code="QT-1", name="Quarantine 1", status="quarantine")
    row = specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-Q",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        acquired_on="2023-01-01",
    )
    assert row["status"] == "quarantine"
    cases = quarantine.list_cases(store, status="observing")
    assert len(cases) == 1
    assert cases[0]["observation_days"] == 30
    assert cases[0]["earliest_clearance_on"] == "2023-01-31"
    with pytest.raises(ConflictError) as exc:
        specimens.transfer_specimen(store, ACTOR, "CLOWNS-Q", "REEF-1")
    assert exc.value.code == "specimen_in_quarantine"
