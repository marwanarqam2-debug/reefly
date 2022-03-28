"""Visitors: tickets, memberships, admissions, groups, revenue."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import visitors
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seed_ticket(store: Store, code: str = "ADULT", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Adult day ticket",
        "category": "adult",
        "price": "25.00",
    }
    kwargs.update(overrides)
    return visitors.create_ticket_type(store, ACTOR, **kwargs)


def seed_plan(store: Store, code: str = "FAMILY", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Family",
        "price": "180.00",
        "duration_days": 365,
        "max_household": 5,
        "guest_passes": 4,
        "ticket_discount_percent": 20,
    }
    kwargs.update(overrides)
    return visitors.create_plan(store, ACTOR, **kwargs)


def seed_member(store: Store, code: str = "MEM-1", **overrides: object) -> dict:
    if not store.one("SELECT code FROM membership_plans WHERE code='FAMILY'"):
        seed_plan(store)
    kwargs: dict = {
        "code": code,
        "plan_code": "FAMILY",
        "name": "Ana Keeper",
        "email": f"{code.lower()}@example.org",
        "household_size": 3,
        "joined_on": "2026-01-01",
    }
    kwargs.update(overrides)
    return visitors.join_member(store, ACTOR, **kwargs)


def test_ticket_type_lifecycle_and_price_freeze() -> None:
    store = make_store()
    row = seed_ticket(store)
    assert row["price"] == "$25.00"
    with pytest.raises(ConflictError):
        seed_ticket(store)
    sale = visitors.sell_tickets(
        store, ACTOR, ticket_type_code="ADULT", quantity=2, sold_on="2026-06-01"
    )
    assert sale["total_cents"] == 5000
    visitors.update_ticket_price(store, ACTOR, "ADULT", price="30.00")
    assert visitors.sale_summary(store, int(sale["id"]))["total_cents"] == 5000
    assert visitors.ticket_type_summary(store, "ADULT")["sold_quantity"] == 2
    visitors.set_ticket_type_status(store, ACTOR, "ADULT", "retired")
    with pytest.raises(ConflictError) as exc:
        visitors.sell_tickets(store, ACTOR, ticket_type_code="ADULT")
    assert exc.value.code == "ticket_retired"
    with pytest.raises(ConflictError):
        visitors.set_ticket_type_status(store, ACTOR, "ADULT", "retired")
    assert visitors.list_ticket_types(store, status="retired")[0]["code"] == "ADULT"
    with pytest.raises(NotFoundError):
        visitors.get_ticket_type(store, "NOPE")


def test_member_join_rules() -> None:
    store = make_store()
    seed_plan(store)
    member = seed_member(store)
    assert member["expires_on"] == "2026-12-31"
    assert member["guest_passes_remaining"] == 4
    assert visitors.member_summary(store, "MEM-1", on="2027-06-01")["live"] is False
    assert visitors.member_summary(store, "MEM-1", on="2026-06-01")["live"]
    with pytest.raises(ConflictError) as exc:
        seed_member(store, code="MEM-2", household_size=6)
    assert exc.value.code == "household_too_large"
    with pytest.raises(ConflictError) as exc:
        seed_member(store, code="MEM-3", email="mem-1@example.org")
    assert exc.value.code == "duplicate_email"
    with pytest.raises(ValidationError):
        seed_member(store, code="MEM-4", email="not-an-email")
    visitors.set_plan_status(store, ACTOR, "FAMILY", "retired")
    with pytest.raises(ConflictError):
        seed_member(store, code="MEM-5")
    assert visitors.plan_summary(store, "FAMILY")["active_members"] == 1
    assert visitors.list_plans(store, status="retired")


def test_member_discount_and_guest_ticket() -> None:
    store = make_store()
    seed_ticket(store)
    seed_ticket(
        store,
        code="GUEST",
        name="Member guest",
        category="member-guest",
        price="10.00",
    )
    seed_member(store)
    sale = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        quantity=2,
        sold_on="2026-06-01",
        member_code="MEM-1",
    )
    assert sale["discount_percent"] == 20
    assert sale["total_cents"] == 4000
    with pytest.raises(ConflictError) as exc:
        visitors.sell_tickets(
            store, ACTOR, ticket_type_code="GUEST", sold_on="2026-06-01"
        )
    assert exc.value.code == "member_required"
    guest = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="GUEST",
        sold_on="2026-06-01",
        member_code="MEM-1",
    )
    assert guest["total_cents"] == 800
    with pytest.raises(ConflictError) as exc:
        visitors.sell_tickets(
            store,
            ACTOR,
            ticket_type_code="ADULT",
            sold_on="2027-06-01",
            member_code="MEM-1",
        )
    assert exc.value.code == "member_not_live"
    assert visitors.list_sales(store, member_code="MEM-1")


def test_ticket_admission_window_and_exhaustion() -> None:
    store = make_store()
    seed_exhibit(store)
    seed_ticket(store, valid_days=3)
    sale = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        quantity=3,
        sold_on="2026-06-01",
        valid_from="2026-06-10",
    )
    assert sale["valid_until"] == "2026-06-12"
    with pytest.raises(ConflictError):
        visitors.admit_ticket(
            store, ACTOR, int(sale["id"]), admitted_on_date="2026-06-09"
        )
    admitted = visitors.admit_ticket(
        store,
        ACTOR,
        int(sale["id"]),
        party_size=2,
        admitted_on_date="2026-06-10",
        exhibit_code="REEF",
    )
    assert admitted["remaining_quantity"] == 1
    assert admitted["sale_status"] == "partially-used"
    with pytest.raises(ConflictError) as exc:
        visitors.admit_ticket(
            store,
            ACTOR,
            int(sale["id"]),
            party_size=2,
            admitted_on_date="2026-06-11",
        )
    assert exc.value.code == "ticket_exhausted"
    done = visitors.admit_ticket(
        store, ACTOR, int(sale["id"]), admitted_on_date="2026-06-12"
    )
    assert done["sale_status"] == "used"
    assert visitors.admitted_on(store, "2026-06-10") == 2


def test_refund_policy() -> None:
    store = make_store()
    seed_ticket(store, valid_days=30)
    early = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        quantity=2,
        sold_on="2026-06-01",
        valid_from="2026-07-01",
    )
    refunded = visitors.refund_sale(
        store,
        ACTOR,
        int(early["id"]),
        refunded_on="2026-06-10",
        reason="plans changed",
    )
    assert refunded["refund_percent_applied"] == 100
    assert refunded["refund_cents"] == 5000
    with pytest.raises(ConflictError):
        visitors.refund_sale(
            store,
            ACTOR,
            int(early["id"]),
            refunded_on="2026-06-11",
            reason="again",
        )
    with pytest.raises(ConflictError):
        visitors.admit_ticket(
            store, ACTOR, int(early["id"]), admitted_on_date="2026-07-01"
        )
    late = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        sold_on="2026-06-01",
        valid_from="2026-06-05",
    )
    assert visitors.refund_percent(late, visitors.date(2026, 6, 1)) == 80
    during = visitors.refund_sale(
        store, ACTOR, int(late["id"]), refunded_on="2026-06-06", reason="ill"
    )
    assert during["refund_percent_applied"] == 50
    expired = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        sold_on="2026-06-01",
        valid_from="2026-06-02",
    )
    with pytest.raises(ConflictError) as exc:
        visitors.refund_sale(
            store,
            ACTOR,
            int(expired["id"]),
            refunded_on="2026-08-01",
            reason="too late",
        )
    assert exc.value.code == "refund_window_closed"


def test_member_admission_guest_passes_and_capacity() -> None:
    store = make_store()
    seed_exhibit(store)  # capacity 400
    seed_member(store)
    admitted = visitors.admit_member(
        store, ACTOR, "MEM-1", party_size=5, admitted_on_date="2026-06-01"
    )
    assert admitted["guest_passes_used"] == 2
    assert admitted["guest_passes_remaining"] == 2
    with pytest.raises(ConflictError) as exc:
        visitors.admit_member(
            store, ACTOR, "MEM-1", party_size=6, admitted_on_date="2026-06-02"
        )
    assert exc.value.code == "guest_passes_exhausted"
    with pytest.raises(ConflictError):
        visitors.admit_member(store, ACTOR, "MEM-1", admitted_on_date="2027-02-01")
    summary = visitors.admissions_summary(store, on="2026-06-01")
    assert summary["admitted"] == 5
    assert summary["by_kind"] == {"member": 5}
    assert summary["capacity"] == 400
    comp = visitors.admit_comp(
        store,
        ACTOR,
        party_size=2,
        admitted_on_date="2026-06-01",
        reason="press visit",
    )
    assert comp["kind"] == "comp"
    assert visitors.list_admissions(store, on="2026-06-01", kind="comp")


def test_capacity_exceeded() -> None:
    store = make_store()
    seed_exhibit(store)
    store.conn.execute("UPDATE exhibits SET visitor_capacity = 3 WHERE code = 'REEF'")
    seed_ticket(store)
    sale = visitors.sell_tickets(
        store, ACTOR, ticket_type_code="ADULT", quantity=5, sold_on="2026-06-01"
    )
    visitors.admit_ticket(
        store, ACTOR, int(sale["id"]), party_size=3, admitted_on_date="2026-06-01"
    )
    with pytest.raises(ConflictError) as exc:
        visitors.admit_ticket(
            store, ACTOR, int(sale["id"]), admitted_on_date="2026-06-01"
        )
    assert exc.value.code == "capacity_exceeded"


def test_member_renewal_lapse_and_status() -> None:
    store = make_store()
    seed_member(store)
    renewed = visitors.renew_member(store, ACTOR, "MEM-1", renewed_on="2026-06-01")
    assert renewed["expires_on"] == "2027-12-31"
    assert renewed["renewals"] == 1
    seed_member(store, code="MEM-9", joined_on="2024-01-01")
    lapsed = visitors.lapse_expired_members(store, ACTOR, on="2026-06-01")
    assert lapsed["lapsed"] == ["MEM-9"]
    revived = visitors.renew_member(store, ACTOR, "MEM-9", renewed_on="2026-06-02")
    assert revived["status"] == "active"
    assert revived["expires_on"] == "2027-06-01"
    with pytest.raises(ValidationError):
        visitors.set_member_status(store, ACTOR, "MEM-1", "suspended")
    visitors.set_member_status(store, ACTOR, "MEM-1", "suspended", reason="chargeback")
    with pytest.raises(ConflictError):
        visitors.renew_member(store, ACTOR, "MEM-1", renewed_on="2026-07-01")
    visitors.set_member_status(store, ACTOR, "MEM-1", "active")
    visitors.set_member_status(
        store, ACTOR, "MEM-1", "cancelled", reason="moved abroad"
    )
    with pytest.raises(ConflictError):
        visitors.set_member_status(store, ACTOR, "MEM-1", "active")
    expiring = visitors.list_members(store, expiring_within_days=400, on="2026-06-02")
    assert [m["code"] for m in expiring] == ["MEM-9"]


def seed_group(store: Store, code: str = "SCHOOL-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "organisation": "Riverside School",
        "visit_on": "2026-07-15",
        "adults": 4,
        "children": 26,
        "adult_price": "15.00",
        "child_price": "8.00",
        "contact_email": "trips@riverside.example",
    }
    kwargs.update(overrides)
    return visitors.create_group(store, ACTOR, **kwargs)


def test_group_booking_flow() -> None:
    store = make_store()
    seed_exhibit(store)
    group = seed_group(store)
    assert group["total_cents"] == 4 * 1500 + 26 * 800
    assert group["deposit_due_cents"] == round(group["total_cents"] * 0.2)
    with pytest.raises(ConflictError) as exc:
        visitors.set_group_status(store, ACTOR, "SCHOOL-1", "confirmed")
    assert exc.value.code == "deposit_short"
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-1", amount="100.00")
    confirmed = visitors.set_group_status(store, ACTOR, "SCHOOL-1", "confirmed")
    assert confirmed["status"] == "confirmed"
    with pytest.raises(ConflictError) as exc:
        visitors.set_group_status(
            store, ACTOR, "SCHOOL-1", "checked-in", on="2026-07-14"
        )
    assert exc.value.code == "wrong_day"
    checked = visitors.set_group_status(
        store,
        ACTOR,
        "SCHOOL-1",
        "checked-in",
        on="2026-07-15",
        actual_party_size=28,
    )
    assert checked["actual_party_size"] == 28
    assert visitors.admitted_on(store, "2026-07-15") == 28
    done = visitors.set_group_status(
        store, ACTOR, "SCHOOL-1", "completed", on="2026-07-15"
    )
    assert done["status"] == "completed"
    with pytest.raises(ConflictError):
        visitors.pay_group_deposit(store, ACTOR, "SCHOOL-1", amount="1.00")


def test_group_validation_and_cancellation_refunds() -> None:
    store = make_store()
    with pytest.raises(ValidationError):
        seed_group(store, adults=0, children=10)
    with pytest.raises(ValidationError):
        seed_group(store, contact_email="bad")
    seed_group(store)
    with pytest.raises(ConflictError):
        visitors.pay_group_deposit(store, ACTOR, "SCHOOL-1", amount="9999.00")
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-1", amount="100.00")
    cancelled = visitors.set_group_status(
        store,
        ACTOR,
        "SCHOOL-1",
        "cancelled",
        on="2026-06-01",
        reason="term dates moved",
    )
    assert cancelled["refund_applied_cents"] == 10000  # >=14 days: full
    seed_group(store, code="SCHOOL-2")
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-2", amount="100.00")
    half = visitors.set_group_status(
        store, ACTOR, "SCHOOL-2", "cancelled", on="2026-07-05"
    )
    assert half["refund_applied_cents"] == 5000  # 10 days: half
    seed_group(store, code="SCHOOL-3")
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-3", amount="100.00")
    visitors.set_group_status(store, ACTOR, "SCHOOL-3", "confirmed")
    with pytest.raises(ConflictError):
        visitors.set_group_status(store, ACTOR, "SCHOOL-3", "no-show", on="2026-07-15")
    noshow = visitors.set_group_status(
        store, ACTOR, "SCHOOL-3", "no-show", on="2026-07-16"
    )
    assert noshow["status"] == "no-show"
    assert visitors.list_groups(store, status="cancelled")


def test_group_capacity_guard() -> None:
    store = make_store()
    seed_exhibit(store)
    store.conn.execute("UPDATE exhibits SET visitor_capacity = 40 WHERE code = 'REEF'")
    seed_group(store)
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-1", amount="100.00")
    visitors.set_group_status(store, ACTOR, "SCHOOL-1", "confirmed")
    seed_group(store, code="SCHOOL-2", adults=2, children=18)
    visitors.pay_group_deposit(store, ACTOR, "SCHOOL-2", amount="50.00")
    with pytest.raises(ConflictError) as exc:
        visitors.set_group_status(store, ACTOR, "SCHOOL-2", "confirmed")
    assert exc.value.code == "capacity_exceeded"


def test_revenue_report() -> None:
    store = make_store()
    seed_ticket(store)
    seed_member(store)
    visitors.sell_tickets(
        store, ACTOR, ticket_type_code="ADULT", quantity=2, sold_on="2026-06-01"
    )
    sale = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        sold_on="2026-06-01",
        valid_from="2026-07-01",
    )
    visitors.refund_sale(
        store, ACTOR, int(sale["id"]), refunded_on="2026-06-02", reason="x"
    )
    seed_group(store)
    visitors.pay_group_deposit(
        store, ACTOR, "SCHOOL-1", amount="100.00", paid_on="2026-06-03"
    )
    report = visitors.revenue_report(
        store, date_from="2026-01-01", date_to="2026-12-31"
    )
    assert report["by_kind"]["membership"]["total_cents"] == 18000
    assert report["by_kind"]["ticket"]["total_cents"] == 7500
    assert report["by_kind"]["refund"]["total_cents"] == -2500
    assert report["by_kind"]["group-deposit"]["total_cents"] == 10000
    assert report["net_cents"] == 18000 + 7500 - 2500 + 10000
    june = visitors.revenue_report(store, date_from="2026-06-01", date_to="2026-06-30")
    assert "membership" not in june["by_kind"]
    assert visitors.list_payments(store, kind="ticket")
