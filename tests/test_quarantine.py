"""Quarantine clearance and release rules."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, quarantine, specimens
from reefly.errors import ConflictError


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="QT-1", name="Quarantine 1", status="quarantine")
    seed_species(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="vet-tech")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-Q",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        acquired_on="2023-01-01",
        quarantine_days=21,
    )
    return store


def complete_panel(store, on="2023-01-20"):  # type: ignore[no-untyped-def]
    for kind in quarantine.BASE_PANEL:
        quarantine.record_screening(
            store,
            ACTOR,
            "CLOWNS-Q",
            test_kind=kind,
            result="negative",
            performed_by="ANA",
            performed_on=on,
        )


def test_clearance_respects_observation_period() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-01-15")
    assert exc.value.code == "observation_incomplete"
    complete_panel(store)
    case = quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-01-22")
    assert case["status"] == "cleared"
    with pytest.raises(ConflictError):
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-01-23")


def test_symptoms_block_clearance_until_resolved() -> None:
    store = seeded()
    quarantine.record_symptoms(store, ACTOR, "CLOWNS-Q", "white spots on fins")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-02-01")
    assert exc.value.code == "symptoms_unresolved"
    quarantine.record_symptoms(store, ACTOR, "CLOWNS-Q", "")
    complete_panel(store)
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-02-01")


def test_release_requires_clearance_and_fit() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        quarantine.release_case(store, ACTOR, "CLOWNS-Q", "REEF-1")
    assert exc.value.code == "not_cleared"
    complete_panel(store)
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2023-01-22")
    seed_tank(store, code="FRESH-1", name="Amazon", salinity_class="fresh")
    with pytest.raises(ConflictError):
        quarantine.release_case(store, ACTOR, "CLOWNS-Q", "FRESH-1")
    row = quarantine.release_case(
        store, ACTOR, "CLOWNS-Q", "REEF-1", released_on="2023-01-23"
    )
    assert row["status"] == "resident"
    assert row["tank_code"] == "REEF-1"
    history = specimens.specimen_history(store, "CLOWNS-Q")
    assert history["quarantine_cases"][0]["status"] == "released"
    assert history["transfers"][0]["reason"] == "quarantine release"


def test_reject_removes_from_collection() -> None:
    store = seeded()
    case = quarantine.reject_case(
        store, ACTOR, "CLOWNS-Q", reason="supplier recall, returned"
    )
    assert case["status"] == "rejected"
    row = specimens.get_specimen(store, "CLOWNS-Q")
    assert row["status"] == "transferred-out"
    assert row["tank_code"] is None
