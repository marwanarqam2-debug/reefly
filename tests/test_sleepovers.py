"""Sleepovers: viability, chaperones, refunds, safeguarding staff."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import keepers, sleepovers, volunteers
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store

NIGHT = "2026-03-14"


def seed_people(store: Store) -> None:
    seed_exhibit(store)
    keepers.create_keeper(
        store,
        ACTOR,
        code="ANA",
        name="Ana Keeper",
        hired_on="2024-01-01",
        first_aid_expires_on="2027-01-01",
    )
    keepers.create_keeper(
        store, ACTOR, code="BEN", name="Ben Keeper", hired_on="2024-01-01"
    )
    volunteers.create_volunteer(
        store, ACTOR, code="VOL", name="Val Volunteer", joined_on="2025-01-01"
    )
    volunteers.record_check(
        store, ACTOR, "VOL", kind="induction", completed_on="2025-01-10"
    )
    for kind in ("safeguarding", "background-check", "first-aid"):
        volunteers.record_check(
            store,
            ACTOR,
            "VOL",
            kind=kind,
            completed_on="2025-01-10",
            expires_on="2027-01-10",
        )
    volunteers.set_volunteer_status(store, ACTOR, "VOL", "active", on="2025-01-15")


def seed_night(store: Store, code: str = "SHARK", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "exhibit_code": "REEF",
        "night_date": NIGHT,
        "theme": "Shark Night",
        "capacity": 40,
        "min_guests": 20,
        "price": "60.00",
    }
    kwargs.update(overrides)
    return sleepovers.create_night(store, ACTOR, **kwargs)


def staff_night(store: Store, code: str = "SHARK") -> None:
    sleepovers.add_staff(store, ACTOR, night_code=code, role="lead", keeper_code="ANA")
    sleepovers.add_staff(
        store, ACTOR, night_code=code, role="first-aider", volunteer_code="VOL"
    )


def test_night_bounds_and_slot() -> None:
    store = make_store()
    seed_people(store)
    night = seed_night(store)
    assert night["status"] == "open"
    assert night["decision_deadline"] == "2026-02-21"
    assert night["balance_due_on"] == "2026-02-28"
    with pytest.raises(ConflictError) as exc:
        seed_night(store, code="SHARK-2")
    assert exc.value.code == "night_slot_taken"
    with pytest.raises(ValidationError) as exc:
        seed_night(store, code="BIG", night_date="2026-04-01", capacity=401)
    assert exc.value.code == "capacity_exceeds_exhibit"
    with pytest.raises(ValidationError) as exc:
        seed_night(store, code="ODD", night_date="2026-04-01", min_guests=41)
    assert exc.value.code == "min_exceeds_capacity"


def test_chaperone_ratio_and_minimum_age() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    with pytest.raises(ValidationError) as exc:
        sleepovers.book(
            store,
            ACTOR,
            night_code="SHARK",
            group_name="Scouts",
            adults=1,
            children=16,
            youngest_age=10,
            booked_on="2026-01-05",
        )
    assert exc.value.code == "chaperone_ratio"
    # Youngest under eight tightens the ratio to one per five.
    with pytest.raises(ValidationError) as exc:
        sleepovers.book(
            store,
            ACTOR,
            night_code="SHARK",
            group_name="Scouts",
            adults=2,
            children=11,
            youngest_age=7,
            booked_on="2026-01-05",
        )
    assert exc.value.code == "chaperone_ratio"
    with pytest.raises(ValidationError) as exc:
        sleepovers.book(
            store,
            ACTOR,
            night_code="SHARK",
            group_name="Toddlers",
            adults=4,
            children=4,
            youngest_age=5,
            booked_on="2026-01-05",
        )
    assert exc.value.code == "child_too_young"
    booking = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Scouts",
        adults=2,
        children=16,
        youngest_age=10,
        booked_on="2026-01-05",
    )
    assert booking["status"] == "booked"
    assert booking["total_cents"] == 18 * 6000
    assert booking["deposit_due_cents"] == 18 * 1500
    assert booking["required_chaperones"] == 2


def test_waitlist_promotion_whole_groups() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store, capacity=20, min_guests=10)
    first = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="First",
        adults=14,
        booked_on="2026-01-05",
    )
    big = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Big",
        adults=10,
        booked_on="2026-01-06",
    )
    small = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Small",
        adults=6,
        booked_on="2026-01-07",
    )
    assert big["status"] == "waitlisted"
    assert small["status"] == "booked"
    cancelled = sleepovers.cancel_booking(
        store, ACTOR, int(small["id"]), cancelled_on="2026-01-20"
    )
    # Six spots free; the group of ten still does not fit whole.
    assert cancelled["promoted_booking_ids"] == []
    cancelled = sleepovers.cancel_booking(
        store, ACTOR, int(first["id"]), cancelled_on="2026-01-21"
    )
    assert cancelled["promoted_booking_ids"] == [int(big["id"])]
    assert sleepovers.get_booking(store, int(big["id"]))["status"] == "booked"
    assert domain_violations(store) == []


def test_refund_tiers_by_notice() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    cases = [
        ("2026-02-01", 24000),  # 41 days: full
        ("2026-02-20", 18000),  # 22 days: deposit forfeited
        ("2026-03-04", 12000),  # 10 days: half
        ("2026-03-12", 0),  # 2 days: nothing
    ]
    for index, (cancelled_on, expected) in enumerate(cases):
        booking = sleepovers.book(
            store,
            ACTOR,
            night_code="SHARK",
            group_name=f"Group {index}",
            adults=4,
            booked_on="2026-01-05",
        )
        sleepovers.record_payment(store, ACTOR, int(booking["id"]), amount="240.00")
        cancelled = sleepovers.cancel_booking(
            store, ACTOR, int(booking["id"]), cancelled_on=cancelled_on
        )
        assert cancelled["refund_cents"] == expected
    assert domain_violations(store) == []


def test_payments_cannot_overpay() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    booking = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Pair",
        adults=2,
        booked_on="2026-01-05",
    )
    paid = sleepovers.record_payment(store, ACTOR, int(booking["id"]), amount="30.00")
    assert paid["balance_due_cents"] == 9000
    with pytest.raises(ValidationError) as exc:
        sleepovers.record_payment(store, ACTOR, int(booking["id"]), amount="90.01")
    assert exc.value.code == "overpayment"


def test_staffing_rules_and_safeguarding() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    with pytest.raises(ValidationError) as exc:
        sleepovers.add_staff(
            store, ACTOR, night_code="SHARK", role="lead", volunteer_code="VOL"
        )
    assert exc.value.code == "lead_must_be_keeper"
    with pytest.raises(ConflictError) as exc:
        # Ben has no first-aid certificate at all.
        sleepovers.add_staff(
            store, ACTOR, night_code="SHARK", role="first-aider", keeper_code="BEN"
        )
    assert exc.value.code == "first_aid_not_covered"
    staff_night(store)
    with pytest.raises(ConflictError) as exc:
        sleepovers.add_staff(
            store, ACTOR, night_code="SHARK", role="educator", keeper_code="ANA"
        )
    assert exc.value.code == "already_rostered"
    # A second night the same date cannot take the same lead.
    seed_exhibit(store, code="KELP")
    seed_night(store, code="KELP-NIGHT", exhibit_code="KELP")
    with pytest.raises(ConflictError) as exc:
        sleepovers.add_staff(
            store, ACTOR, night_code="KELP-NIGHT", role="lead", keeper_code="ANA"
        )
    assert exc.value.code == "staff_double_booked"


def test_volunteer_checks_must_cover_the_night() -> None:
    store = make_store()
    seed_people(store)
    volunteers.create_volunteer(
        store, ACTOR, code="LATE", name="Late Check", joined_on="2025-01-01"
    )
    volunteers.record_check(
        store, ACTOR, "LATE", kind="induction", completed_on="2025-01-10"
    )
    for kind in ("safeguarding", "background-check"):
        volunteers.record_check(
            store,
            ACTOR,
            "LATE",
            kind=kind,
            completed_on="2025-01-10",
            expires_on="2026-03-01",
        )
    volunteers.set_volunteer_status(store, ACTOR, "LATE", "active", on="2025-01-15")
    seed_night(store)
    with pytest.raises(ConflictError) as exc:
        # Checks expire 2026-03-01, before the 2026-03-14 night.
        sleepovers.add_staff(
            store,
            ACTOR,
            night_code="SHARK",
            role="educator",
            volunteer_code="LATE",
        )
    assert exc.value.code == "volunteer_not_eligible"
    assert "expired" in str(exc.value)


def test_confirm_needs_minimum_and_staffing() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Small",
        adults=10,
        booked_on="2026-01-05",
    )
    with pytest.raises(ConflictError) as exc:
        sleepovers.confirm_night(store, ACTOR, "SHARK", decided_on="2026-02-01")
    assert exc.value.code == "night_not_viable"
    assert "below the minimum" in str(exc.value)
    assert "no lead" in str(exc.value)
    sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="More",
        adults=12,
        booked_on="2026-01-06",
    )
    staff_night(store)
    night = sleepovers.confirm_night(store, ACTOR, "SHARK", decided_on="2026-02-10")
    assert night["status"] == "confirmed"
    assert night["booked_guests"] == 22
    assert domain_violations(store) == []


def test_cancel_night_refunds_everyone_in_full() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store, capacity=10, min_guests=5)
    booked = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="In",
        adults=8,
        booked_on="2026-01-05",
    )
    waiting = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Waiting",
        adults=5,
        booked_on="2026-01-06",
    )
    sleepovers.record_payment(store, ACTOR, int(booked["id"]), amount="480.00")
    sleepovers.record_payment(store, ACTOR, int(waiting["id"]), amount="75.00")
    night = sleepovers.cancel_night(
        store,
        ACTOR,
        "SHARK",
        reason="filtration failure",
        cancelled_on="2026-03-10",
    )
    assert night["status"] == "cancelled"
    assert night["bookings_refunded"] == 2
    assert sleepovers.get_booking(store, int(booked["id"]))["refund_cents"] == 48000
    assert sleepovers.get_booking(store, int(waiting["id"]))["refund_cents"] == 7500
    assert domain_violations(store) == []


def test_check_in_and_completion() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    arriving = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Arriving",
        adults=15,
        booked_on="2026-01-05",
    )
    absent = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Absent",
        adults=10,
        booked_on="2026-01-05",
    )
    staff_night(store)
    sleepovers.confirm_night(store, ACTOR, "SHARK", decided_on="2026-02-10")
    with pytest.raises(ConflictError) as exc:
        sleepovers.check_in(store, ACTOR, int(arriving["id"]), checked_in_on=NIGHT)
    assert exc.value.code == "balance_outstanding"
    sleepovers.record_payment(store, ACTOR, int(arriving["id"]), amount="900.00")
    checked = sleepovers.check_in(
        store, ACTOR, int(arriving["id"]), checked_in_on=NIGHT
    )
    assert checked["status"] == "checked-in"
    night = sleepovers.complete_night(store, ACTOR, "SHARK", completed_on="2026-03-15")
    assert night["status"] == "completed"
    assert night["no_shows"] == 1
    assert sleepovers.get_booking(store, int(absent["id"]))["status"] == "no-show"
    report = sleepovers.sleepover_report(store, as_of="2026-03-16")
    assert report["checked_in_guests"] == 15
    assert report["completed_occupancy_percent"] == 37.5
    assert report["no_show_percent"] == 50.0
    assert domain_violations(store) == []


def test_due_surfaces_decisions_balances_and_staffing() -> None:
    store = make_store()
    seed_people(store)
    seed_night(store)
    booking = sleepovers.book(
        store,
        ACTOR,
        night_code="SHARK",
        group_name="Slow Payers",
        adults=10,
        booked_on="2026-01-05",
    )
    due = sleepovers.sleepover_due(store, as_of="2026-03-05")
    assert [n["code"] for n in due["decision_overdue"]] == ["SHARK"]
    assert due["decision_overdue"][0]["shortfall"] == 10
    assert [b["id"] for b in due["deposits_overdue"]] == [int(booking["id"])]
    assert [b["id"] for b in due["balances_overdue"]] == [int(booking["id"])]
    assert [n["code"] for n in due["understaffed_soon"]] == ["SHARK"]
    problems = due["understaffed_soon"][0]["staffing_problems"]
    assert any("no lead" in problem for problem in problems)
    sleepovers.record_payment(store, ACTOR, int(booking["id"]), amount="600.00")
    staff_night(store)
    due = sleepovers.sleepover_due(store, as_of="2026-03-05")
    assert due["deposits_overdue"] == []
    assert due["balances_overdue"] == []
    assert due["understaffed_soon"] == []
