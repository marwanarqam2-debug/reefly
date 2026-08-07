"""Gift cards: ledger, kind rules, expiry, breakage, replacement."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import giftcards, sleepovers
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def issue(store: Store, code: str = "GC-1", **overrides: object) -> dict:
    kwargs: dict = {"code": code, "amount": "100.00", "issued_on": "2026-01-05"}
    kwargs.update(overrides)
    return giftcards.issue_card(store, ACTOR, **kwargs)


def test_issue_bounds_by_kind() -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        issue(store, amount="4.99")
    assert exc.value.code == "amount_too_small"
    with pytest.raises(ValidationError) as exc:
        issue(store, amount="500.01")
    assert exc.value.code == "amount_too_large"
    with pytest.raises(ValidationError) as exc:
        issue(store, kind="promotional", amount="100.01")
    assert exc.value.code == "amount_too_large"
    with pytest.raises(ValidationError) as exc:
        issue(store, kind="compensation", amount="40.00")
    assert exc.value.code == "reference_required"
    card = issue(store, purchaser_email="buyer@example.org")
    assert card["balance_cents"] == 10000
    assert card["expires_on"] == "2031-01-05"
    promo = issue(store, code="GC-P", kind="promotional", amount="25.00")
    assert promo["expires_on"] == "2026-04-05"
    with pytest.raises(ValidationError):
        issue(
            store,
            code="GC-LONG",
            kind="promotional",
            amount="25.00",
            validity_months=24,
        )


def test_ledger_tracks_every_cent() -> None:
    store = make_store()
    issue(store)
    giftcards.redeem_card(
        store,
        ACTOR,
        "GC-1",
        amount="30.00",
        context="retail",
        reference="till 4",
        on="2026-01-20",
    )
    card = giftcards.reload_card(store, ACTOR, "GC-1", amount="50.00", on="2026-01-21")
    assert card["balance_cents"] == 12000
    assert card["redeemed_cents"] == 3000
    txns = giftcards.list_transactions(store, "GC-1")
    assert [t["balance_after_cents"] for t in txns] == [10000, 7000, 12000]
    with pytest.raises(ValidationError) as exc:
        giftcards.redeem_card(store, ACTOR, "GC-1", amount="120.01", on="2026-01-22")
    assert exc.value.code == "insufficient_balance"
    spent = giftcards.redeem_card(
        store, ACTOR, "GC-1", amount="120.00", on="2026-01-22"
    )
    assert spent["status"] == "exhausted"
    revived = giftcards.reload_card(
        store, ACTOR, "GC-1", amount="10.00", on="2026-01-23"
    )
    assert revived["status"] == "active"
    assert domain_violations(store) == []


def test_promotional_money_cannot_be_laundered() -> None:
    store = make_store()
    issue(
        store, kind="promotional", amount="25.00", purchaser_email="buyer@example.org"
    )
    with pytest.raises(ConflictError) as exc:
        giftcards.reload_card(store, ACTOR, "GC-1", amount="10.00", on="2026-01-20")
    assert exc.value.code == "card_not_reloadable"
    with pytest.raises(ConflictError) as exc:
        giftcards.refund_to_purchaser(store, ACTOR, "GC-1", on="2026-01-20")
    assert exc.value.code == "card_not_refundable"


def test_refund_only_for_untouched_cards() -> None:
    store = make_store()
    issue(store, purchaser_email="buyer@example.org")
    giftcards.redeem_card(store, ACTOR, "GC-1", amount="1.00", on="2026-01-20")
    with pytest.raises(ConflictError) as exc:
        giftcards.refund_to_purchaser(store, ACTOR, "GC-1", on="2026-01-21")
    assert exc.value.code == "card_partly_spent"
    issue(store, code="GC-2", purchaser_email="buyer@example.org")
    refunded = giftcards.refund_to_purchaser(store, ACTOR, "GC-2", on="2026-01-21")
    assert refunded["status"] == "cancelled"
    assert refunded["refunded_cents"] == 10000
    assert refunded["balance_cents"] == 0
    assert domain_violations(store) == []


def test_return_credit_capped_at_spend() -> None:
    store = make_store()
    issue(store)
    giftcards.redeem_card(
        store, ACTOR, "GC-1", amount="40.00", context="retail", on="2026-01-20"
    )
    with pytest.raises(ValidationError) as exc:
        giftcards.return_credit(store, ACTOR, "GC-1", amount="40.01", on="2026-01-25")
    assert exc.value.code == "credit_exceeds_spend"
    card = giftcards.return_credit(
        store,
        ACTOR,
        "GC-1",
        amount="15.00",
        reference="returned plush",
        on="2026-01-25",
    )
    assert card["balance_cents"] == 7500
    assert domain_violations(store) == []


def test_freeze_needs_second_person_to_lift() -> None:
    store = make_store()
    issue(store)
    frozen = giftcards.freeze_card(
        store, ACTOR, "GC-1", reason="reported lost", on="2026-02-01"
    )
    assert frozen["status"] == "frozen"
    with pytest.raises(ConflictError) as exc:
        giftcards.redeem_card(store, ACTOR, "GC-1", amount="5.00", on="2026-02-02")
    assert exc.value.code == "card_not_active"
    with pytest.raises(ValidationError) as exc:
        giftcards.unfreeze_card(store, ACTOR, "GC-1")
    assert exc.value.code == "same_person"
    lifted = giftcards.unfreeze_card(store, "manager-mia", "GC-1")
    assert lifted["status"] == "active"
    assert lifted["frozen_by"] is None


def test_replace_moves_balance_and_kills_old_code() -> None:
    store = make_store()
    issue(store)
    giftcards.redeem_card(store, ACTOR, "GC-1", amount="25.00", on="2026-01-20")
    giftcards.freeze_card(store, ACTOR, "GC-1", reason="lost", on="2026-02-01")
    successor = giftcards.replace_card(
        store, ACTOR, "GC-1", new_code="GC-9", on="2026-02-03"
    )
    assert successor["balance_cents"] == 7500
    assert successor["replaces_code"] == "GC-1"
    old = giftcards.get_card(store, "GC-1")
    assert old["status"] == "replaced"
    assert old["balance_cents"] == 0
    with pytest.raises(ConflictError):
        giftcards.redeem_card(store, ACTOR, "GC-1", amount="1.00", on="2026-02-04")
    assert domain_violations(store) == []


def test_expiry_sweep_breakage_and_grace() -> None:
    store = make_store()
    issue(store, kind="promotional", amount="25.00")
    with pytest.raises(ConflictError) as exc:
        giftcards.redeem_card(store, ACTOR, "GC-1", amount="5.00", on="2026-04-06")
    assert exc.value.code == "card_expired"
    due = giftcards.gift_card_due(store, as_of="2026-04-06")
    assert [c["code"] for c in due["expired_unswept"]] == ["GC-1"]
    swept = giftcards.expire_cards(store, ACTOR, as_of="2026-04-06")
    assert swept["expired_cards"] == ["GC-1"]
    assert swept["breakage_cents"] == 2500
    card = giftcards.get_card(store, "GC-1")
    assert card["status"] == "expired"
    assert card["balance_cents"] == 0
    restored = giftcards.reactivate_card(store, ACTOR, "GC-1", on="2026-05-01")
    assert restored["status"] == "active"
    assert restored["balance_cents"] == 2500
    report = giftcards.gift_card_report(store, as_of="2026-05-02")
    assert report["breakage_cents"] == 0
    assert report["liability_cents"] == 2500
    # Sweep again past the new expiry; grace eventually closes.
    giftcards.expire_cards(store, ACTOR, as_of="2026-08-01")
    with pytest.raises(ConflictError) as exc:
        giftcards.reactivate_card(store, ACTOR, "GC-1", on="2026-12-01")
    assert exc.value.code == "grace_closed"
    assert domain_violations(store) == []


def test_redeem_settles_sleepover_balance() -> None:
    store = make_store()
    seed_exhibit(store)
    sleepovers.create_night(
        store,
        ACTOR,
        code="SHARK",
        exhibit_code="REEF",
        night_date="2026-03-14",
        capacity=40,
        min_guests=5,
        price="60.00",
    )
    booking = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Pair",
        adults=2,
        booked_on="2026-01-05",
    )
    issue(store, amount="200.00")
    result = giftcards.redeem_for_sleepover(
        store, ACTOR, "GC-1", booking_id=int(booking["id"]), on="2026-01-20"
    )
    # Capped at the $120 the booking owes, not the $200 balance.
    assert result["redeemed_for_sleepover_cents"] == 12000
    assert result["balance_cents"] == 8000
    assert result["sleepover_balance_due_cents"] == 0
    with pytest.raises(ConflictError) as exc:
        giftcards.redeem_for_sleepover(
            store,
            ACTOR,
            "GC-1",
            booking_id=int(booking["id"]),
            on="2026-01-21",
        )
    assert exc.value.code == "nothing_owed"
    assert domain_violations(store) == []


def test_report_liability_and_redemption() -> None:
    store = make_store()
    issue(store, purchaser_email="buyer@example.org")
    issue(store, code="GC-P", kind="promotional", amount="25.00")
    giftcards.redeem_card(
        store, ACTOR, "GC-1", amount="40.00", context="tickets", on="2026-02-04"
    )
    report = giftcards.gift_card_report(store, as_of="2026-02-10")
    assert report["liability_cents"] == 8500
    assert report["liability_by_kind_cents"]["promotional"] == 2500
    assert report["redeemed_cents"] == 4000
    assert report["redemption_percent"] == 32.0
    assert report["average_days_to_first_spend"] == 30.0
    due = giftcards.gift_card_due(store, as_of="2026-03-20")
    assert [c["code"] for c in due["expiring_soon"]] == ["GC-P"]
    assert due["expiring_soon_cents"] == 2500
