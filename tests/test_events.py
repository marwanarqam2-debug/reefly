"""Events: scheduling clashes, bookings, waitlist, refunds, series."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_tank
from test_visitors import seed_member

from reefly import events, visitors
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seed_event(store: Store, code: str = "FEED-1", **overrides: object) -> dict:
    if not store.one("SELECT code FROM exhibits WHERE code='REEF'"):
        seed_exhibit(store)
    kwargs: dict = {
        "code": code,
        "title": "Reef feeding show",
        "kind": "feeding-show",
        "event_date": "2026-07-10",
        "start_time": "11:00",
        "duration_minutes": 45,
        "capacity": 20,
        "price": "12.00",
        "member_price": "6.00",
        "exhibit_code": "REEF",
        "presenter": "Ana",
    }
    kwargs.update(overrides)
    return events.create_event(store, ACTOR, **kwargs)


def test_event_creation_and_clashes() -> None:
    store = make_store()
    seed_tank(store)
    event = seed_event(store, tank_code="REEF-1")
    assert event["ends_at"] == "2026-07-10 11:45"
    assert event["seats_left"] == 20
    with pytest.raises(ConflictError) as exc:  # same exhibit overlap
        seed_event(
            store, code="TALK-1", kind="talk", start_time="11:30", presenter="Ben"
        )
    assert exc.value.code == "event_clash"
    with pytest.raises(ConflictError):  # presenter double-booked elsewhere
        seed_event(
            store, code="TALK-2", kind="talk", start_time="11:15", exhibit_code=None
        )
    back_to_back = seed_event(
        store, code="TALK-3", kind="talk", start_time="11:45", presenter="Ben"
    )
    assert back_to_back["status"] == "scheduled"
    with pytest.raises(ValidationError):
        seed_event(store, code="BAD-1", start_time="25:00")
    with pytest.raises(ValidationError):
        seed_event(store, code="BAD-2", member_price="99.00")
    with pytest.raises(ConflictError):  # capacity beyond exhibit
        seed_event(
            store, code="BIG-1", start_time="15:00", capacity=401, presenter="Ben"
        )
    assert events.list_events(store, presenter="ana")
    assert events.upcoming_events(store, on="2026-07-01", days=14)


def test_booking_member_price_and_waitlist_promotion() -> None:
    store = make_store()
    seed_event(store, capacity=5)
    seed_member(store)
    member_booking = events.book_event(
        store,
        ACTOR,
        event_code="FEED-1",
        party_size=3,
        member_code="MEM-1",
        booked_on="2026-07-01",
    )
    assert member_booking["unit_price_cents"] == 600
    assert member_booking["total_cents"] == 1800
    assert member_booking["name"] == "Ana Keeper"
    full = events.book_event(
        store,
        ACTOR,
        event_code="FEED-1",
        party_size=2,
        name="Walkup",
        booked_on="2026-07-01",
    )
    assert full["seats_left"] == 0
    waiting_big = events.book_event(
        store,
        ACTOR,
        event_code="FEED-1",
        party_size=4,
        name="Big party",
        booked_on="2026-07-02",
    )
    assert waiting_big["status"] == "waitlisted"
    assert waiting_big["total_cents"] == 0
    waiting_small = events.book_event(
        store,
        ACTOR,
        event_code="FEED-1",
        party_size=2,
        name="Small party",
        booked_on="2026-07-02",
    )
    with pytest.raises(ConflictError) as exc:
        events.book_event(
            store,
            ACTOR,
            event_code="FEED-1",
            party_size=1,
            booked_on="2026-07-02",
            allow_waitlist=False,
        )
    assert exc.value.code == "event_full"
    cancelled = events.cancel_booking(
        store, ACTOR, int(full["id"]), cancelled_on="2026-07-05"
    )
    assert cancelled["refund_percent_applied"] == 100
    # Big party (4) does not fit in 2 freed seats; small party promoted.
    assert cancelled["promoted_booking_ids"] == [int(waiting_small["id"])]
    promoted = events.get_booking(store, int(waiting_small["id"]))
    assert promoted["status"] == "booked"
    assert promoted["total_cents"] == 2400
    summary = events.event_summary(store, "FEED-1")
    assert summary["booked_seats"] == 5
    assert summary["waitlisted_parties"] == 1
    report = visitors.revenue_report(store)
    assert report["by_kind"]["event"]["total_cents"] == 1800 + 2400 + 2400


def test_booking_refund_tiers_and_check_in() -> None:
    store = make_store()
    seed_event(store)
    booking = events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=2, booked_on="2026-07-01"
    )
    half = events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=1, booked_on="2026-07-01"
    )
    refunded = events.cancel_booking(
        store, ACTOR, int(half["id"]), cancelled_on="2026-07-09"
    )
    assert refunded["refund_percent_applied"] == 50
    with pytest.raises(ConflictError):
        events.check_in_booking(store, ACTOR, int(booking["id"]), on="2026-07-09")
    with pytest.raises(ConflictError):
        events.check_in_booking(
            store,
            ACTOR,
            int(booking["id"]),
            on="2026-07-10",
            actual_party_size=3,
        )
    checked = events.check_in_booking(
        store, ACTOR, int(booking["id"]), on="2026-07-10", actual_party_size=2
    )
    assert checked["status"] == "checked-in"
    with pytest.raises(ConflictError):
        events.cancel_booking(
            store, ACTOR, int(booking["id"]), cancelled_on="2026-07-10"
        )
    late = events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=1, booked_on="2026-07-10"
    )
    same_day = events.cancel_booking(
        store, ACTOR, int(late["id"]), cancelled_on="2026-07-10"
    )
    assert same_day["refund_percent_applied"] == 0


def test_cancel_event_refunds_everyone() -> None:
    store = make_store()
    seed_event(store, capacity=3)
    events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=3, booked_on="2026-07-01"
    )
    events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=2, booked_on="2026-07-01"
    )  # waitlisted, unpaid
    cancelled = events.cancel_event(
        store,
        ACTOR,
        "FEED-1",
        reason="tank maintenance",
        cancelled_on="2026-07-08",
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["refunded_cents"] == 3600
    assert cancelled["refunded_bookings"] == 1
    assert all(
        b["status"] == "cancelled"
        for b in events.list_bookings(store, event_code="FEED-1")
    )
    with pytest.raises(ConflictError):
        events.book_event(store, ACTOR, event_code="FEED-1", booked_on="2026-07-08")
    with pytest.raises(ConflictError):
        events.cancel_event(store, ACTOR, "FEED-1", reason="again")


def test_reschedule_and_complete() -> None:
    store = make_store()
    seed_event(store)
    seed_event(
        store, code="TALK-1", kind="talk", event_date="2026-07-12", presenter="Ben"
    )
    events.book_event(
        store, ACTOR, event_code="FEED-1", party_size=2, booked_on="2026-07-01"
    )
    with pytest.raises(ConflictError):
        events.reschedule_event(store, ACTOR, "FEED-1", event_date="2026-07-12")
    moved = events.reschedule_event(
        store,
        ACTOR,
        "FEED-1",
        event_date="2026-07-13",
        start_time="14:00",
        reason="diver unavailable",
    )
    assert moved["event_date"] == "2026-07-13"
    assert moved["bookings_carried_over"] == 1
    with pytest.raises(ConflictError):
        events.complete_event(store, ACTOR, "FEED-1", on="2026-07-12")
    completed = events.complete_event(store, ACTOR, "FEED-1", on="2026-07-13")
    assert completed["status"] == "completed"
    assert completed["no_show_bookings"] == 1


def test_series_skips_clashes() -> None:
    store = make_store()
    seed_exhibit(store)
    seed_event(store, code="BLOCK", event_date="2026-07-17", presenter="Ben")
    result = events.create_series(
        store,
        ACTOR,
        code_prefix="FEEDW",
        occurrences=4,
        title="Weekly feeding",
        kind="feeding-show",
        event_date="2026-07-10",
        start_time="11:00",
        capacity=20,
        price="5.00",
        exhibit_code="REEF",
        presenter="Ana",
    )
    assert result["created"] == ["FEEDW-01", "FEEDW-03", "FEEDW-04"]
    assert result["skipped_count"] == 1
    assert result["skipped"][0]["date"] == "2026-07-17"
    report = events.events_report(store, date_from="2026-07-01", date_to="2026-08-31")
    assert report["by_kind"]["feeding-show"]["events"] == 4


def test_event_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "reefly.db"

    def run(*argv: str) -> int:
        return main(["--db", str(db), "--actor", "ana", *argv])

    assert (
        run("exhibit", "create", "REEF", "--name", "Reef", "--visitor-capacity", "400")
        == 0
    )
    assert (
        run(
            "event",
            "create",
            "FEED-1",
            "--title",
            "Feeding",
            "--kind",
            "feeding-show",
            "--date",
            "2026-07-10",
            "--start-time",
            "11:00",
            "--capacity",
            "20",
            "--price",
            "12.00",
            "--exhibit",
            "REEF",
            "--presenter",
            "Ana",
        )
        == 0
    )
    assert (
        run(
            "event",
            "series",
            "TALKW",
            "--occurrences",
            "3",
            "--title",
            "Talk",
            "--kind",
            "talk",
            "--date",
            "2026-07-11",
            "--start-time",
            "13:00",
            "--exhibit",
            "REEF",
        )
        == 0
    )
    assert run("event", "list", "--status", "scheduled") == 0
    assert run("event", "upcoming", "--on", "2026-07-01") == 0
    assert run("event", "show", "FEED-1") == 0
    assert (
        run(
            "event",
            "book",
            "FEED-1",
            "--party-size",
            "2",
            "--name",
            "Sam",
            "--booked-on",
            "2026-07-01",
        )
        == 0
    )
    assert run("event", "bookings", "--event", "FEED-1") == 0
    assert run("event", "check-in", "1", "--on", "2026-07-10") == 0
    assert run("event", "complete", "FEED-1", "--on", "2026-07-10") == 0
    assert run("event", "reschedule", "TALKW-01", "--date", "2026-07-12") == 0
    assert run("event", "cancel", "TALKW-02", "--reason", "staffing") == 0
    assert run("event", "report") == 0
    out = capsys.readouterr().out
    assert "FEED-1" in out
