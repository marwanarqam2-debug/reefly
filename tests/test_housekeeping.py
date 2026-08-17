"""Housekeeping: zone clocks, inspection evidence, spill targets."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import housekeeping, keepers
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_zones(store: Store) -> None:
    seed_exhibit(store)
    keepers.create_keeper(
        store, ACTOR, code="ANA", name="Ana Keeper", hired_on="2024-01-01"
    )
    housekeeping.create_zone(
        store,
        ACTOR,
        code="REEF-GAL",
        name="Reef gallery",
        kind="gallery",
        exhibit_code="REEF",
        area_m2=800,
        routine_interval_hours=24,
        deep_interval_days=30,
        created_on="2026-01-01",
    )
    housekeeping.create_zone(
        store,
        ACTOR,
        code="WC-MAIN",
        name="Main restrooms",
        kind="restrooms",
        area_m2=60,
        routine_interval_hours=2,
        deep_interval_days=7,
        created_on="2026-01-01",
    )


def test_gallery_zone_needs_exhibit() -> None:
    store = make_store()
    seed_exhibit(store)
    with pytest.raises(ValidationError) as exc:
        housekeeping.create_zone(
            store,
            ACTOR,
            code="GAL",
            name="Gallery",
            kind="gallery",
            created_on="2026-01-01",
        )
    assert exc.value.code == "exhibit_required"


def test_zone_clocks_and_due() -> None:
    store = make_store()
    seed_zones(store)
    housekeeping.record_cleaning(
        store,
        ACTOR,
        "REEF-GAL",
        cleaned_on="2026-01-02",
        cleaned_at="07:00",
        keeper_code="ANA",
        duration_minutes=90,
        consumables_cost="12.50",
    )
    zone = housekeeping.get_zone(store, "REEF-GAL", as_of="2026-01-02")
    assert zone["routine_due"] is False
    assert zone["deep_due_on"] == "2026-01-31"
    due = housekeeping.housekeeping_due(store, as_of="2026-01-05")
    overdue = {z["code"] for z in due["routine_overdue"]}
    assert overdue == {"REEF-GAL", "WC-MAIN"}
    # A spill clean does not reset the routine clock.
    housekeeping.record_cleaning(
        store,
        ACTOR,
        "REEF-GAL",
        kind="spill",
        cleaned_on="2026-01-05",
        cleaned_at="10:00",
        keeper_code="ANA",
    )
    zone = housekeeping.get_zone(store, "REEF-GAL", as_of="2026-01-05")
    assert zone["last_routine_clean_on"] == "2026-01-02"
    assert zone["routine_due"] is True


def test_deep_clean_not_around_visitors() -> None:
    store = make_store()
    seed_zones(store)
    with pytest.raises(ConflictError) as exc:
        housekeeping.record_cleaning(
            store,
            ACTOR,
            "REEF-GAL",
            kind="deep",
            cleaned_on="2026-01-10",
            cleaned_at="11:00",
            contractor="CleanCo",
        )
    assert exc.value.code == "deep_clean_around_visitors"
    early = housekeeping.record_cleaning(
        store,
        ACTOR,
        "REEF-GAL",
        kind="deep",
        cleaned_on="2026-01-10",
        cleaned_at="06:00",
        contractor="CleanCo",
        duration_minutes=240,
        consumables_cost="180.00",
    )
    assert early["kind"] == "deep"
    zone = housekeeping.get_zone(store, "REEF-GAL", as_of="2026-01-10")
    assert zone["deep_due_on"] == "2026-02-09"


def test_failed_inspection_opens_action_closed_by_evidence() -> None:
    store = make_store()
    seed_zones(store)
    before = housekeeping.record_cleaning(
        store,
        ACTOR,
        "WC-MAIN",
        cleaned_on="2026-01-03",
        cleaned_at="08:00",
        keeper_code="ANA",
    )
    inspection = housekeeping.record_inspection(
        store,
        ACTOR,
        "WC-MAIN",
        score=62,
        inspector="Mia Manager",
        inspected_on="2026-01-04",
        findings="mirrors streaked, bins full",
    )
    assert inspection["passed"] == 0
    action_id = int(inspection["action_id"])
    with pytest.raises(ValidationError) as exc:
        housekeeping.complete_action(
            store,
            ACTOR,
            action_id,
            cleaning_id=int(before["id"]),
            completed_on="2026-01-04",
        )
    assert exc.value.code == "evidence_predates"
    spill = housekeeping.record_cleaning(
        store,
        ACTOR,
        "WC-MAIN",
        kind="spill",
        cleaned_on="2026-01-04",
        cleaned_at="12:00",
        keeper_code="ANA",
    )
    with pytest.raises(ValidationError) as exc:
        housekeeping.complete_action(
            store,
            ACTOR,
            action_id,
            cleaning_id=int(spill["id"]),
            completed_on="2026-01-04",
        )
    assert exc.value.code == "wrong_clean_kind"
    reclean = housekeeping.record_cleaning(
        store,
        ACTOR,
        "WC-MAIN",
        cleaned_on="2026-01-04",
        cleaned_at="15:00",
        keeper_code="ANA",
    )
    action = housekeeping.complete_action(
        store,
        ACTOR,
        action_id,
        cleaning_id=int(reclean["id"]),
        completed_on="2026-01-04",
    )
    assert action["status"] == "completed"
    again = housekeeping.record_inspection(
        store,
        ACTOR,
        "WC-MAIN",
        score=91,
        inspector="Mia Manager",
        inspected_on="2026-01-05",
    )
    assert again["passed"] == 1
    assert again["action_id"] is None
    assert domain_violations(store) == []


def test_spill_response_targets() -> None:
    store = make_store()
    seed_zones(store)
    report = housekeeping.report_spill(
        store,
        ACTOR,
        "REEF-GAL",
        kind="broken-glass",
        reported_on="2026-01-06",
        reported_at="11:00",
        description="dropped bottle by the tunnel",
    )
    assert report["target_minutes"] == 30
    clean = housekeeping.record_cleaning(
        store,
        ACTOR,
        "REEF-GAL",
        kind="spill",
        cleaned_on="2026-01-06",
        cleaned_at="11:45",
        keeper_code="ANA",
    )
    resolved = housekeeping.resolve_spill(
        store, ACTOR, int(report["id"]), cleaning_id=int(clean["id"])
    )
    assert resolved["response_minutes"] == 45
    assert resolved["target_met"] == 0
    bio = housekeeping.report_spill(
        store,
        ACTOR,
        "WC-MAIN",
        kind="biohazard",
        reported_on="2026-01-06",
        reported_at="12:00",
    )
    wrong = housekeeping.record_cleaning(
        store,
        ACTOR,
        "WC-MAIN",
        kind="spill",
        cleaned_on="2026-01-06",
        cleaned_at="12:20",
        keeper_code="ANA",
    )
    with pytest.raises(ValidationError) as exc:
        housekeeping.resolve_spill(
            store, ACTOR, int(bio["id"]), cleaning_id=int(wrong["id"])
        )
    assert exc.value.code == "wrong_clean_kind"
    right = housekeeping.record_cleaning(
        store,
        ACTOR,
        "WC-MAIN",
        kind="biohazard",
        cleaned_on="2026-01-06",
        cleaned_at="12:40",
        keeper_code="ANA",
    )
    resolved = housekeeping.resolve_spill(
        store, ACTOR, int(bio["id"]), cleaning_id=int(right["id"])
    )
    assert resolved["response_minutes"] == 40
    assert resolved["target_met"] == 1
    assert domain_violations(store) == []


def test_cleaner_must_be_named_and_active() -> None:
    store = make_store()
    seed_zones(store)
    with pytest.raises(ValidationError) as exc:
        housekeeping.record_cleaning(store, ACTOR, "REEF-GAL", cleaned_on="2026-01-02")
    assert exc.value.code == "cleaner_required"
    keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    with pytest.raises(ConflictError) as exc:
        housekeeping.record_cleaning(
            store,
            ACTOR,
            "REEF-GAL",
            cleaned_on="2026-01-02",
            keeper_code="ANA",
        )
    assert exc.value.code == "keeper_not_active"


def test_report_aggregates() -> None:
    store = make_store()
    seed_zones(store)
    housekeeping.record_cleaning(
        store,
        ACTOR,
        "REEF-GAL",
        cleaned_on="2026-01-02",
        cleaned_at="07:00",
        keeper_code="ANA",
        duration_minutes=120,
        consumables_cost="20.00",
    )
    housekeeping.record_inspection(
        store,
        ACTOR,
        "REEF-GAL",
        score=90,
        inspector="Mia",
        inspected_on="2026-01-03",
    )
    housekeeping.record_inspection(
        store,
        ACTOR,
        "WC-MAIN",
        score=70,
        inspector="Mia",
        inspected_on="2026-01-03",
    )
    report = housekeeping.housekeeping_report(store, as_of="2026-01-10")
    assert report["zones"] == 2
    assert report["cleaning_hours"] == 2.0
    assert report["inspection_pass_percent"] == 50.0
    assert report["average_inspection_score"] == 80.0
    assert report["open_actions"] == 1
    assert report["cost_per_m2_cents"] == pytest.approx(2000 / 860, abs=0.01)
