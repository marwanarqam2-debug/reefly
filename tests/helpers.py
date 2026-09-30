"""Shared test fixtures: an in-memory store seeded with basics."""

from __future__ import annotations

from typing import Any

from reefly import exhibits, species, tanks
from reefly.store import Store

ACTOR = "keeper-ana"


def make_store() -> Store:
    return Store(":memory:")


def seed_exhibit(store: Store, code: str = "REEF") -> dict[str, object]:
    return exhibits.create_exhibit(
        store,
        ACTOR,
        code=code,
        name="Coral Reef Gallery",
        theme="tropical reef",
        visitor_capacity=400,
        opened_on="2024-03-01",
    )


def seed_tank(
    store: Store, code: str = "REEF-1", **overrides: object
) -> dict[str, object]:
    if not store.one("SELECT code FROM exhibits WHERE code='REEF'"):
        seed_exhibit(store)
    kwargs: dict[str, Any] = {
        "code": code,
        "exhibit_code": "REEF",
        "name": "Main Reef Tank",
        "volume_litres": 120_000,
        "salinity_class": "marine",
        "temp_min_c": 23,
        "temp_max_c": 27,
        "bioload_capacity_kg": 250,
    }
    kwargs.update(overrides)
    return tanks.create_tank(store, ACTOR, **kwargs)


def seed_species(
    store: Store, code: str = "CLOWN", **overrides: object
) -> dict[str, object]:
    kwargs: dict[str, Any] = {
        "code": code,
        "common_name": "Ocellaris Clownfish",
        "scientific_name": "Amphiprion ocellaris",
        "salinity_class": "marine",
        "temp_min_c": 24,
        "temp_max_c": 26,
        "ph_min": 7.9,
        "ph_max": 8.4,
        "salinity_min_ppt": 30,
        "salinity_max_ppt": 36,
        "diet": "omnivore",
        "temperament": "semi-aggressive",
        "adult_size_cm": 11,
        "min_group_size": 2,
        "bioload_kg": 0.05,
    }
    kwargs.update(overrides)
    return species.create_species(store, ACTOR, **kwargs)
