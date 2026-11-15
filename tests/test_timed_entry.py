"""Timed entry: slot capacity, member reserve, waitlists, check-in."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import cli, exhibits, groups, timed_entry, visitors
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-07-10"


def seeded(capacity=400):
    store = make_store()
    seed_exhibit(store)
    if capacity != 400:
        store.conn.execute(
            "UPDATE exhibits SET visitor_capacity = ? WHERE code = 'REEF'",
            (capacity,),
        )
    visitors.create_ticket_type(
        store,
        ACTOR,
        code="ADULT",
        name="Adult",
        category="adult",
        price="25.00",
        valid_days=30,
    )
    visitors.create_plan(
        store,
        ACTOR,
        code="FAMILY",
        name="Family",
        price="180.00",
        duration_days=365,
        max_household=5,
        guest_passes=4,
    )
    visitors.join_member(
        store,
        ACTOR,
        code="MEM-1",
        plan_code="FAMILY",
        name="Ana",
        email="ana@example.org",
        household_size=3,
        joined_on="2023-01-01",
    )
    return store


def make_slot(store, code="SLOT-10", capacity=10, **overrides):
    kwargs = {
        "code": code,
        "slot_date": DAY,
        "start_time": "10:00",
        "end_time": "11:00",
        "capacity": capacity,
        "exhibit_code": "REEF",
    }
    kwargs.update(overrides)
    return timed_entry.create_slot(store, ACTOR, **kwargs)


def sale(store, quantity=4, valid_from="2023-07-01"):
    return visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        quantity=quantity,
        sold_on="2023-07-01",
        valid_from=valid_from,
    )


def test_slot_overlap_cannot_oversell_the_space():
    store = seeded(capacity=50)
    make_slot(store, capacity=40)
    with pytest.raises(ConflictError) as exc:
        make_slot(
            store, code="SLOT-1030", capacity=20, start_time="10:30", end_time="11:30"
        )
    assert exc.value.code == "slot_capacity_exceeded"
    # Abutting slots do not overlap; a small overlapping one fits.
    make_slot(store, code="SLOT-11", capacity=50, start_time="11:00", end_time="12:00")
    make_slot(
        store, code="SLOT-1030", capacity=10, start_time="10:30", end_time="11:00"
    )
    with pytest.raises(ConflictError):
        make_slot(
            store, code="SLOT-BIG", capacity=51, start_time="13:00", end_time="14:00"
        )
    with pytest.raises(ValidationError):
        make_slot(store, code="SLOT-BAD", start_time="12:00", end_time="12:00")
    slots = timed_entry.list_slots(store, slot_date=DAY)
    assert [s["code"] for s in slots] == ["SLOT-10", "SLOT-1030", "SLOT-11"]
    assert slots[0]["start_time"] == "10:00"


def test_generate_slots_is_atomic_and_overlap_aware():
    store = seeded(capacity=100)
    slots = timed_entry.generate_slots(
        store,
        ACTOR,
        code_prefix="SAT",
        slot_date=DAY,
        first_start="09:00",
        last_start="12:00",
        interval_minutes=60,
        duration_minutes=60,
        capacity=80,
        exhibit_code="REEF",
        member_reserve_percent=25,
    )
    assert [s["code"] for s in slots] == [
        "SAT-0900",
        "SAT-1000",
        "SAT-1100",
        "SAT-1200",
    ]
    assert slots[0]["member_reserve_seats"] == 20
    with pytest.raises(ConflictError):
        timed_entry.generate_slots(
            store,
            ACTOR,
            code_prefix="SAT",
            slot_date=DAY,
            first_start="09:00",
            last_start="10:00",
            interval_minutes=60,
            duration_minutes=60,
            capacity=10,
            exhibit_code="REEF",
        )
    # Overlapping generation that would oversell creates nothing.
    with pytest.raises(ConflictError):
        timed_entry.generate_slots(
            store,
            ACTOR,
            code_prefix="SUN",
            slot_date="2023-07-11",
            first_start="09:00",
            last_start="10:00",
            interval_minutes=30,
            duration_minutes=60,
            capacity=60,
            exhibit_code="REEF",
        )
    assert timed_entry.list_slots(store, slot_date="2023-07-11") == []


def test_member_reserve_protects_member_places():
    store = seeded()
    make_slot(store, capacity=10, member_reserve_percent=40)
    ticket = sale(store, quantity=10)
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-T1",
        slot_code="SLOT-10",
        kind="ticket",
        party_size=6,
        sale_id=ticket["id"],
        reserved_on="2023-07-09",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-T2",
            slot_code="SLOT-10",
            kind="ticket",
            party_size=1,
            sale_id=ticket["id"],
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "slot_full"
    member = timed_entry.reserve(
        store,
        ACTOR,
        code="RES-M1",
        slot_code="SLOT-10",
        kind="member",
        party_size=4,
        member_code="MEM-1",
        reserved_on="2023-07-09",
    )
    assert member["status"] == "reserved"
    slot = timed_entry.get_slot(store, "SLOT-10")
    assert slot["reserved_party"] == 10
    assert slot["places_left"] == 0
    assert slot["utilisation_percent"] == 100.0


def test_reservation_references_are_checked():
    store = seeded()
    make_slot(store)
    ticket = sale(store, quantity=2)
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-1",
            slot_code="SLOT-10",
            kind="ticket",
            party_size=3,
            sale_id=ticket["id"],
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "ticket_exhausted"
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-1",
        slot_code="SLOT-10",
        kind="ticket",
        party_size=2,
        sale_id=ticket["id"],
        reserved_on="2023-07-09",
    )
    # The same admissions cannot be promised twice.
    make_slot(store, code="SLOT-11", start_time="11:00", end_time="12:00")
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-2",
            slot_code="SLOT-11",
            kind="ticket",
            party_size=1,
            sale_id=ticket["id"],
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "ticket_exhausted"
    expired = visitors.sell_tickets(
        store,
        ACTOR,
        ticket_type_code="ADULT",
        quantity=1,
        sold_on="2023-05-01",
        valid_from="2023-05-01",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-3",
            slot_code="SLOT-10",
            kind="ticket",
            party_size=1,
            sale_id=expired["id"],
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "ticket_not_valid_on"
    # Member party beyond household + guest passes is refused, and
    # passes promised to one slot are not available to another.
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-M",
            slot_code="SLOT-10",
            kind="member",
            party_size=8,
            member_code="MEM-1",
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "guest_passes_exhausted"
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-M",
        slot_code="SLOT-10",
        kind="member",
        party_size=6,
        member_code="MEM-1",
        reserved_on="2023-07-09",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-M2",
            slot_code="SLOT-11",
            kind="member",
            party_size=5,
            member_code="MEM-1",
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "guest_passes_exhausted"
    with pytest.raises(ValidationError):
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-C",
            slot_code="SLOT-10",
            kind="comp",
            party_size=1,
            reserved_on="2023-07-09",
        )
    with pytest.raises(ValidationError):
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-PAST",
            slot_code="SLOT-10",
            kind="walkup",
            party_size=1,
            reserved_on="2023-07-11",
        )


def test_group_reservation_and_check_in():
    store = seeded()
    make_slot(store, capacity=30)
    groups.create_group(
        store,
        ACTOR,
        code="SCHOOL-1",
        organisation="Riverside School",
        visit_on=DAY,
        adults=2,
        children=10,
        adult_price="10.00",
        child_price="5.00",
        exhibit_code="REEF",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-G",
            slot_code="SLOT-10",
            kind="group",
            party_size=12,
            group_code="SCHOOL-1",
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "group_not_confirmed"
    groups.pay_group_deposit(
        store, ACTOR, "SCHOOL-1", amount="14.00", paid_on="2023-07-01"
    )
    groups.set_group_status(store, ACTOR, "SCHOOL-1", "confirmed", on="2023-07-01")
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-G",
        slot_code="SLOT-10",
        kind="group",
        party_size=12,
        group_code="SCHOOL-1",
        reserved_on="2023-07-09",
    )
    with pytest.raises(ConflictError):
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-G2",
            slot_code="SLOT-10",
            kind="group",
            party_size=1,
            group_code="SCHOOL-1",
            reserved_on="2023-07-09",
        )
    checked = timed_entry.check_in(
        store, ACTOR, "RES-G", on=DAY, at_time="10:05", party_size=11
    )
    assert checked["status"] == "checked-in"
    assert checked["admission_id"]
    group = groups.get_group(store, "SCHOOL-1")
    assert group["status"] == "checked-in"
    assert group["actual_party_size"] == 11
    admissions = visitors.list_admissions(store, on=DAY, kind="group")
    assert admissions[0]["party_size"] == 11


def test_check_in_redeems_tickets_and_burns_guest_passes():
    store = seeded()
    make_slot(store, capacity=20)
    ticket = sale(store, quantity=4)
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-T",
        slot_code="SLOT-10",
        kind="ticket",
        party_size=3,
        sale_id=ticket["id"],
        reserved_on="2023-07-09",
    )
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-M",
        slot_code="SLOT-10",
        kind="member",
        party_size=5,
        member_code="MEM-1",
        reserved_on="2023-07-09",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.check_in(store, ACTOR, "RES-T", on="2023-07-11")
    assert exc.value.code == "wrong_day"
    with pytest.raises(ConflictError) as exc:
        timed_entry.check_in(store, ACTOR, "RES-T", on=DAY, at_time="08:00")
    assert exc.value.code == "outside_checkin_window"
    with pytest.raises(ConflictError) as exc:
        timed_entry.check_in(store, ACTOR, "RES-T", on=DAY, party_size=4)
    assert exc.value.code == "party_too_large"
    timed_entry.check_in(store, ACTOR, "RES-T", on=DAY, at_time="09:45")
    summary = visitors.sale_summary(store, ticket["id"])
    assert summary["redeemed_quantity"] == 3
    assert summary["status"] == "partially-used"
    checked = timed_entry.check_in(store, ACTOR, "RES-M", on=DAY, at_time="10:30")
    assert checked["guest_passes_used"] == 2
    member = visitors.get_member(store, "MEM-1")
    assert member["guest_passes_remaining"] == 2
    with pytest.raises(ConflictError):
        timed_entry.check_in(store, ACTOR, "RES-M", on=DAY)


def test_waitlist_promotion_on_cancel():
    store = seeded()
    make_slot(store, capacity=5, member_reserve_percent=20)
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-A",
        slot_code="SLOT-10",
        kind="walkup",
        party_size=4,
        reserved_on="2023-07-09",
    )
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-M0",
        slot_code="SLOT-10",
        kind="member",
        party_size=1,
        member_code="MEM-1",
        reserved_on="2023-07-09",
    )
    waiting = timed_entry.reserve(
        store,
        ACTOR,
        code="RES-W1",
        slot_code="SLOT-10",
        kind="walkup",
        party_size=3,
        waitlist=True,
        reserved_on="2023-07-09",
    )
    assert waiting["status"] == "waitlisted"
    assert waiting["waitlist_position"] == 1
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-W2",
        slot_code="SLOT-10",
        kind="member",
        party_size=1,
        member_code="MEM-1",
        waitlist=True,
        reserved_on="2023-07-09",
    )
    with pytest.raises(ConflictError) as exc:
        timed_entry.check_in(store, ACTOR, "RES-W1", on=DAY)
    assert exc.value.code == "reservation_waitlisted"
    cancelled = timed_entry.cancel_reservation(
        store, ACTOR, "RES-A", reason="changed plans", on="2023-07-09"
    )
    # Both waitlisted parties fit once the four places free up; the
    # walk-up party takes general places, the member the reserve.
    assert cancelled["promoted"] == ["RES-W1", "RES-W2"]
    assert timed_entry.get_reservation(store, "RES-W1")["status"] == "reserved"
    slot = timed_entry.get_slot(store, "SLOT-10")
    assert slot["reserved_party"] == 5
    with pytest.raises(ConflictError):
        timed_entry.set_slot_status(store, ACTOR, "SLOT-10", "cancelled")


def test_no_show_sweep_and_report():
    store = seeded()
    make_slot(store, capacity=10)
    make_slot(store, code="SLOT-11", capacity=10, start_time="11:00", end_time="12:00")
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-A",
        slot_code="SLOT-10",
        kind="walkup",
        party_size=4,
        reserved_on="2023-07-09",
    )
    timed_entry.reserve(
        store,
        ACTOR,
        code="RES-B",
        slot_code="SLOT-11",
        kind="member",
        party_size=2,
        member_code="MEM-1",
        reserved_on="2023-07-09",
    )
    timed_entry.check_in(store, ACTOR, "RES-A", on=DAY, at_time="10:00")
    same_day = timed_entry.mark_no_shows(store, ACTOR, as_of=DAY, at_time="11:30")
    assert same_day["count"] == 0
    swept = timed_entry.mark_no_shows(store, ACTOR, as_of="2023-07-11")
    assert swept["no_shows"] == ["RES-B"]
    report = timed_entry.timed_entry_report(store, from_date=DAY, to_date=DAY)
    assert report["slot_count"] == 2
    assert report["capacity"] == 20
    assert report["checked_in_party"] == 4
    assert report["no_show_party"] == 2
    assert report["no_show_rate_percent"] == pytest.approx(33.3)
    assert report["utilisation_percent"] == 20.0
    assert report["peak_slot"] == "SLOT-10"
    assert report["by_kind"]["member"]["no-show"] == 2
    with pytest.raises(ValidationError):
        timed_entry.timed_entry_report(store, from_date="2023-07-11", to_date=DAY)


def test_slot_status_and_unknown_records():
    store = seeded()
    make_slot(store)
    closed = timed_entry.set_slot_status(store, ACTOR, "SLOT-10", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(ConflictError) as exc:
        timed_entry.reserve(
            store,
            ACTOR,
            code="RES-A",
            slot_code="SLOT-10",
            kind="walkup",
            party_size=1,
            reserved_on="2023-07-09",
        )
    assert exc.value.code == "slot_not_open"
    timed_entry.set_slot_status(store, ACTOR, "SLOT-10", "cancelled")
    with pytest.raises(ConflictError):
        timed_entry.set_slot_status(store, ACTOR, "SLOT-10", "open")
    with pytest.raises(NotFoundError):
        timed_entry.get_slot(store, "NOPE-1")
    with pytest.raises(NotFoundError):
        timed_entry.get_reservation(store, "NOPE-1")
    exhibits.create_exhibit(
        store, ACTOR, code="DEEP", name="Deep Gallery", visitor_capacity=10
    )
    exhibits.set_exhibit_status(store, ACTOR, "DEEP", "closed")
    with pytest.raises(ConflictError) as exc:
        timed_entry.create_slot(
            store,
            ACTOR,
            code="SLOT-DEEP",
            slot_date=DAY,
            start_time="10:00",
            end_time="11:00",
            capacity=5,
            exhibit_code="DEEP",
        )
    assert exc.value.code == "exhibit_not_open"


def test_cli_timed_entry_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*args):
        assert cli.main([*base, *args]) == 0
        return capsys.readouterr().out

    run("init")
    run(
        "exhibit",
        "create",
        "REEF",
        "--name",
        "Reef Gallery",
        "--visitor-capacity",
        "400",
    )
    out = run(
        "timed-entry",
        "slot-generate",
        "SAT",
        "--date",
        DAY,
        "--first-start",
        "09:00",
        "--last-start",
        "11:00",
        "--capacity",
        "100",
        "--exhibit",
        "REEF",
        "--member-reserve-percent",
        "20",
    )
    assert "SAT-0900" in out
    run(
        "timed-entry",
        "reserve",
        "RES-A",
        "--slot",
        "SAT-1000",
        "--kind",
        "walkup",
        "--party-size",
        "3",
        "--reserved-on",
        "2023-07-09",
    )
    out = run("timed-entry", "slots", "--date", DAY)
    assert "SAT-1000" in out
    out = run("--json", "timed-entry", "reservations", "--date", DAY)
    assert "RES-A" in out
    run("timed-entry", "check-in", "RES-A", "--on", DAY, "--at-time", "10:05")
    out = run("timed-entry", "report", "--from-date", DAY, "--to-date", DAY)
    assert "checked_in_party" in out
    assert cli.main([*base, "timed-entry", "slot-show", "NOPE-1"]) == 1
    capsys.readouterr()
