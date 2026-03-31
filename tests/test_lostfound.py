"""Lost property: custody, scored matching, proof and disposition."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import keepers, lostfound
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seed_phone(store: Store) -> dict:
    seed_exhibit(store)
    return lostfound.log_found(
        store,
        ACTOR,
        code="LP-1",
        category="electronics",
        description="smartphone with cracked screen",
        distinguishing_detail="photo of a red panda on the lock screen",
        found_on="2026-01-10",
        found_location="reef gallery bench",
        exhibit_code="REEF",
        found_by="ana",
        storage_location="safe",
        estimated_value="300.00",
    )


def test_found_custody_rules() -> None:
    store = make_store()
    item = seed_phone(store)
    assert item["valuable"] == 1
    assert item["retention_until"] == "2026-04-10"
    with pytest.raises(ValidationError) as exc:
        lostfound.log_found(
            store,
            ACTOR,
            code="LP-2",
            category="jewellery",
            description="gold brooch",
            storage_location="umbrella bin",
        )
    assert exc.value.code == "safe_storage_required"
    with pytest.raises(ValidationError) as exc:
        lostfound.log_found(
            store,
            ACTOR,
            code="LP-2",
            category="cash",
            description="banknotes",
            storage_location="safe",
        )
    assert exc.value.code == "cash_amount_required"
    umbrella = lostfound.log_found(
        store,
        ACTOR,
        code="LP-3",
        category="other",
        description="umbrella with wooden handle",
        found_on="2026-01-10",
    )
    assert umbrella["valuable"] == 0
    assert umbrella["retention_until"] == "2026-03-11"


def test_matching_scores_and_link_guards() -> None:
    store = make_store()
    seed_phone(store)
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-9",
        category="electronics",
        description="tablet in blue case",
        found_on="2026-01-09",
        storage_location="safe",
    )
    report = lostfound.report_lost(
        store,
        ACTOR,
        code="LR-1",
        category="electronics",
        description="smartphone cracked screen",
        reporter_name="Sam Visitor",
        lost_on="2026-01-10",
        exhibit_code="REEF",
    )
    matches = report["suggested_matches"]
    assert [m["item_code"] for m in matches] == ["LP-1"]
    assert matches[0]["score"] >= 40
    # The tablet was found before the loss: not suggested, not linkable.
    assert all(m["item_code"] != "LP-9" for m in matches)
    with pytest.raises(ValidationError) as exc:
        lostfound.link_match(store, ACTOR, "LR-1", item_code="LP-9")
    assert exc.value.code == "found_before_lost"
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-10",
        category="clothing",
        description="red scarf",
        found_on="2026-01-10",
    )
    with pytest.raises(ValidationError) as exc:
        lostfound.link_match(store, ACTOR, "LR-1", item_code="LP-10")
    assert exc.value.code == "category_mismatch"
    linked = lostfound.link_match(store, ACTOR, "LR-1", item_code="LP-1")
    assert linked["status"] == "matched"


def test_claim_needs_the_withheld_detail() -> None:
    store = make_store()
    seed_phone(store)
    refused = lostfound.claim_item(
        store,
        ACTOR,
        "LP-1",
        claimant_name="Guesser",
        stated_detail="it is a phone",
        claimed_on="2026-01-12",
    )
    assert refused["outcome"] == "refused"
    assert refused["item_status"] == "stored"
    released = lostfound.claim_item(
        store,
        ACTOR,
        "LP-1",
        claimant_name="Sam Visitor",
        stated_detail="lock screen shows a photo of a red panda",
        claimed_on="2026-01-13",
    )
    assert released["outcome"] == "released"
    assert lostfound.get_item(store, "LP-1")["status"] == "claimed"
    with pytest.raises(ConflictError):
        lostfound.claim_item(
            store,
            ACTOR,
            "LP-1",
            claimant_name="Late",
            stated_detail="red panda",
        )


def test_cash_claim_needs_exact_amount() -> None:
    store = make_store()
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-CASH",
        category="cash",
        description="folded banknotes",
        found_on="2026-01-10",
        storage_location="safe",
        estimated_value="47.50",
    )
    wrong = lostfound.claim_item(
        store,
        ACTOR,
        "LP-CASH",
        claimant_name="Guesser",
        stated_amount="50.00",
        claimed_on="2026-01-11",
    )
    assert wrong["outcome"] == "refused"
    right = lostfound.claim_item(
        store,
        ACTOR,
        "LP-CASH",
        claimant_name="Owner",
        stated_amount="47.50",
        claimed_on="2026-01-11",
    )
    assert right["outcome"] == "released"
    assert right["proof_kind"] == "amount"


def test_documents_release_on_id_and_return_to_issuer() -> None:
    store = make_store()
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-PASS",
        category="documents",
        description="passport",
        distinguishing_detail="issued in Lyon",
        found_on="2026-01-10",
        storage_location="safe",
    )
    with pytest.raises(ConflictError) as exc:
        lostfound.dispose_item(
            store,
            ACTOR,
            "LP-PASS",
            disposition="destroyed",
            disposed_on="2026-01-20",
            witness="ana",
        )
    assert exc.value.code == "retention_not_expired"
    with pytest.raises(ValidationError):
        lostfound.dispose_item(
            store,
            ACTOR,
            "LP-PASS",
            disposition="disposed",
            disposed_on="2026-03-01",
            witness="ana",
        )
    done = lostfound.dispose_item(
        store,
        ACTOR,
        "LP-PASS",
        disposition="returned-to-issuer",
        disposed_on="2026-03-01",
        witness="ana",
    )
    assert done["status"] == "returned-to-issuer"


def test_repeated_refusals_lock_the_item() -> None:
    store = make_store()
    seed_phone(store)
    keepers.create_keeper(
        store,
        ACTOR,
        code="MAX",
        name="Max Manager",
        role="manager",
        hired_on="2024-01-01",
    )
    for name in ("One", "Two", "Three"):
        lostfound.claim_item(
            store,
            ACTOR,
            "LP-1",
            claimant_name=name,
            stated_detail="guess",
            claimed_on="2026-01-12",
        )
    item = lostfound.get_item(store, "LP-1")
    assert item["claim_locked"] is True
    # Even the right detail no longer releases without a senior.
    refused = lostfound.claim_item(
        store,
        ACTOR,
        "LP-1",
        claimant_name="Sam",
        stated_detail="photo of a red panda on the lock screen",
        claimed_on="2026-01-13",
    )
    assert refused["outcome"] == "refused"
    assert refused["proof_kind"] == "locked"
    released = lostfound.claim_item(
        store,
        ACTOR,
        "LP-1",
        claimant_name="Sam",
        stated_detail="photo of a red panda on the lock screen",
        claimed_on="2026-01-13",
        approved_by="MAX",
    )
    assert released["outcome"] == "released"


def test_disposition_routes_and_witness() -> None:
    store = make_store()
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-MED",
        category="medication",
        description="inhaler",
        found_on="2026-01-10",
        storage_location="safe",
    )
    with pytest.raises(ValidationError):
        lostfound.dispose_item(
            store,
            ACTOR,
            "LP-MED",
            disposition="donated",
            disposed_on="2026-02-01",
            witness="ana",
        )
    # Medication may be destroyed early on hygiene grounds.
    done = lostfound.dispose_item(
        store,
        ACTOR,
        "LP-MED",
        disposition="destroyed",
        disposed_on="2026-01-12",
        witness="ana",
    )
    assert done["status"] == "destroyed"
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-CASH",
        category="cash",
        description="banknotes",
        found_on="2026-01-10",
        storage_location="safe",
        estimated_value="20.00",
    )
    with pytest.raises(ValidationError) as exc:
        lostfound.dispose_item(
            store,
            ACTOR,
            "LP-CASH",
            disposition="donated",
            disposed_on="2026-06-01",
        )
    assert exc.value.code == "witness_required"
    donated = lostfound.dispose_item(
        store,
        ACTOR,
        "LP-CASH",
        disposition="donated",
        disposed_on="2026-06-01",
        witness="ana",
    )
    assert donated["status"] == "donated"


def test_due_and_report() -> None:
    store = make_store()
    seed_phone(store)
    lostfound.log_found(
        store,
        ACTOR,
        code="LP-UMB",
        category="other",
        description="umbrella",
        found_on="2026-01-01",
    )
    lostfound.report_lost(
        store,
        ACTOR,
        code="LR-OLD",
        category="keys",
        description="house keys",
        reporter_name="Jo",
        lost_on="2025-12-01",
    )
    due = lostfound.lostfound_due(store, as_of="2026-03-05")
    assert [i["code"] for i in due["retention_expired"]] == ["LP-UMB"]
    assert [r["code"] for r in due["stale_open_reports"]] == ["LR-OLD"]
    assert [i["code"] for i in due["valuables_stored"]] == ["LP-1"]
    lostfound.claim_item(
        store,
        ACTOR,
        "LP-1",
        claimant_name="Sam",
        stated_detail="photo of a red panda on the lock screen",
        claimed_on="2026-01-15",
    )
    report = lostfound.lostfound_report(store, as_of="2026-03-05")
    assert report["items_by_status"]["claimed"] == 1
    assert report["reunited_percent"] == 100.0
    assert report["median_days_to_claim"] == 5
    assert report["stored_value_cents"] == 0
