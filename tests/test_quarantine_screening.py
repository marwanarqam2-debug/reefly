"""Quarantine screening panel: clearance gate, extensions, reporting."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import health, keepers, ops, quarantine, specimens
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seeded(*, conservation: str = "least-concern") -> Store:
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="QT-1", name="Quarantine 1", status="quarantine")
    seed_species(store, conservation_status=conservation)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="vet-tech")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-Q",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        acquired_on="2026-01-01",
        quarantine_days=21,
    )
    return store


def screen(
    store: Store,
    kind: str,
    result: str = "negative",
    on: str = "2026-01-20",
    by: str = "ANA",
) -> dict:
    return quarantine.record_screening(
        store,
        ACTOR,
        "CLOWNS-Q",
        test_kind=kind,
        result=result,
        performed_by=by,
        performed_on=on,
    )


def complete_panel(store: Store, on: str = "2026-01-20") -> None:
    case = quarantine.open_case_for(store, "CLOWNS-Q")
    assert case is not None
    for kind in quarantine.required_panel(store, case):
        screen(store, kind, on=on)


def test_migration_58_screening_table_and_extension_columns() -> None:
    store = make_store()
    assert store.schema_version() >= 58
    columns = {row["name"] for row in store.all("PRAGMA table_info(quarantine_cases)")}
    assert {"extension_days", "extension_reason", "extended_by"} <= columns
    tables = {
        row["name"]
        for row in store.all("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "quarantine_screenings" in tables


def test_clearance_requires_complete_negative_panel() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "screening_incomplete"
    screen(store, "visual-exam")
    screen(store, "fecal-exam")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "screening_incomplete"
    assert "skin-scrape" in str(exc.value)
    row = screen(store, "skin-scrape")
    assert row["panel_negative"] == 3
    assert row["panel_total"] == 3
    assert row["ready_to_clear"] is True  # as of today, panel complete
    case = quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert case["status"] == "cleared"
    assert case["ready_to_clear"] is False


def test_screening_after_clearance_date_does_not_count() -> None:
    store = seeded()
    complete_panel(store, on="2026-01-25")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "screening_incomplete"
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-25")


def test_positive_screening_extends_and_widens_panel() -> None:
    store = seeded()
    row = screen(store, "skin-scrape", result="positive", on="2026-01-10")
    assert row["extension_days"] == quarantine.POSITIVE_EXTENSION_DAYS
    assert row["earliest_clearance_on"] == "2026-02-05"
    assert set(row["required_panel"]) == {
        "visual-exam",
        "fecal-exam",
        "skin-scrape",
        "bacterial-culture",
        "viral-pcr",
        "gill-biopsy",
    }
    # Even with the widened panel negative, the extension holds.
    complete_panel(store, on="2026-01-20")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "observation_incomplete"
    case = quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-02-05")
    assert case["status"] == "cleared"
    assert ops.domain_violations(store) == []


def test_positive_latest_result_blocks_until_negative_retest() -> None:
    store = seeded()
    complete_panel(store)
    screen(store, "fecal-exam", result="positive", on="2026-01-21")
    # Panel widened and observation extended to 2026-02-05.
    for kind in ("bacterial-culture", "viral-pcr", "gill-biopsy"):
        screen(store, kind, on="2026-01-22")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-02-05")
    assert exc.value.code == "screening_positive"
    screen(store, "fecal-exam", on="2026-02-04")
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-02-05")


def test_inconclusive_blocks_until_conclusive_retest() -> None:
    store = seeded()
    screen(store, "visual-exam", result="inconclusive")
    screen(store, "fecal-exam")
    screen(store, "skin-scrape")
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "screening_inconclusive"
    screen(store, "visual-exam", on="2026-01-21")
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")


def test_threatened_species_needs_wider_panel() -> None:
    store = seeded(conservation="endangered")
    case = quarantine.open_case_for(store, "CLOWNS-Q")
    assert case is not None
    assert quarantine.required_panel(store, case) == (
        "visual-exam",
        "fecal-exam",
        "skin-scrape",
        "bacterial-culture",
        "viral-pcr",
    )
    for kind in quarantine.BASE_PANEL:
        screen(store, kind)
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "screening_incomplete"
    assert "bacterial-culture" in str(exc.value)


def test_screening_validation() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        screen(store, "x-ray")
    with pytest.raises(ValidationError) as exc:
        screen(store, "visual-exam", on="2025-12-31")
    assert exc.value.code == "screening_before_intake"
    with pytest.raises(Exception) as exc:
        screen(store, "visual-exam", by="NOBODY")
    assert getattr(exc.value, "code", "") in ("keeper_not_found", "not_found")
    complete_panel(store)
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    with pytest.raises(ConflictError) as exc:
        screen(store, "visual-exam", on="2026-01-23")
    assert exc.value.code == "no_open_case"


def test_manual_extension_needs_senior_role_and_reason() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        quarantine.extend_observation(
            store,
            ACTOR,
            "CLOWNS-Q",
            keeper_code="EVE",
            days=7,
            reason="slow to feed",
        )
    assert exc.value.code == "extension_senior_required"
    case = quarantine.extend_observation(
        store,
        ACTOR,
        "CLOWNS-Q",
        keeper_code="ANA",
        days=7,
        reason="slow to feed, recheck appetite",
    )
    assert case["extension_days"] == 7
    assert case["earliest_clearance_on"] == "2026-01-29"
    assert case["extended_by"] == "ANA"
    complete_panel(store)
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "observation_incomplete"
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-29")
    assert ops.domain_violations(store) == []


def test_active_treatment_and_withdrawal_block_clearance_and_release() -> None:
    store = seeded()
    complete_panel(store)
    health.create_medication(
        store,
        ACTOR,
        code="PRAZI",
        name="Praziquantel",
        unit="ml",
        stock_amount=500,
        withdrawal_days=10,
    )
    course = health.prescribe(
        store,
        ACTOR,
        specimen_code="CLOWNS-Q",
        medication_code="PRAZI",
        dose_basis="flat",
        dose_rate=2,
        total_doses=1,
        starts_on="2026-01-15",
    )
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-22")
    assert exc.value.code == "treatment_active"
    health.administer(store, ACTOR, int(course["id"]), given_on="2026-01-22")
    # Withdrawal runs until 2026-02-01.
    with pytest.raises(ConflictError) as exc:
        quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-01-25")
    assert exc.value.code == "withdrawal_active"
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-02-02")
    row = quarantine.release_case(
        store, ACTOR, "CLOWNS-Q", "REEF-1", released_on="2026-02-02"
    )
    assert row["status"] == "resident"


def test_due_cases_and_report() -> None:
    store = seeded()
    assert quarantine.due_cases(store, as_of="2026-01-21") == []
    due = quarantine.due_cases(store, as_of="2026-01-22")
    assert len(due) == 1
    assert due[0]["ready_to_clear"] is False
    assert any("screening" in b for b in due[0]["blockers"])
    screen(store, "skin-scrape", result="positive", on="2026-01-22")
    complete_panel(store, on="2026-01-23")
    report = quarantine.quarantine_report(store, as_of="2026-02-05")
    assert report["by_status"]["observing"] == 1
    assert report["ready_to_clear"] == 1
    assert report["extended_cases"] == 1
    assert report["extension_days_total"] == 14
    assert report["positive_rate_percent_by_kind"]["skin-scrape"] == 50.0
    assert report["screenings"] == 7
    quarantine.clear_case(store, ACTOR, "CLOWNS-Q", cleared_on="2026-02-05")
    report = quarantine.quarantine_report(store, as_of="2026-02-05")
    assert report["awaiting_release"] == 1
    assert report["median_days_to_clear"] == 35.0
    listed = quarantine.list_screenings(store, "CLOWNS-Q")
    assert len(listed) == 7
    assert listed[0]["test_kind"] == "skin-scrape"
