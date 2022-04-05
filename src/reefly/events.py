"""Events and shows: talks, feeding shows, tours, workshops.

An event sits in an exhibit (optionally at a specific tank), has a
presenter, a start time and a duration. Two scheduled events cannot
overlap in the same exhibit, and a presenter cannot be in two places
at once -- both are checked inside the creation/reschedule
transaction. Bookings freeze their unit price (member price when a
live member books), fill the event up to capacity, and overflow onto
a waitlist that is promoted in order whenever seats free up.
Cancelling a booking refunds by notice given; cancelling the event
refunds everyone in full. A weekly series creates occurrences one by
one, skipping -- and reporting -- any that would clash.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    format_money,
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import (
    EMAIL_RE,
    PAYMENT_METHODS,
    get_member,
    member_summary,
    money_cents,
    record_payment,
)

EVENT_KINDS = (
    "talk",
    "feeding-show",
    "tour",
    "workshop",
    "encounter",
    "late-opening",
    "sleepover",
)
EVENT_STATUSES = ("scheduled", "cancelled", "completed")
BOOKING_STATUSES = ("booked", "waitlisted", "checked-in", "cancelled", "no-show")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _parse_time(value: str, field: str = "start_time") -> str:
    value = value.strip()
    if not TIME_RE.match(value):
        raise ValidationError(
            f"{field} must be HH:MM (24h); got {value!r}", code="invalid_time"
        )
    return value


def _start(event: Row) -> datetime:
    return datetime.combine(
        date.fromisoformat(str(event["event_date"])),
        time.fromisoformat(str(event["start_time"])),
    )


def _end(event: Row) -> datetime:
    return _start(event) + timedelta(minutes=int(event["duration_minutes"]))


def get_event(store: Store, code: str) -> Row:
    code = validate_code(code, "event code")
    row = store.one("SELECT * FROM events WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"event {code} does not exist", code="event_not_found")
    return row


def _clashes(
    store: Store,
    *,
    exhibit_code: str | None,
    presenter: str,
    starts: datetime,
    ends: datetime,
    exclude_code: str | None = None,
) -> list[str]:
    """Human-readable clash descriptions against scheduled events."""
    problems: list[str] = []
    rows = store.all(
        "SELECT * FROM events WHERE status = 'scheduled'"
        " AND event_date BETWEEN ? AND ?",
        (
            (starts.date() - timedelta(days=1)).isoformat(),
            (ends.date() + timedelta(days=1)).isoformat(),
        ),
    )
    for other in rows:
        if exclude_code and other["code"] == exclude_code:
            continue
        if starts < _end(other) and _start(other) < ends:
            if exhibit_code and other["exhibit_code"] == exhibit_code:
                problems.append(
                    f"exhibit {exhibit_code} already hosts {other['code']}"
                    f" {other['event_date']} {other['start_time']}"
                )
            if presenter and str(other["presenter"]).lower() == presenter.lower():
                problems.append(
                    f"presenter {presenter} already runs {other['code']}"
                    f" {other['event_date']} {other['start_time']}"
                )
    return problems


def create_event(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    kind: str,
    event_date: str,
    start_time: str,
    duration_minutes: int = 45,
    capacity: int = 50,
    price: str = "0",
    member_price: str | None = None,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    presenter: str = "",
    min_age: int = 0,
    description: str = "",
    series_code: str = "",
) -> Row:
    code = validate_code(code, "event code")
    title = validate_text(title, "title")
    kind = validate_choice(kind, EVENT_KINDS, "kind")
    day = parse_date(event_date, "event_date")
    start = _parse_time(start_time)
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=24 * 60
    )
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=100_000)
    price_cents = money_cents(price, "price")
    member_cents = (
        money_cents(member_price, "member_price") if member_price is not None else None
    )
    if member_cents is not None and member_cents > price_cents:
        raise ValidationError(
            "member_price must not exceed price", code="invalid_price"
        )
    presenter = optional_text(presenter, "presenter", max_len=200)
    min_age = validate_int(min_age, "min_age", minimum=0, maximum=99)
    description = optional_text(description, "description", max_len=1000)
    series_code = optional_text(series_code, "series_code", max_len=64).upper()
    starts = datetime.combine(date.fromisoformat(day), time.fromisoformat(start))
    ends = starts + timedelta(minutes=duration_minutes)
    with store.mutate(actor) as conn:
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        tank = get_tank(store, tank_code) if tank_code else None
        if tank and exhibit and tank["exhibit_code"] != exhibit["code"]:
            raise ConflictError(
                f"tank {tank['code']} is in exhibit {tank['exhibit_code']},"
                f" not {exhibit['code']}",
                code="tank_not_in_exhibit",
            )
        if tank and not exhibit:
            exhibit = get_exhibit(store, str(tank["exhibit_code"]))
        if exhibit and capacity > int(exhibit["visitor_capacity"]) > 0:
            raise ConflictError(
                f"capacity {capacity} exceeds exhibit {exhibit['code']}"
                f" visitor capacity {exhibit['visitor_capacity']}",
                code="capacity_exceeded",
            )
        if conn.execute("SELECT 1 FROM events WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"event {code} already exists", code="duplicate")
        problems = _clashes(
            store,
            exhibit_code=str(exhibit["code"]) if exhibit else None,
            presenter=presenter,
            starts=starts,
            ends=ends,
        )
        if problems:
            raise ConflictError("; ".join(problems), code="event_clash")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO events (code, title, kind, exhibit_code, tank_code,"
            " presenter, event_date, start_time, duration_minutes,"
            " capacity, price_cents, member_price_cents, min_age,"
            " description, series_code, status, cancel_reason,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, 'scheduled', '', ?, ?)",
            (
                code,
                title,
                kind,
                exhibit["code"] if exhibit else None,
                tank["code"] if tank else None,
                presenter,
                day,
                start,
                duration_minutes,
                capacity,
                price_cents,
                member_cents,
                min_age,
                description,
                series_code,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "event",
            code,
            f"{kind} '{title}' {day} {start} for {duration_minutes}m"
            f" capacity {capacity} price {format_money(price_cents)}",
        )
    return event_summary(store, code)


def booked_seats(store: Store, event_code: str) -> int:
    return int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM event_bookings"
            " WHERE event_code = ? AND status IN ('booked', 'checked-in')",
            (event_code,),
        )
        or 0
    )


def event_summary(store: Store, code: str) -> Row:
    row = get_event(store, code)
    row["price"] = format_money(int(row["price_cents"]))
    if row["member_price_cents"] is not None:
        row["member_price"] = format_money(int(row["member_price_cents"]))
    seats = booked_seats(store, str(row["code"]))
    row["booked_seats"] = seats
    row["seats_left"] = max(0, int(row["capacity"]) - seats)
    row["occupancy_percent"] = percent(seats, int(row["capacity"]))
    row["waitlisted_parties"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM event_bookings WHERE event_code = ?"
            " AND status = 'waitlisted'",
            (row["code"],),
        )
        or 0
    )
    row["waitlisted_seats"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM event_bookings"
            " WHERE event_code = ? AND status = 'waitlisted'",
            (row["code"],),
        )
        or 0
    )
    row["checked_in_seats"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM event_bookings"
            " WHERE event_code = ? AND status = 'checked-in'",
            (row["code"],),
        )
        or 0
    )
    row["revenue_cents"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(total_cents - refund_cents), 0)"
            " FROM event_bookings WHERE event_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["revenue"] = format_money(row["revenue_cents"])
    row["ends_at"] = _end(row).strftime("%Y-%m-%d %H:%M")
    return row


def list_events(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    exhibit_code: str | None = None,
    presenter: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, EVENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EVENT_KINDS, "kind"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(str(get_exhibit(store, exhibit_code)["code"]))
    if presenter is not None:
        clauses.append("LOWER(presenter) = LOWER(?)")
        params.append(presenter.strip())
    if date_from is not None:
        clauses.append("event_date >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("event_date <= ?")
        params.append(parse_date(date_to, "to"))
    sql = "SELECT * FROM events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_date, start_time, code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        seats = booked_seats(store, str(row["code"]))
        row["booked_seats"] = seats
        row["seats_left"] = max(0, int(row["capacity"]) - seats)
        row["price"] = format_money(int(row["price_cents"]))
    return rows


def upcoming_events(
    store: Store, *, on: str | None = None, days: int = 14
) -> list[Row]:
    reference = date.fromisoformat(on or today_iso())
    days = validate_int(days, "days", minimum=1, maximum=365)
    return list_events(
        store,
        status="scheduled",
        date_from=reference.isoformat(),
        date_to=(reference + timedelta(days=days)).isoformat(),
    )


def create_series(
    store: Store,
    actor: str,
    *,
    code_prefix: str,
    occurrences: int,
    interval_days: int = 7,
    **event_kwargs: object,
) -> Row:
    """Create a repeating series, skipping occurrences that clash."""
    prefix = validate_code(code_prefix, "code_prefix")
    occurrences = validate_int(occurrences, "occurrences", minimum=1, maximum=104)
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=366)
    first = parse_date(str(event_kwargs.get("event_date", "")), "event_date")
    created: list[str] = []
    skipped: list[dict[str, str]] = []
    for index in range(occurrences):
        day = date.fromisoformat(first) + timedelta(days=index * interval_days)
        code = f"{prefix}-{index + 1:02d}"
        kwargs = dict(event_kwargs)
        kwargs["event_date"] = day.isoformat()
        kwargs["series_code"] = prefix
        try:
            create_event(store, actor, code=code, **kwargs)  # type: ignore[arg-type]
        except ConflictError as exc:
            skipped.append(
                {"code": code, "date": day.isoformat(), "reason": exc.message}
            )
        else:
            created.append(code)
    return {
        "series_code": prefix,
        "created": created,
        "skipped": skipped,
        "created_count": len(created),
        "skipped_count": len(skipped),
    }


def reschedule_event(
    store: Store,
    actor: str,
    code: str,
    *,
    event_date: str,
    start_time: str | None = None,
    reason: str = "",
) -> Row:
    day = parse_date(event_date, "event_date")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        event = get_event(store, code)
        if event["status"] != "scheduled":
            raise ConflictError(
                f"event {event['code']} is {event['status']} and cannot move",
                code="event_closed",
            )
        start = _parse_time(start_time) if start_time else str(event["start_time"])
        starts = datetime.combine(date.fromisoformat(day), time.fromisoformat(start))
        ends = starts + timedelta(minutes=int(event["duration_minutes"]))
        problems = _clashes(
            store,
            exhibit_code=event["exhibit_code"],
            presenter=str(event["presenter"]),
            starts=starts,
            ends=ends,
            exclude_code=str(event["code"]),
        )
        if problems:
            raise ConflictError("; ".join(problems), code="event_clash")
        conn.execute(
            "UPDATE events SET event_date = ?, start_time = ?,"
            " updated_at = ? WHERE code = ?",
            (day, start, now_iso(), event["code"]),
        )
        bookings = int(
            store.scalar(
                "SELECT COUNT(*) FROM event_bookings WHERE event_code = ?"
                " AND status IN ('booked', 'waitlisted')",
                (event["code"],),
            )
            or 0
        )
        store.audit(
            conn,
            actor,
            "reschedule",
            "event",
            str(event["code"]),
            f"{event['event_date']} {event['start_time']} -> {day} {start};"
            f" {bookings} bookings carried over" + (f": {reason}" if reason else ""),
        )
    row = event_summary(store, code)
    row["bookings_carried_over"] = bookings
    return row


def cancel_event(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    cancelled_on: str | None = None,
    method: str = "card",
) -> Row:
    """Cancel an event and refund every live booking in full."""
    reason = validate_text(reason, "reason", max_len=300)
    cancelled = (
        parse_date(cancelled_on, "cancelled_on") if cancelled_on else today_iso()
    )
    method = validate_choice(method, PAYMENT_METHODS, "method")
    refunded_total = 0
    refunded_bookings = 0
    with store.mutate(actor) as conn:
        event = get_event(store, code)
        if event["status"] != "scheduled":
            raise ConflictError(
                f"event {event['code']} is {event['status']}", code="event_closed"
            )
        bookings = store.all(
            "SELECT * FROM event_bookings WHERE event_code = ?"
            " AND status IN ('booked', 'waitlisted')",
            (event["code"],),
        )
        for booking in bookings:
            refund = int(booking["total_cents"]) - int(booking["refund_cents"])
            conn.execute(
                "UPDATE event_bookings SET status = 'cancelled',"
                " refund_cents = ?, updated_at = ? WHERE id = ?",
                (int(booking["total_cents"]), now_iso(), booking["id"]),
            )
            if refund > 0:
                refunded_total += refund
                refunded_bookings += 1
                record_payment(
                    store,
                    conn,
                    kind="refund",
                    amount_cents=-refund,
                    reference=f"event-{event['code']}-{booking['id']}",
                    on=cancelled,
                    method=method,
                    actor=actor,
                )
        conn.execute(
            "UPDATE events SET status = 'cancelled', cancel_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (reason, now_iso(), event["code"]),
        )
        store.audit(
            conn,
            actor,
            "cancel",
            "event",
            str(event["code"]),
            f"cancelled on {cancelled}: {reason};"
            f" refunded {format_money(refunded_total)}"
            f" across {refunded_bookings} bookings",
        )
    row = event_summary(store, code)
    row["refunded_cents"] = refunded_total
    row["refunded"] = format_money(refunded_total)
    row["refunded_bookings"] = refunded_bookings
    return row


def complete_event(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    """Mark an event completed; unclaimed bookings become no-shows."""
    reference = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        event = get_event(store, code)
        if event["status"] != "scheduled":
            raise ConflictError(
                f"event {event['code']} is {event['status']}", code="event_closed"
            )
        if reference < str(event["event_date"]):
            raise ConflictError(
                f"event runs on {event['event_date']}; cannot complete"
                f" on {reference}",
                code="too_early",
            )
        cursor = conn.execute(
            "UPDATE event_bookings SET status = 'no-show', updated_at = ?"
            " WHERE event_code = ? AND status = 'booked'",
            (now_iso(), event["code"]),
        )
        no_shows = int(cursor.rowcount or 0)
        conn.execute(
            "UPDATE event_bookings SET status = 'cancelled', updated_at = ?"
            " WHERE event_code = ? AND status = 'waitlisted'",
            (now_iso(), event["code"]),
        )
        conn.execute(
            "UPDATE events SET status = 'completed', updated_at = ?" " WHERE code = ?",
            (now_iso(), event["code"]),
        )
        store.audit(
            conn,
            actor,
            "complete",
            "event",
            str(event["code"]),
            f"completed on {reference}; {no_shows} no-show bookings",
        )
    row = event_summary(store, code)
    row["no_show_bookings"] = no_shows
    return row


# -- bookings -----------------------------------------------------------


def get_booking(store: Store, booking_id: int) -> Row:
    booking_id = validate_int(booking_id, "booking_id", minimum=1)
    row = store.one("SELECT * FROM event_bookings WHERE id = ?", (booking_id,))
    if row is None:
        raise NotFoundError(
            f"event booking {booking_id} does not exist", code="booking_not_found"
        )
    return row


def _booking_summary(store: Store, booking_id: int) -> Row:
    row = get_booking(store, booking_id)
    row["unit_price"] = format_money(int(row["unit_price_cents"]))
    row["total"] = format_money(int(row["total_cents"]))
    row["refund"] = format_money(int(row["refund_cents"]))
    return row


def book_event(
    store: Store,
    actor: str,
    *,
    event_code: str,
    party_size: int = 1,
    name: str = "",
    email: str = "",
    member_code: str | None = None,
    booked_on: str | None = None,
    allow_waitlist: bool = True,
    method: str = "card",
) -> Row:
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=1000)
    name = optional_text(name, "name", max_len=200)
    email = optional_text(email, "email", max_len=200).lower()
    if email and not EMAIL_RE.match(email):
        raise ValidationError(f"email looks invalid: {email!r}", code="invalid_email")
    booked = parse_date(booked_on, "booked_on") if booked_on else today_iso()
    method = validate_choice(method, PAYMENT_METHODS, "method")
    with store.mutate(actor) as conn:
        event = get_event(store, event_code)
        if event["status"] != "scheduled":
            raise ConflictError(
                f"event {event['code']} is {event['status']}", code="event_closed"
            )
        if booked > str(event["event_date"]):
            raise ConflictError(
                f"event ran on {event['event_date']}; booking on {booked}"
                " is too late",
                code="event_past",
            )
        unit = int(event["price_cents"])
        member: Row | None = None
        if member_code:
            member = get_member(store, member_code)
            summary = member_summary(
                store, str(member["code"]), on=str(event["event_date"])
            )
            if not summary["live"]:
                raise ConflictError(
                    f"member {member['code']} is not live on" f" {event['event_date']}",
                    code="member_not_live",
                )
            if event["member_price_cents"] is not None:
                unit = int(event["member_price_cents"])
            if not name:
                name = str(member["name"])
        seats = booked_seats(store, str(event["code"]))
        fits = seats + party_size <= int(event["capacity"])
        if not fits and not allow_waitlist:
            raise ConflictError(
                f"only {max(0, int(event['capacity']) - seats)} seats left"
                f" for {event['code']}",
                code="event_full",
            )
        status = "booked" if fits else "waitlisted"
        total = unit * party_size if fits else 0
        cursor = conn.execute(
            "INSERT INTO event_bookings (event_code, party_size, name,"
            " email, member_code, unit_price_cents, total_cents, status,"
            " booked_on, refund_cents, checked_in_party_size, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)",
            (
                event["code"],
                party_size,
                name,
                email,
                member["code"] if member else None,
                unit,
                total,
                status,
                booked,
                now_iso(),
                now_iso(),
            ),
        )
        booking_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "book",
            "event",
            str(event["code"]),
            f"booking {booking_id}: party of {party_size} {status}"
            f" {format_money(total)}" + (f" member {member['code']}" if member else ""),
        )
        if total > 0:
            record_payment(
                store,
                conn,
                kind="event",
                amount_cents=total,
                reference=f"event-{event['code']}-{booking_id}",
                on=booked,
                method=method,
                actor=actor,
            )
    row = _booking_summary(store, booking_id)
    row["seats_left"] = event_summary(store, str(event["code"]))["seats_left"]
    return row


def list_bookings(
    store: Store,
    *,
    event_code: str | None = None,
    status: str | None = None,
    member_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if event_code is not None:
        clauses.append("event_code = ?")
        params.append(str(get_event(store, event_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    if member_code is not None:
        clauses.append("member_code = ?")
        params.append(str(get_member(store, member_code)["code"]))
    sql = "SELECT * FROM event_bookings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["total"] = format_money(int(row["total_cents"]))
    return rows


def _promote_waitlist(
    store: Store, conn: object, event: Row, *, on: str, actor: str
) -> list[int]:
    """Promote waitlisted parties in order while seats allow.

    A party that does not fit stays waitlisted and does not block
    smaller parties behind it. Promotion charges the frozen unit
    price at that moment.
    """
    promoted: list[int] = []
    seats = booked_seats(store, str(event["code"]))
    waiting = store.all(
        "SELECT * FROM event_bookings WHERE event_code = ?"
        " AND status = 'waitlisted' ORDER BY id",
        (event["code"],),
    )
    for booking in waiting:
        if seats + int(booking["party_size"]) > int(event["capacity"]):
            continue
        total = int(booking["unit_price_cents"]) * int(booking["party_size"])
        conn.execute(  # type: ignore[attr-defined]
            "UPDATE event_bookings SET status = 'booked', total_cents = ?,"
            " updated_at = ? WHERE id = ?",
            (total, now_iso(), booking["id"]),
        )
        seats += int(booking["party_size"])
        promoted.append(int(booking["id"]))
        store.audit(
            conn,  # type: ignore[arg-type]
            actor,
            "promote",
            "event",
            str(event["code"]),
            f"booking {booking['id']} promoted from waitlist"
            f" party of {booking['party_size']} {format_money(total)}",
        )
        if total > 0:
            record_payment(
                store,
                conn,
                kind="event",
                amount_cents=total,
                reference=f"event-{event['code']}-{booking['id']}",
                on=on,
                method="card",
                actor=actor,
            )
    return promoted


def booking_refund_percent(event: Row, cancelled_on: date) -> int:
    days = (date.fromisoformat(str(event["event_date"])) - cancelled_on).days
    if days >= 2:
        return 100
    if days >= 1:
        return 50
    return 0


def cancel_booking(
    store: Store,
    actor: str,
    booking_id: int,
    *,
    cancelled_on: str | None = None,
    reason: str = "",
    method: str = "card",
) -> Row:
    cancelled = (
        parse_date(cancelled_on, "cancelled_on") if cancelled_on else today_iso()
    )
    reason = optional_text(reason, "reason", max_len=300)
    method = validate_choice(method, PAYMENT_METHODS, "method")
    promoted: list[int] = []
    with store.mutate(actor) as conn:
        booking = get_booking(store, booking_id)
        if booking["status"] not in ("booked", "waitlisted"):
            raise ConflictError(
                f"booking {booking_id} is {booking['status']}",
                code="booking_closed",
            )
        event = get_event(store, str(booking["event_code"]))
        pct = (
            booking_refund_percent(event, date.fromisoformat(cancelled))
            if booking["status"] == "booked"
            else 100
        )
        refund = round(int(booking["total_cents"]) * pct / 100)
        was_booked = booking["status"] == "booked"
        conn.execute(
            "UPDATE event_bookings SET status = 'cancelled',"
            " refund_cents = ?, updated_at = ? WHERE id = ?",
            (refund, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "cancel-booking",
            "event",
            str(event["code"]),
            f"booking {booking_id} cancelled on {cancelled};"
            f" {pct}% refund {format_money(refund)}"
            + (f": {reason}" if reason else ""),
        )
        if refund > 0:
            record_payment(
                store,
                conn,
                kind="refund",
                amount_cents=-refund,
                reference=f"event-{event['code']}-{booking_id}",
                on=cancelled,
                method=method,
                actor=actor,
            )
        if was_booked and event["status"] == "scheduled":
            promoted = _promote_waitlist(store, conn, event, on=cancelled, actor=actor)
    row = _booking_summary(store, booking_id)
    row["refund_percent_applied"] = pct
    row["promoted_booking_ids"] = promoted
    return row


def check_in_booking(
    store: Store,
    actor: str,
    booking_id: int,
    *,
    on: str | None = None,
    actual_party_size: int | None = None,
) -> Row:
    reference = parse_date(on, "on") if on else today_iso()
    if actual_party_size is not None:
        actual_party_size = validate_int(
            actual_party_size, "actual_party_size", minimum=1, maximum=1000
        )
    with store.mutate(actor) as conn:
        booking = get_booking(store, booking_id)
        if booking["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " only booked parties check in",
                code="booking_closed",
            )
        event = get_event(store, str(booking["event_code"]))
        if reference != str(event["event_date"]):
            raise ConflictError(
                f"event runs on {event['event_date']}, not {reference}",
                code="wrong_day",
            )
        actual = (
            actual_party_size
            if actual_party_size is not None
            else int(booking["party_size"])
        )
        if actual > int(booking["party_size"]):
            raise ConflictError(
                f"party of {actual} exceeds the {booking['party_size']}"
                " booked seats",
                code="party_too_large",
            )
        conn.execute(
            "UPDATE event_bookings SET status = 'checked-in',"
            " checked_in_party_size = ?, updated_at = ? WHERE id = ?",
            (actual, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "check-in",
            "event",
            str(event["code"]),
            f"booking {booking_id} checked in {actual} of" f" {booking['party_size']}",
        )
    return _booking_summary(store, booking_id)


def events_report(
    store: Store, *, date_from: str | None = None, date_to: str | None = None
) -> Row:
    rows = list_events(store, date_from=date_from, date_to=date_to)
    totals: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = totals.setdefault(
            str(row["kind"]),
            {"events": 0, "capacity": 0, "booked_seats": 0, "revenue_cents": 0},
        )
        summary = event_summary(store, str(row["code"]))
        bucket["events"] += 1
        bucket["capacity"] += int(row["capacity"])
        bucket["booked_seats"] += int(summary["booked_seats"])
        bucket["revenue_cents"] += int(summary["revenue_cents"])
    by_kind: dict[str, Row] = {}
    for kind, bucket in totals.items():
        entry: Row = dict(bucket)
        entry["occupancy_percent"] = percent(bucket["booked_seats"], bucket["capacity"])
        entry["revenue"] = format_money(bucket["revenue_cents"])
        by_kind[kind] = entry
    return {
        "from": date_from,
        "to": date_to,
        "events": len(rows),
        "by_kind": by_kind,
    }
