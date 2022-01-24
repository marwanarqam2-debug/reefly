"""Species profiles and incompatibility rules."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import species
from reefly.errors import ConflictError, NotFoundError


def test_species_creation_and_uniqueness() -> None:
    store = make_store()
    row = seed_species(store)
    assert row["scientific_name"] == "Amphiprion ocellaris"
    with pytest.raises(ConflictError):
        seed_species(store)
    with pytest.raises(ConflictError) as exc:
        seed_species(store, code="CLOWN2")
    assert exc.value.code == "duplicate_scientific_name"


def test_salinity_class_must_match_range() -> None:
    store = make_store()
    with pytest.raises(ConflictError) as exc:
        seed_species(store, salinity_min_ppt=0, salinity_max_ppt=2)
    assert exc.value.code == "salinity_class_mismatch"
    fresh = seed_species(
        store,
        code="GUPPY",
        common_name="Guppy",
        scientific_name="Poecilia reticulata",
        salinity_class="fresh",
        salinity_min_ppt=0,
        salinity_max_ppt=0.5,
        ph_min=6.8,
        ph_max=7.8,
    )
    assert fresh["salinity_class"] == "fresh"


def test_incompatibility_pair_is_symmetric() -> None:
    store = make_store()
    seed_species(store)
    seed_species(
        store,
        code="LION",
        common_name="Lionfish",
        scientific_name="Pterois volitans",
        diet="carnivore",
        temperament="aggressive",
        adult_size_cm=38,
        bioload_kg=0.8,
    )
    species.add_incompatibility(
        store, ACTOR, "LION", "CLOWN", reason="lionfish eats clownfish"
    )
    assert species.are_incompatible(store, "CLOWN", "LION") is not None
    with pytest.raises(ConflictError):
        species.add_incompatibility(store, ACTOR, "CLOWN", "LION")
    with pytest.raises(ConflictError):
        species.add_incompatibility(store, ACTOR, "CLOWN", "CLOWN")
    species.remove_incompatibility(store, ACTOR, "CLOWN", "LION")
    assert species.are_incompatible(store, "CLOWN", "LION") is None
    with pytest.raises(NotFoundError):
        species.remove_incompatibility(store, ACTOR, "CLOWN", "LION")


def test_tank_fit_checks() -> None:
    store = make_store()
    clown = seed_species(store)
    tank = seed_tank(store)
    assert species.check_tank_fit(clown, tank) == []
    cold = seed_tank(
        store, code="COLD-1", name="Coldwater", temp_min_c=8, temp_max_c=12
    )
    problems = species.check_tank_fit(clown, cold)
    assert any("temperature" in p for p in problems)
    fresh_tank = seed_tank(store, code="FRESH-1", name="Amazon", salinity_class="fresh")
    problems = species.check_tank_fit(clown, fresh_tank)
    assert any("salinity" in p for p in problems)
