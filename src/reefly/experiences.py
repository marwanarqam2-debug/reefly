"""Guest experiences: catalogue, sessions, bookings, waitlists.

Paid encounters -- a shark dive, a penguin encounter, a
behind-the-scenes tour, keeper-for-a-day -- are where an aquarium
earns real money and carries real risk, so they are governed rather
than merely listed:

* The catalogue fixes each experience's kind, per-session capacity,
  minimum age, swim / diving-certification requirement, keeper
  supervision ratio (guests per keeper), price and duration. A dive
  experience must demand a diving certification; an in-water
  experience at least a swim attestation.
* Sessions are scheduled against an exhibit and, for in-water
  kinds, a tank in that exhibit. A session may not overlap another
  session or a public event in the same tank or exhibit.
* Bookings check eligibility for the whole party (youngest age
  against the minimum, the swim/cert requirement attested), hold
  seats as ``reserved`` while capacity lasts and otherwise join a
  FIFO waitlist. Confirmation needs a signed waiver (where the
  experience requires one), payment in full, and enough assigned
  keepers to satisfy the supervision ratio for every confirmed
  guest. Supervising a diving-cert experience needs a keeper whose
  own dive certification is live on the session date.
* Guest cancellation refunds by tier -- full at seven or more days
  out, half at three to six, a quarter at one to two, nothing on
  the day -- and promotes the waitlist into the freed seats.
  Cancelling the session itself (animal welfare, weather, other)
  refunds every live booking in full.
* Completion marks confirmed guests attended (or no-show, recorded
  on the day) and releases never-confirmed reservations with a
  full refund. The report rolls up revenue, refunds and no-show
  rate by experience kind.
"""

from __future__ import annotations

import math
import sqlite3

from reefly import exhibits, keepers, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    date_or_today,
    days_between,
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import money_cents

EXPERIENCE_KINDS = (
    "shark-dive",
    "snorkel",
    "animal-encounter",
    "behind-the-scenes",
    "keeper-for-a-day",
    "feeding-experience",
    "other",
)
REQUIREMENTS = ("none", "swim", "diving-cert")
EXPERIENCE_STATUSES = ("active", "retired")
SESSION_STATUSES = ("scheduled", "cancelled", "completed")
BOOKING_STATUSES = (
    "reserved",
    "confirmed",
    "waitlisted",
    "cancelled",
    "attended",
    "no-show",
)
SESSION_CANCEL_KINDS = ("animal-welfare", "weather", "other")
BOOKING_CANCEL_KINDS = ("guest", "session", "expired")
# Kinds that put guests in the water need a tank to be in.
IN_WATER_KINDS = ("shark-dive", "snorkel")
# Seats held against capacity: confirmed guests and reservations
# still signing waivers / paying. The waitlist holds nothing.
SEAT_HOLDING_STATUSES = ("reserved", "confirmed")
MAX_CAPACITY = 200
MAX_GUESTS_PER_KEEPER = 50


def refund_percent(days_before: int) -> int:
    """Guest-cancellation refund tier by whole days before the session."""
    if days_before >= 7:
        return 100
    if days_before >= 3:
        return 50
    if days_before >= 1:
        return 25
    return 0


def required_keepers(confirmed_guests: int, guests_per_keeper: int) -> int:
    """Keepers needed to supervise ``confirmed_guests`` at the ratio."""
    if confirmed_guests <= 0:
        return 0
    return math.ceil(confirmed_guests / guests_per_keeper)


def _experience_row(store: Store, code: str) -> Row:
    code = validate_code(code, "experience code")
    row = store.one("SELECT * FROM experiences WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"experience {code} does not exist", code="experience_not_found"
        )
    return row


def _session_row(store: Store, code: str) -> Row:
    code = validate_code(code, "session code")
    row = store.one(
        "SELECT s.*, e.kind AS experience_kind, e.capacity,"
        " e.min_age, e.requirement, e.guests_per_keeper,"
        " e.price_cents, e.duration_minutes, e.waiver_required,"
        " e.status AS experience_status"
        " FROM experience_sessions s"
        " JOIN experiences e ON e.code = s.experience_code"
        " WHERE s.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"session {code} does not exist", code="session_not_found")
    return row


def _booking_row(store: Store, code: str) -> Row:
    code = validate_code(code, "booking code")
    row = store.one(
        "SELECT b.*, s.session_date, s.start_time,"
        " s.status AS session_status, s.experience_code,"
        " e.kind AS experience_kind, e.capacity, e.min_age,"
        " e.requirement, e.guests_per_keeper, e.price_cents,"
        " e.waiver_required"
        " FROM experience_bookings b"
        " JOIN experience_sessions s ON s.code = b.session_code"
        " JOIN experiences e ON e.code = s.experience_code"
        " WHERE b.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"booking {code} does not exist", code="booking_not_found")
    return row


def _seats(store: Store, session_code: str, statuses: tuple[str, ...]) -> int:
    marks = ", ".join("?" for _ in statuses)
    row = store.one(
        "SELECT COALESCE(SUM(party_size), 0) AS seats"  # noqa: S608
        " FROM experience_bookings WHERE session_code = ?"
        f" AND status IN ({marks})",
        (session_code, *statuses),
    )
    return int(row["seats"]) if row else 0


def _keeper_count(store: Store, session_code: str) -> int:
    row = store.one(
        "SELECT COUNT(*) AS n FROM experience_session_keepers"
        " WHERE session_code = ?",
        (session_code,),
    )
    return int(row["n"]) if row else 0


def _check_supervision(
    store: Store, session: Row, extra_confirmed_guests: int = 0
) -> None:
    confirmed = _seats(store, str(session["code"]), ("confirmed",))
    needed = required_keepers(
        confirmed + extra_confirmed_guests, int(session["guests_per_keeper"])
    )
    assigned = _keeper_count(store, str(session["code"]))
    if assigned < needed:
        raise ConflictError(
            f"session {session['code']} would have"
            f" {confirmed + extra_confirmed_guests} confirmed guests"
            f" at {session['guests_per_keeper']} per keeper, needing"
            f" {needed} keepers, but only {assigned} are assigned",
            code="supervision_ratio",
        )


def _enrich_experience(store: Store, experience: Row) -> Row:
    totals = store.one(
        "SELECT"
        " (SELECT COUNT(*) FROM experience_sessions"
        "   WHERE experience_code = ?) AS sessions,"
        " (SELECT COUNT(*) FROM experience_sessions"
        "   WHERE experience_code = ? AND status = 'scheduled')"
        "   AS sessions_scheduled,"
        " (SELECT COUNT(*) FROM experience_bookings b"
        "   JOIN experience_sessions s ON s.code = b.session_code"
        "   WHERE s.experience_code = ?) AS bookings,"
        " (SELECT COALESCE(SUM(b.paid_cents), 0)"
        "   FROM experience_bookings b"
        "   JOIN experience_sessions s ON s.code = b.session_code"
        "   WHERE s.experience_code = ?) AS gross_cents,"
        " (SELECT COALESCE(SUM(b.refund_cents), 0)"
        "   FROM experience_bookings b"
        "   JOIN experience_sessions s ON s.code = b.session_code"
        "   WHERE s.experience_code = ?) AS refunded_cents",
        (experience["code"],) * 5,
    )
    experience.update({k: int(v) for k, v in (totals or {}).items()})
    experience["net_cents"] = experience["gross_cents"] - experience["refunded_cents"]
    return experience


def create_experience(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    capacity: int,
    price: str,
    duration_minutes: int = 60,
    min_age: int = 0,
    requirement: str = "none",
    guests_per_keeper: int = 8,
    waiver_required: bool = True,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "experience code")
    name = validate_text(name, "name", max_len=160)
    kind = validate_choice(kind, EXPERIENCE_KINDS, "kind")
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=MAX_CAPACITY)
    price_cents = money_cents(price, "price")
    if price_cents <= 0:
        raise ValidationError("price must be positive", code="money_range")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=24 * 60
    )
    min_age = validate_int(min_age, "min_age", minimum=0, maximum=99)
    requirement = validate_choice(requirement, REQUIREMENTS, "requirement")
    guests_per_keeper = validate_int(
        guests_per_keeper,
        "guests_per_keeper",
        minimum=1,
        maximum=MAX_GUESTS_PER_KEEPER,
    )
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if kind == "shark-dive" and requirement != "diving-cert":
        raise ValidationError(
            "a shark-dive experience must require a diving certification",
            code="requirement_too_weak",
        )
    if kind in IN_WATER_KINDS and requirement == "none":
        raise ValidationError(
            f"an in-water {kind} experience must require at least a"
            " swim attestation",
            code="requirement_too_weak",
        )
    if store.one("SELECT code FROM experiences WHERE code = ?", (code,)):
        raise ConflictError(f"experience {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO experiences (code, name, kind, capacity,"
            " min_age, requirement, guests_per_keeper, price_cents,"
            " duration_minutes, waiver_required, status, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                name,
                kind,
                capacity,
                min_age,
                requirement,
                guests_per_keeper,
                price_cents,
                duration_minutes,
                int(waiver_required),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "experience.create",
            "experience",
            code,
            f"{name} ({kind}) capacity {capacity} on {day}",
        )
    return get_experience(store, code)


def get_experience(store: Store, code: str) -> Row:
    experience = _enrich_experience(store, _experience_row(store, code))
    experience["sessions"] = [
        _enrich_session(store, row)
        for row in store.all(
            "SELECT s.*, e.kind AS experience_kind, e.capacity,"
            " e.min_age, e.requirement, e.guests_per_keeper,"
            " e.price_cents, e.duration_minutes, e.waiver_required,"
            " e.status AS experience_status"
            " FROM experience_sessions s"
            " JOIN experiences e ON e.code = s.experience_code"
            " WHERE s.experience_code = ?"
            " ORDER BY s.session_date, s.start_time, s.code",
            (experience["code"],),
        )
    ]
    return experience


def list_experiences(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if kind:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EXPERIENCE_KINDS, "kind"))
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, EXPERIENCE_STATUSES, "status"))
    sql = "SELECT * FROM experiences"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_experience(store, row) for row in store.all(sql, tuple(params))]


def retire_experience(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    experience = _experience_row(store, code)
    day = date_or_today(on, "on")
    if experience["status"] != "active":
        raise ConflictError(
            f"experience {experience['code']} is already {experience['status']}",
            code="invalid_transition",
        )
    upcoming = store.one(
        "SELECT COUNT(*) AS n FROM experience_sessions"
        " WHERE experience_code = ? AND status = 'scheduled'"
        " AND session_date >= ?",
        (experience["code"], day),
    )
    if upcoming and int(upcoming["n"]):
        raise ConflictError(
            f"experience {experience['code']} still has"
            f" {upcoming['n']} scheduled session(s); cancel or"
            " complete them before retiring it",
            code="sessions_scheduled",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experiences SET status = 'retired', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), experience["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.retired",
            "experience",
            str(experience["code"]),
            f"retired on {day}",
        )
    return get_experience(store, str(experience["code"]))


def _overlaps(start_a: int, duration_a: int, start_b: int, duration_b: int) -> bool:
    return start_a < start_b + duration_b and start_b < start_a + duration_a


def _check_session_clashes(
    store: Store,
    *,
    exhibit_code: str | None,
    tank_code: str | None,
    session_date: str,
    start_minutes: int,
    duration_minutes: int,
) -> None:
    for other in store.all(
        "SELECT s.code, s.start_time, e.duration_minutes,"
        " s.exhibit_code, s.tank_code"
        " FROM experience_sessions s"
        " JOIN experiences e ON e.code = s.experience_code"
        " WHERE s.session_date = ? AND s.status = 'scheduled'",
        (session_date,),
    ):
        same_place = (tank_code and other["tank_code"] == tank_code) or (
            exhibit_code and other["exhibit_code"] == exhibit_code
        )
        if same_place and _overlaps(
            start_minutes,
            duration_minutes,
            parse_time_minutes(str(other["start_time"])),
            int(other["duration_minutes"]),
        ):
            raise ConflictError(
                f"session overlaps experience session {other['code']}"
                f" at {other['start_time']} in the same place",
                code="session_clash",
            )
    for event in store.all(
        "SELECT code, start_time, duration_minutes, exhibit_code,"
        " tank_code FROM events"
        " WHERE event_date = ? AND status = 'scheduled'",
        (session_date,),
    ):
        same_place = (tank_code and event["tank_code"] == tank_code) or (
            exhibit_code and event["exhibit_code"] == exhibit_code
        )
        if same_place and _overlaps(
            start_minutes,
            duration_minutes,
            parse_time_minutes(str(event["start_time"])),
            int(event["duration_minutes"]),
        ):
            raise ConflictError(
                f"session overlaps event {event['code']}"
                f" at {event['start_time']} in the same place",
                code="session_clash",
            )


def _enrich_session(store: Store, session: Row) -> Row:
    code = str(session["code"])
    session["seats_held"] = _seats(store, code, SEAT_HOLDING_STATUSES)
    session["confirmed_guests"] = _seats(store, code, ("confirmed",))
    session["waitlisted_guests"] = _seats(store, code, ("waitlisted",))
    session["seats_free"] = int(session["capacity"]) - session["seats_held"]
    session["keepers_assigned"] = _keeper_count(store, code)
    session["keepers_required"] = required_keepers(
        session["confirmed_guests"], int(session["guests_per_keeper"])
    )
    session["ends_at"] = format_minutes(
        parse_time_minutes(str(session["start_time"]))
        + int(session["duration_minutes"])
    )
    return session


def schedule_session(
    store: Store,
    actor: str,
    experience_code: str,
    *,
    code: str,
    session_date: str,
    start_time: str,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    on: str | None = None,
) -> Row:
    experience = _experience_row(store, experience_code)
    code = validate_code(code, "session code")
    day = parse_date(session_date, "session_date")
    start_minutes = parse_time_minutes(start_time, "start_time")
    start = format_minutes(start_minutes)
    booked_on = date_or_today(on, "on")
    if experience["status"] != "active":
        raise ConflictError(
            f"experience {experience['code']} is {experience['status']}"
            " and cannot take new sessions",
            code="experience_retired",
        )
    if day < booked_on:
        raise ValidationError(
            f"session_date {day} is before {booked_on}",
            code="date_order",
        )
    if start_minutes + int(experience["duration_minutes"]) > 24 * 60:
        raise ValidationError(
            "session would run past midnight", code="session_too_late"
        )
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    tank = tanks.get_tank(store, tank_code) if tank_code else None
    if experience["kind"] in IN_WATER_KINDS and tank is None:
        raise ValidationError(
            f"a {experience['kind']} session needs a tank",
            code="tank_required",
        )
    if tank is not None:
        if tank["status"] in ("maintenance", "decommissioned"):
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']} and cannot"
                " host a guest session",
                code="tank_unavailable",
            )
        if exhibit is not None and tank["exhibit_code"] != exhibit["code"]:
            raise ConflictError(
                f"tank {tank['code']} is in exhibit"
                f" {tank['exhibit_code']}, not {exhibit['code']}",
                code="tank_not_in_exhibit",
            )
        if exhibit is None:
            exhibit = exhibits.get_exhibit(store, str(tank["exhibit_code"]))
    if exhibit is not None and exhibit["status"] != "open":
        raise ConflictError(
            f"exhibit {exhibit['code']} is {exhibit['status']} and"
            " cannot host a guest session",
            code="exhibit_unavailable",
        )
    if store.one("SELECT code FROM experience_sessions WHERE code = ?", (code,)):
        raise ConflictError(f"session {code} already exists", code="already_exists")
    _check_session_clashes(
        store,
        exhibit_code=str(exhibit["code"]) if exhibit else None,
        tank_code=str(tank["code"]) if tank else None,
        session_date=day,
        start_minutes=start_minutes,
        duration_minutes=int(experience["duration_minutes"]),
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO experience_sessions (code, experience_code,"
            " exhibit_code, tank_code, session_date, start_time,"
            " status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?, ?)",
            (
                code,
                experience["code"],
                exhibit["code"] if exhibit else None,
                tank["code"] if tank else None,
                day,
                start,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "experience.session_scheduled",
            "experience_session",
            code,
            f"{experience['code']} on {day} at {start}",
        )
    return get_session(store, code)


def get_session(store: Store, code: str) -> Row:
    session = _enrich_session(store, _session_row(store, code))
    session["keepers"] = store.all(
        "SELECT k.code, k.name, k.role, sk.lead"
        " FROM experience_session_keepers sk"
        " JOIN keepers k ON k.code = sk.keeper_code"
        " WHERE sk.session_code = ? ORDER BY sk.lead DESC, k.code",
        (session["code"],),
    )
    session["bookings"] = store.all(
        "SELECT * FROM experience_bookings WHERE session_code = ?" " ORDER BY id",
        (session["code"],),
    )
    return session


def list_sessions(
    store: Store,
    *,
    experience_code: str | None = None,
    status: str | None = None,
    on_or_after: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if experience_code:
        clauses.append("s.experience_code = ?")
        params.append(_experience_row(store, experience_code)["code"])
    if status:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SESSION_STATUSES, "status"))
    if on_or_after:
        clauses.append("s.session_date >= ?")
        params.append(parse_date(on_or_after, "on_or_after"))
    sql = (
        "SELECT s.*, e.kind AS experience_kind, e.capacity,"
        " e.min_age, e.requirement, e.guests_per_keeper,"
        " e.price_cents, e.duration_minutes, e.waiver_required,"
        " e.status AS experience_status"
        " FROM experience_sessions s"
        " JOIN experiences e ON e.code = s.experience_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.session_date, s.start_time, s.code"
    return [_enrich_session(store, row) for row in store.all(sql, tuple(params))]


def assign_keeper(
    store: Store,
    actor: str,
    session_code: str,
    keeper_code: str,
    *,
    lead: bool = False,
) -> Row:
    session = _session_row(store, session_code)
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['code']} is {session['status']};"
            " keepers can only be assigned to a scheduled session",
            code="invalid_transition",
        )
    keeper = keepers.require_active_keeper(
        store, keeper_code, "supervise an experience session"
    )
    if session["requirement"] == "diving-cert" and not keepers.dive_cert_valid_on(
        keeper, str(session["session_date"])
    ):
        raise ConflictError(
            f"keeper {keeper['code']} holds no dive certification"
            f" live on {session['session_date']} and cannot"
            " supervise a diving-cert experience",
            code="no_dive_cert",
        )
    if store.one(
        "SELECT 1 AS x FROM experience_session_keepers"
        " WHERE session_code = ? AND keeper_code = ?",
        (session["code"], keeper["code"]),
    ):
        raise ConflictError(
            f"keeper {keeper['code']} is already assigned to"
            f" session {session['code']}",
            code="already_exists",
        )
    if lead and store.one(
        "SELECT keeper_code FROM experience_session_keepers"
        " WHERE session_code = ? AND lead = 1",
        (session["code"],),
    ):
        raise ConflictError(
            f"session {session['code']} already has a lead keeper",
            code="lead_exists",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO experience_session_keepers"
            " (session_code, keeper_code, lead, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (session["code"], keeper["code"], int(lead), now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "experience.keeper_assigned",
            "experience_session",
            str(session["code"]),
            f"keeper {keeper['code']}" + (" as lead" if lead else ""),
        )
    return get_session(store, str(session["code"]))


def unassign_keeper(
    store: Store, actor: str, session_code: str, keeper_code: str
) -> Row:
    session = _session_row(store, session_code)
    keeper = keepers.get_keeper(store, keeper_code)
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['code']} is {session['status']};"
            " its keeper roster is closed",
            code="invalid_transition",
        )
    if not store.one(
        "SELECT 1 AS x FROM experience_session_keepers"
        " WHERE session_code = ? AND keeper_code = ?",
        (session["code"], keeper["code"]),
    ):
        raise NotFoundError(
            f"keeper {keeper['code']} is not assigned to" f" session {session['code']}",
            code="keeper_not_assigned",
        )
    confirmed = _seats(store, str(session["code"]), ("confirmed",))
    needed = required_keepers(confirmed, int(session["guests_per_keeper"]))
    if _keeper_count(store, str(session["code"])) - 1 < needed:
        raise ConflictError(
            f"removing keeper {keeper['code']} would leave"
            f" {confirmed} confirmed guests below the supervision"
            f" ratio (needs {needed} keepers)",
            code="supervision_ratio",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "DELETE FROM experience_session_keepers"
            " WHERE session_code = ? AND keeper_code = ?",
            (session["code"], keeper["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.keeper_unassigned",
            "experience_session",
            str(session["code"]),
            f"keeper {keeper['code']} removed",
        )
    return get_session(store, str(session["code"]))


def book_session(
    store: Store,
    actor: str,
    session_code: str,
    *,
    code: str,
    guest_name: str,
    party_size: int,
    youngest_age: int,
    requirement_met: bool = False,
    paid: str | None = None,
    on: str | None = None,
) -> Row:
    session = _session_row(store, session_code)
    code = validate_code(code, "booking code")
    guest_name = validate_text(guest_name, "guest_name", max_len=160)
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=MAX_CAPACITY)
    youngest_age = validate_int(youngest_age, "youngest_age", minimum=0, maximum=120)
    day = date_or_today(on, "on")
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['code']} is {session['status']} and"
            " takes no bookings",
            code="invalid_transition",
        )
    if day > str(session["session_date"]):
        raise ValidationError(
            f"session {session['code']} ran on"
            f" {session['session_date']}; it cannot be booked on {day}",
            code="date_order",
        )
    if party_size > int(session["capacity"]):
        raise ConflictError(
            f"party of {party_size} can never fit session"
            f" {session['code']} (capacity {session['capacity']})",
            code="party_too_large",
        )
    if youngest_age < int(session["min_age"]):
        raise ConflictError(
            f"youngest guest is {youngest_age}; experience"
            f" {session['experience_code']} requires age"
            f" {session['min_age']} or over",
            code="ineligible_age",
        )
    if session["requirement"] != "none" and not requirement_met:
        raise ConflictError(
            f"experience {session['experience_code']} requires a"
            f" {session['requirement']} attestation for every guest",
            code="ineligible_requirement",
        )
    total_cents = int(session["price_cents"]) * party_size
    paid_cents = money_cents(paid, "paid", default=total_cents)
    if paid_cents > total_cents:
        raise ValidationError(
            f"paid exceeds the booking total of {total_cents} cents",
            code="money_range",
        )
    if store.one("SELECT code FROM experience_bookings WHERE code = ?", (code,)):
        raise ConflictError(f"booking {code} already exists", code="already_exists")
    held = _seats(store, str(session["code"]), SEAT_HOLDING_STATUSES)
    status = (
        "reserved" if held + party_size <= int(session["capacity"]) else "waitlisted"
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO experience_bookings (code, session_code,"
            " guest_name, party_size, youngest_age, requirement_met,"
            " status, total_cents, paid_cents, booked_on,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                session["code"],
                guest_name,
                party_size,
                youngest_age,
                int(requirement_met),
                status,
                total_cents,
                paid_cents,
                day,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "experience.booking_created",
            "experience_booking",
            code,
            f"{guest_name} party of {party_size} {status} on"
            f" session {session['code']}",
        )
    return get_booking(store, code)


def get_booking(store: Store, code: str) -> Row:
    booking = _booking_row(store, code)
    booking["balance_cents"] = int(booking["total_cents"]) - int(booking["paid_cents"])
    if booking["status"] == "waitlisted":
        ahead = store.one(
            "SELECT COUNT(*) AS n FROM experience_bookings"
            " WHERE session_code = ? AND status = 'waitlisted'"
            " AND id < ?",
            (booking["session_code"], booking["id"]),
        )
        booking["waitlist_position"] = int(ahead["n"]) + 1 if ahead else 1
    else:
        booking["waitlist_position"] = None
    return booking


def list_bookings(
    store: Store,
    *,
    session_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if session_code:
        clauses.append("session_code = ?")
        params.append(_session_row(store, session_code)["code"])
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    sql = "SELECT code FROM experience_bookings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id"
    return [
        get_booking(store, str(row["code"])) for row in store.all(sql, tuple(params))
    ]


def sign_waiver(
    store: Store, actor: str, booking_code: str, *, on: str | None = None
) -> Row:
    booking = _booking_row(store, booking_code)
    day = date_or_today(on, "on")
    if booking["status"] not in ("reserved", "waitlisted"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']};"
            " only a reserved or waitlisted booking signs a waiver",
            code="invalid_transition",
        )
    if booking["waiver_signed_on"]:
        raise ConflictError(
            f"booking {booking['code']} already signed its waiver on"
            f" {booking['waiver_signed_on']}",
            code="already_exists",
        )
    if day > str(booking["session_date"]):
        raise ValidationError("waiver signed after the session date", code="date_order")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experience_bookings SET waiver_signed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.waiver_signed",
            "experience_booking",
            str(booking["code"]),
            f"waiver signed on {day}",
        )
    return get_booking(store, str(booking["code"]))


def pay_booking(store: Store, actor: str, booking_code: str, *, amount: str) -> Row:
    booking = _booking_row(store, booking_code)
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    if booking["status"] not in ("reserved", "waitlisted"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']};"
            " only a reserved or waitlisted booking takes payment",
            code="invalid_transition",
        )
    if int(booking["paid_cents"]) + amount_cents > int(booking["total_cents"]):
        raise ValidationError(
            f"payment would overrun the booking total of"
            f" {booking['total_cents']} cents",
            code="money_range",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experience_bookings"
            " SET paid_cents = paid_cents + ?, updated_at = ?"
            " WHERE code = ?",
            (amount_cents, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.booking_paid",
            "experience_booking",
            str(booking["code"]),
            f"paid {amount_cents} cents",
        )
    return get_booking(store, str(booking["code"]))


def confirm_booking(store: Store, actor: str, booking_code: str) -> Row:
    booking = _booking_row(store, booking_code)
    if booking["status"] != "reserved":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']};"
            " only a reserved booking can be confirmed",
            code="invalid_transition",
        )
    if booking["waiver_required"] and not booking["waiver_signed_on"]:
        raise ConflictError(
            f"booking {booking['code']} has no signed waiver;"
            " confirmation needs one first",
            code="waiver_required",
        )
    if int(booking["paid_cents"]) < int(booking["total_cents"]):
        raise ConflictError(
            f"booking {booking['code']} has paid"
            f" {booking['paid_cents']} of {booking['total_cents']}"
            " cents; confirmation needs payment in full",
            code="payment_incomplete",
        )
    session = _session_row(store, str(booking["session_code"]))
    _check_supervision(store, session, int(booking["party_size"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experience_bookings SET status = 'confirmed',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.booking_confirmed",
            "experience_booking",
            str(booking["code"]),
            f"party of {booking['party_size']} confirmed on"
            f" session {booking['session_code']}",
        )
    return get_booking(store, str(booking["code"]))


def _promote_waitlist(conn: sqlite3.Connection, session: Row) -> list[str]:
    """Promote waitlisted parties that fit, in booking order.

    A party too large for the seats currently free keeps its place
    and later, smaller parties may still be promoted past it --
    the session sails full rather than half-empty.
    """
    held_row = conn.execute(
        "SELECT COALESCE(SUM(party_size), 0) FROM experience_bookings"
        " WHERE session_code = ? AND status IN ('reserved', 'confirmed')",
        (session["code"],),
    ).fetchone()
    free = int(session["capacity"]) - int(held_row[0])
    promoted: list[str] = []
    for row in conn.execute(
        "SELECT code, party_size FROM experience_bookings"
        " WHERE session_code = ? AND status = 'waitlisted'"
        " ORDER BY id",
        (session["code"],),
    ).fetchall():
        if int(row[1]) <= free:
            conn.execute(
                "UPDATE experience_bookings SET status = 'reserved',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), row[0]),
            )
            free -= int(row[1])
            promoted.append(str(row[0]))
    return promoted


def cancel_booking(
    store: Store,
    actor: str,
    booking_code: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, booking_code)
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if booking["status"] not in ("reserved", "confirmed", "waitlisted"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']} and"
            " cannot be cancelled",
            code="invalid_transition",
        )
    if booking["status"] == "confirmed":
        pct = refund_percent(days_between(day, str(booking["session_date"])))
    else:
        # Never confirmed: full refund while the session is ahead.
        pct = 100 if day < str(booking["session_date"]) else 0
    refund_cents = int(booking["paid_cents"]) * pct // 100
    session = _session_row(store, str(booking["session_code"]))
    promoted: list[str] = []
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experience_bookings SET status = 'cancelled',"
            " refund_cents = ?, cancelled_on = ?,"
            " cancel_kind = 'guest', cancel_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (refund_cents, day, reason, now_iso(), booking["code"]),
        )
        if session["status"] == "scheduled":
            promoted = _promote_waitlist(conn, session)
        store.audit(
            conn,
            actor,
            "experience.booking_cancelled",
            "experience_booking",
            str(booking["code"]),
            f"cancelled on {day} at {pct}% refund"
            f" ({refund_cents} cents)"
            + (f"; promoted {', '.join(promoted)}" if promoted else ""),
        )
    result = get_booking(store, str(booking["code"]))
    result["refund_percent"] = pct
    result["promoted"] = promoted
    return result


def mark_no_show(
    store: Store, actor: str, booking_code: str, *, on: str | None = None
) -> Row:
    booking = _booking_row(store, booking_code)
    day = date_or_today(on, "on")
    if booking["status"] != "confirmed":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']};"
            " only a confirmed booking can no-show",
            code="invalid_transition",
        )
    if day < str(booking["session_date"]):
        raise ValidationError(
            f"session runs on {booking['session_date']}; a no-show"
            f" cannot be recorded on {day}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE experience_bookings SET status = 'no-show',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.booking_no_show",
            "experience_booking",
            str(booking["code"]),
            f"no-show recorded on {day}",
        )
    return get_booking(store, str(booking["code"]))


def cancel_session(
    store: Store,
    actor: str,
    session_code: str,
    *,
    kind: str,
    reason: str,
    on: str | None = None,
) -> Row:
    session = _session_row(store, session_code)
    kind = validate_choice(kind, SESSION_CANCEL_KINDS, "kind")
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['code']} is {session['status']} and"
            " cannot be cancelled",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "UPDATE experience_bookings SET status = 'cancelled',"
            " refund_cents = paid_cents, cancelled_on = ?,"
            " cancel_kind = 'session', cancel_reason = ?,"
            " updated_at = ?"
            " WHERE session_code = ?"
            " AND status IN ('reserved', 'confirmed', 'waitlisted')",
            (day, reason, now_iso(), session["code"]),
        )
        refunded = conn.execute(
            "SELECT COALESCE(SUM(refund_cents), 0)"
            " FROM experience_bookings"
            " WHERE session_code = ? AND cancel_kind = 'session'",
            (session["code"],),
        ).fetchone()
        conn.execute(
            "UPDATE experience_sessions SET status = 'cancelled',"
            " cancel_kind = ?, cancel_reason = ?, cancelled_on = ?,"
            " updated_at = ? WHERE code = ?",
            (kind, reason, day, now_iso(), session["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.session_cancelled",
            "experience_session",
            str(session["code"]),
            f"cancelled ({kind}) on {day}: {reason};"
            f" {cursor.rowcount} booking(s) refunded in full"
            f" ({int(refunded[0])} cents)",
        )
    result = get_session(store, str(session["code"]))
    result["bookings_refunded"] = cursor.rowcount
    result["refunded_cents"] = int(refunded[0])
    return result


def complete_session(
    store: Store, actor: str, session_code: str, *, on: str | None = None
) -> Row:
    session = _session_row(store, session_code)
    day = date_or_today(on, "on")
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['code']} is {session['status']} and"
            " cannot be completed",
            code="invalid_transition",
        )
    if day < str(session["session_date"]):
        raise ValidationError(
            f"session runs on {session['session_date']}; it cannot"
            f" be completed on {day}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        attended = conn.execute(
            "UPDATE experience_bookings SET status = 'attended',"
            " updated_at = ? WHERE session_code = ?"
            " AND status = 'confirmed'",
            (now_iso(), session["code"]),
        )
        expired = conn.execute(
            "UPDATE experience_bookings SET status = 'cancelled',"
            " refund_cents = paid_cents, cancelled_on = ?,"
            " cancel_kind = 'expired',"
            " cancel_reason = 'never confirmed', updated_at = ?"
            " WHERE session_code = ?"
            " AND status IN ('reserved', 'waitlisted')",
            (day, now_iso(), session["code"]),
        )
        conn.execute(
            "UPDATE experience_sessions SET status = 'completed',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), session["code"]),
        )
        store.audit(
            conn,
            actor,
            "experience.session_completed",
            "experience_session",
            str(session["code"]),
            f"completed on {day}: {attended.rowcount} attended,"
            f" {expired.rowcount} unconfirmed released",
        )
    result = get_session(store, str(session["code"]))
    result["attended_bookings"] = attended.rowcount
    result["expired_bookings"] = expired.rowcount
    return result


def due_experiences(
    store: Store, *, as_of: str | None = None, within_days: int = 7
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=90)
    rows: list[Row] = []
    for session in list_sessions(store, status="scheduled", on_or_after=day):
        if days_between(day, str(session["session_date"])) > within_days:
            continue
        needed = required_keepers(
            int(session["seats_held"]), int(session["guests_per_keeper"])
        )
        if int(session["keepers_assigned"]) < needed:
            rows.append(
                {
                    "code": session["code"],
                    "kind": "supervision",
                    "reason": "keepers below supervision ratio",
                    "due_on": session["session_date"],
                    "detail": (
                        f"{session['seats_held']} held seats need"
                        f" {needed} keepers,"
                        f" {session['keepers_assigned']} assigned"
                    ),
                }
            )
        if session["waitlisted_guests"] and session["seats_free"]:
            rows.append(
                {
                    "code": session["code"],
                    "kind": "waitlist",
                    "reason": "waitlist beside free seats",
                    "due_on": session["session_date"],
                    "detail": (
                        f"{session['waitlisted_guests']} waitlisted"
                        f" guests, {session['seats_free']} free seats"
                    ),
                }
            )
    for booking in store.all(
        "SELECT b.code, b.status, b.paid_cents, b.total_cents,"
        " b.waiver_signed_on, s.session_date, e.waiver_required"
        " FROM experience_bookings b"
        " JOIN experience_sessions s ON s.code = b.session_code"
        " JOIN experiences e ON e.code = s.experience_code"
        " WHERE b.status = 'reserved' AND s.status = 'scheduled'"
        " AND s.session_date >= ? ORDER BY s.session_date, b.id",
        (day,),
    ):
        if days_between(day, str(booking["session_date"])) > within_days:
            continue
        missing = []
        if booking["waiver_required"] and not booking["waiver_signed_on"]:
            missing.append("waiver")
        if int(booking["paid_cents"]) < int(booking["total_cents"]):
            missing.append("payment")
        if missing:
            rows.append(
                {
                    "code": booking["code"],
                    "kind": "confirmation",
                    "reason": f"reserved booking awaiting {' and '.join(missing)}",
                    "due_on": booking["session_date"],
                    "detail": (
                        f"paid {booking['paid_cents']} of"
                        f" {booking['total_cents']} cents"
                    ),
                }
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"]), str(r["kind"])))
    return rows


def experience_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_kind = store.all(
        "SELECT e.kind AS kind,"
        " COUNT(DISTINCT e.code) AS experiences,"
        " COUNT(DISTINCT s.code) AS sessions,"
        " COUNT(DISTINCT CASE WHEN s.status = 'cancelled'"
        "   THEN s.code END) AS sessions_cancelled,"
        " COUNT(b.code) AS bookings,"
        " COALESCE(SUM(CASE WHEN b.status = 'attended'"
        "   THEN b.party_size ELSE 0 END), 0) AS guests_attended,"
        " COALESCE(SUM(CASE WHEN b.status = 'no-show'"
        "   THEN b.party_size ELSE 0 END), 0) AS guests_no_show,"
        " COALESCE(SUM(CASE WHEN b.status = 'waitlisted'"
        "   THEN b.party_size ELSE 0 END), 0) AS guests_waitlisted,"
        " COALESCE(SUM(b.paid_cents), 0) AS gross_cents,"
        " COALESCE(SUM(b.refund_cents), 0) AS refunded_cents"
        " FROM experiences e"
        " LEFT JOIN experience_sessions s"
        "   ON s.experience_code = e.code"
        " LEFT JOIN experience_bookings b ON b.session_code = s.code"
        " GROUP BY e.kind ORDER BY e.kind"
    )
    for row in by_kind:
        for key in (
            "experiences",
            "sessions",
            "sessions_cancelled",
            "bookings",
            "guests_attended",
            "guests_no_show",
            "guests_waitlisted",
            "gross_cents",
            "refunded_cents",
        ):
            row[key] = int(row[key])
        row["net_cents"] = row["gross_cents"] - row["refunded_cents"]
        row["no_show_percent"] = percent(
            row["guests_no_show"],
            row["guests_attended"] + row["guests_no_show"],
        )
    totals = {
        key: sum(int(row[key]) for row in by_kind)
        for key in (
            "experiences",
            "sessions",
            "sessions_cancelled",
            "bookings",
            "guests_attended",
            "guests_no_show",
            "guests_waitlisted",
            "gross_cents",
            "refunded_cents",
            "net_cents",
        )
    }
    return {
        "as_of": day,
        **totals,
        "no_show_percent": percent(
            totals["guests_no_show"],
            totals["guests_attended"] + totals["guests_no_show"],
        ),
        "by_kind": by_kind,
    }
