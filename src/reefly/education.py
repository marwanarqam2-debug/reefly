"""Education programmes: sessions, group bookings, safeguarding.

A programme is a repeatable offer for an audience (school, family,
adult, accessibility group) with an age range, capacity, duration,
per-participant fee and learning outcomes. Sessions run a programme
in an exhibit, optionally tank-side, led by an educator; groups book
places on a session.

Rules that make it more than a register:

* The educator must be an active keeper in an educating role and
  cannot lead two overlapping sessions; the safeguarding lead is a
  different active keeper. Sessions sit in an open exhibit, and a
  tank-side session refuses quarantine/maintenance tanks and tanks
  with an unresolved biosecurity outbreak -- checked when scheduled
  and again at check-in.
* Bookings fit the programme's age range, keep the adult:child
  supervision ratio (at most ``max_children_per_adult`` children per
  adult, and never children without an adult), and fill the session
  to capacity before overflowing onto a waitlist that promotes in
  order when places free up. Fees freeze at booking; waitlisted
  groups owe nothing until promoted.
* A session with minors booked cannot check in without a
  safeguarding lead, and cannot check in under-ratio. Completion
  needs attendance recorded per checked-in booking (never more than
  booked); booked groups that never checked in become no-shows.
  Feedback scores land only on completed sessions.
* The due list surfaces unfilled and under-staffed upcoming
  sessions, waitlists, and sessions past their date still open.
"""

from __future__ import annotations

import math
import sqlite3

from reefly import exhibits, keepers, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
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

AUDIENCES = ("school", "family", "adult", "accessibility-group")
PROGRAMME_STATUSES = ("active", "paused", "retired")
SESSION_STATUSES = ("scheduled", "checked-in", "completed", "cancelled")
BOOKING_STATUSES = (
    "booked",
    "waitlisted",
    "checked-in",
    "completed",
    "cancelled",
    "no-show",
)
EDUCATOR_ROLES = ("educator", "senior-keeper", "manager")
SAFEGUARDING_ROLES = ("educator", "senior-keeper", "manager", "keeper")
DUE_HORIZON_DAYS = 14
UNFILLED_PERCENT = 50.0


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _programme_row(store: Store, code: str) -> Row:
    code = validate_code(code, "programme code")
    row = store.one("SELECT * FROM education_programmes WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"education programme {code} does not exist",
            code="programme_not_found",
        )
    return row


def _session_row(store: Store, session_id: int) -> Row:
    session_id = validate_int(session_id, "session id", minimum=1)
    row = store.one(
        "SELECT s.*, p.name AS programme_name, p.audience,"
        " p.age_min, p.age_max, p.fee_cents AS programme_fee_cents,"
        " p.max_children_per_adult, p.status AS programme_status"
        " FROM education_sessions s"
        " JOIN education_programmes p ON p.code = s.programme_code"
        " WHERE s.id = ?",
        (session_id,),
    )
    if row is None:
        raise NotFoundError(
            f"education session {session_id} does not exist",
            code="session_not_found",
        )
    return row


def _booking_row(store: Store, booking_id: int) -> Row:
    booking_id = validate_int(booking_id, "booking id", minimum=1)
    row = store.one(
        "SELECT b.*, s.programme_code, s.session_on, s.status AS session_status"
        " FROM education_bookings b"
        " JOIN education_sessions s ON s.id = b.session_id"
        " WHERE b.id = ?",
        (booking_id,),
    )
    if row is None:
        raise NotFoundError(
            f"education booking {booking_id} does not exist",
            code="booking_not_found",
        )
    return row


def _booked_totals(store: Store, session_id: int) -> Row:
    return require_row(
        store.one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN status IN ('booked', 'checked-in')"
            "   THEN children + adults ELSE 0 END), 0) AS party,"
            " COALESCE(SUM(CASE WHEN status IN ('booked', 'checked-in')"
            "   THEN children ELSE 0 END), 0) AS children,"
            " COALESCE(SUM(CASE WHEN status IN ('booked', 'checked-in')"
            "   THEN adults ELSE 0 END), 0) AS adults,"
            " COALESCE(SUM(CASE WHEN status = 'waitlisted'"
            "   THEN children + adults ELSE 0 END), 0) AS waitlisted_party,"
            " SUM(CASE WHEN status = 'waitlisted' THEN 1 ELSE 0 END)"
            "   AS waitlisted_groups,"
            " COALESCE(SUM(CASE WHEN status IN ('booked', 'checked-in',"
            "   'completed') THEN fee_cents ELSE 0 END), 0) AS fees_cents"
            " FROM education_bookings WHERE session_id = ?",
            (session_id,),
        ),
        "booking totals",
    )


def _enrich_session(store: Store, session: Row) -> Row:
    totals = _booked_totals(store, int(session["id"]))
    session["booked_party"] = int(totals["party"])
    session["booked_children"] = int(totals["children"])
    session["booked_adults"] = int(totals["adults"])
    session["waitlisted_party"] = int(totals["waitlisted_party"])
    session["waitlisted_groups"] = int(totals["waitlisted_groups"] or 0)
    session["fees_cents"] = int(totals["fees_cents"])
    session["places_left"] = int(session["capacity"]) - int(totals["party"])
    session["fill_percent"] = percent(
        float(totals["party"]), float(session["capacity"])
    )
    session["start_time"] = format_minutes(int(session["start_minute"]))
    session["end_time"] = format_minutes(
        int(session["start_minute"]) + int(session["duration_minutes"])
    )
    session["minors_booked"] = int(totals["children"]) > 0
    session["safeguarding_required"] = bool(
        int(totals["children"]) > 0 or (session["audience"] in ("school", "family"))
    )
    ratio = int(session["max_children_per_adult"])
    needed = math.ceil(int(totals["children"]) / ratio) if totals["children"] else 0
    session["adults_required"] = needed
    session["ratio_met"] = int(totals["adults"]) >= needed
    feedback = require_row(
        store.one(
            "SELECT COUNT(*) AS n, AVG(score) AS mean"
            " FROM education_feedback WHERE session_id = ?",
            (session["id"],),
        ),
        "feedback totals",
    )
    session["feedback_count"] = int(feedback["n"] or 0)
    session["feedback_mean"] = (
        round(float(feedback["mean"]), 2) if feedback["mean"] is not None else None
    )
    return session


def _enrich_programme(store: Store, programme: Row) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS sessions,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END)"
            "   AS scheduled"
            " FROM education_sessions WHERE programme_code = ?",
            (programme["code"],),
        ),
        "programme totals",
    )
    programme["sessions"] = int(totals["sessions"] or 0)
    programme["completed_sessions"] = int(totals["completed"] or 0)
    programme["scheduled_sessions"] = int(totals["scheduled"] or 0)
    programme["minors_expected"] = bool(
        int(programme["age_min"]) < 18 or programme["audience"] in ("school", "family")
    )
    return programme


def _check_venue(store: Store, exhibit_code: str, tank_code: str | None) -> None:
    exhibit = exhibits.get_exhibit(store, exhibit_code)
    if exhibit["status"] != "open":
        raise ConflictError(
            f"exhibit {exhibit['code']} is {exhibit['status']}; education"
            " sessions need an open gallery",
            code="exhibit_not_open",
        )
    if tank_code is not None:
        tank = tanks.get_tank(store, tank_code)
        if tank["exhibit_code"] != exhibit["code"]:
            raise ConflictError(
                f"tank {tank['code']} is in exhibit {tank['exhibit_code']},"
                f" not {exhibit['code']}",
                code="tank_exhibit_mismatch",
            )
        if tank["status"] != "active":
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']}; no tank-side"
                " session beside it",
                code="tank_not_active",
            )
        outbreak = store.one(
            "SELECT code, status FROM outbreaks WHERE tank_code = ?"
            " AND status IN ('suspected', 'confirmed', 'contained')"
            " ORDER BY code LIMIT 1",
            (tank["code"],),
        )
        if outbreak:
            raise ConflictError(
                f"tank {tank['code']} has unresolved outbreak"
                f" {outbreak['code']} ({outbreak['status']}); no"
                " tank-side session",
                code="tank_outbreak",
            )


def _check_educator(
    store: Store,
    keeper_code: str,
    *,
    session_on: str,
    start_minute: int,
    duration_minutes: int,
    exclude_session: int = 0,
) -> Row:
    keeper = _require_active_keeper(store, keeper_code, "lead education sessions")
    if keeper["role"] not in EDUCATOR_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; sessions are"
            f" led by {', '.join(EDUCATOR_ROLES)}",
            code="educator_role_required",
        )
    clash = store.one(
        "SELECT id, start_minute, duration_minutes FROM education_sessions"
        " WHERE educator_code = ? AND session_on = ?"
        " AND status IN ('scheduled', 'checked-in') AND id != ?"
        " AND start_minute < ? AND ? < start_minute + duration_minutes"
        " ORDER BY start_minute LIMIT 1",
        (
            keeper["code"],
            session_on,
            exclude_session,
            start_minute + duration_minutes,
            start_minute,
        ),
    )
    if clash:
        raise ConflictError(
            f"educator {keeper['code']} already leads session"
            f" #{clash['id']} at {format_minutes(int(clash['start_minute']))}"
            f" on {session_on}",
            code="educator_overlap",
        )
    return keeper


def _check_safeguarding(
    store: Store, keeper_code: str, educator_code: str | None
) -> Row:
    keeper = _require_active_keeper(store, keeper_code, "be safeguarding lead")
    if keeper["role"] not in SAFEGUARDING_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']} and cannot be"
            " safeguarding lead",
            code="safeguarding_role_required",
        )
    if educator_code is not None and keeper["code"] == educator_code:
        raise ConflictError(
            "the safeguarding lead must be a different person from the" " educator",
            code="safeguarding_not_independent",
        )
    return keeper


# -- programmes


def create_programme(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    audience: str,
    age_min: int,
    age_max: int,
    capacity: int,
    duration_minutes: int,
    fee_cents: int = 0,
    max_children_per_adult: int = 8,
    learning_outcomes: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "programme code")
    name = validate_text(name, "name")
    audience = validate_choice(audience, AUDIENCES, "audience")
    age_min = validate_int(age_min, "age_min", minimum=0, maximum=120)
    age_max = validate_int(age_max, "age_max", minimum=0, maximum=120)
    if age_min > age_max:
        raise ValidationError(
            f"age range {age_min}-{age_max} is reversed", code="invalid_range"
        )
    if audience == "adult" and age_min < 18:
        raise ValidationError(
            "an adult programme starts at 18 or above", code="age_range_audience"
        )
    if audience == "school" and age_max > 19:
        raise ValidationError(
            "a school programme ends at 19 or below", code="age_range_audience"
        )
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=500)
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=15, maximum=480
    )
    fee_cents = validate_int(fee_cents, "fee_cents", minimum=0)
    max_children_per_adult = validate_int(
        max_children_per_adult, "max_children_per_adult", minimum=1, maximum=30
    )
    learning_outcomes = optional_text(
        learning_outcomes, "learning_outcomes", max_len=1000
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM education_programmes WHERE code = ?", (code,)):
        raise ConflictError(
            f"education programme {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO education_programmes (code, name, audience,"
            " age_min, age_max, capacity, duration_minutes, fee_cents,"
            " max_children_per_adult, learning_outcomes, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                audience,
                age_min,
                age_max,
                capacity,
                duration_minutes,
                fee_cents,
                max_children_per_adult,
                learning_outcomes,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "education.programme_create",
            "education_programme",
            code,
            f"{audience} ages {age_min}-{age_max} capacity {capacity}",
        )
    return get_programme(store, code)


def get_programme(store: Store, code: str) -> Row:
    return _enrich_programme(store, _programme_row(store, code))


def list_programmes(
    store: Store, *, audience: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if audience is not None:
        clauses.append("audience = ?")
        params.append(validate_choice(audience, AUDIENCES, "audience"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PROGRAMME_STATUSES, "status"))
    sql = "SELECT * FROM education_programmes"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_programme(store, row) for row in store.all(sql, tuple(params))]


def set_programme_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    programme = _programme_row(store, code)
    status = validate_choice(status, PROGRAMME_STATUSES, "status")
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if programme["status"] == "retired":
        raise ConflictError(
            f"programme {programme['code']} is retired", code="invalid_transition"
        )
    if programme["status"] == status:
        raise ConflictError(
            f"programme {programme['code']} is already {status}", code="no_change"
        )
    with store.mutate(actor) as conn:
        if status == "retired":
            conn.execute(
                "UPDATE education_bookings SET status = 'cancelled',"
                " cancel_reason = ?, fee_cents = 0, updated_at = ?"
                " WHERE status IN ('booked', 'waitlisted')"
                " AND session_id IN (SELECT id FROM education_sessions"
                "   WHERE programme_code = ? AND status = 'scheduled'"
                "   AND session_on >= ?)",
                (f"programme retired: {reason}", now_iso(), programme["code"], day),
            )
            conn.execute(
                "UPDATE education_sessions SET status = 'cancelled',"
                " cancel_reason = ?, updated_at = ?"
                " WHERE programme_code = ? AND status = 'scheduled'"
                " AND session_on >= ?",
                (f"programme retired: {reason}", now_iso(), programme["code"], day),
            )
        conn.execute(
            "UPDATE education_programmes SET status = ?, updated_at = ?"
            " WHERE code = ?",
            (status, now_iso(), programme["code"]),
        )
        store.audit(
            conn,
            actor,
            "education.programme_status",
            "education_programme",
            str(programme["code"]),
            f"{programme['status']} -> {status}: {reason}",
        )
    return get_programme(store, str(programme["code"]))


# -- sessions


def schedule_session(
    store: Store,
    actor: str,
    programme_code: str,
    *,
    exhibit_code: str,
    session_on: str,
    start_time: str,
    tank_code: str | None = None,
    educator_code: str | None = None,
    safeguarding_lead_code: str | None = None,
    notes: str = "",
) -> Row:
    programme = _programme_row(store, programme_code)
    if programme["status"] != "active":
        raise ConflictError(
            f"programme {programme['code']} is {programme['status']};"
            " sessions schedule only on an active programme",
            code="programme_not_active",
        )
    day = parse_date(session_on, "session_on")
    start_minute = parse_time_minutes(start_time, "start_time")
    duration = int(programme["duration_minutes"])
    if start_minute + duration > 1440:
        raise ValidationError(
            "session would run past midnight", code="session_too_late"
        )
    exhibit = exhibits.get_exhibit(store, exhibit_code)
    tank = tanks.get_tank(store, tank_code) if tank_code else None
    _check_venue(store, str(exhibit["code"]), str(tank["code"]) if tank else None)
    educator = None
    if educator_code:
        educator = _check_educator(
            store,
            educator_code,
            session_on=day,
            start_minute=start_minute,
            duration_minutes=duration,
        )
    lead = None
    if safeguarding_lead_code:
        lead = _check_safeguarding(
            store,
            safeguarding_lead_code,
            str(educator["code"]) if educator else None,
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO education_sessions (programme_code, exhibit_code,"
            " tank_code, educator_code, safeguarding_lead_code, session_on,"
            " start_minute, duration_minutes, capacity, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                programme["code"],
                exhibit["code"],
                tank["code"] if tank else None,
                educator["code"] if educator else None,
                lead["code"] if lead else None,
                day,
                start_minute,
                duration,
                programme["capacity"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        session_id = int(require_row(cursor.lastrowid, "session id"))
        store.audit(
            conn,
            actor,
            "education.session_schedule",
            "education_programme",
            str(programme["code"]),
            f"session #{session_id} {day} {start_time} in {exhibit['code']}",
        )
    return get_session(store, session_id)


def get_session(store: Store, session_id: int) -> Row:
    return _enrich_session(store, _session_row(store, session_id))


def list_sessions(
    store: Store,
    *,
    programme_code: str | None = None,
    status: str | None = None,
    educator_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if programme_code is not None:
        clauses.append("s.programme_code = ?")
        params.append(validate_code(programme_code, "programme code"))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SESSION_STATUSES, "status"))
    if educator_code is not None:
        clauses.append("s.educator_code = ?")
        params.append(validate_code(educator_code, "educator code"))
    sql = (
        "SELECT s.*, p.name AS programme_name, p.audience, p.age_min,"
        " p.age_max, p.fee_cents AS programme_fee_cents,"
        " p.max_children_per_adult, p.status AS programme_status"
        " FROM education_sessions s"
        " JOIN education_programmes p ON p.code = s.programme_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.session_on DESC, s.start_minute DESC, s.id DESC LIMIT ?"
    params.append(limit)
    return [_enrich_session(store, row) for row in store.all(sql, tuple(params))]


def assign_session_staff(
    store: Store,
    actor: str,
    session_id: int,
    *,
    educator_code: str | None = None,
    safeguarding_lead_code: str | None = None,
) -> Row:
    session = _session_row(store, session_id)
    if session["status"] not in ("scheduled", "checked-in"):
        raise ConflictError(
            f"session {session['id']} is {session['status']}; staff"
            " assign only while it is still to run",
            code="invalid_transition",
        )
    if educator_code is None and safeguarding_lead_code is None:
        raise ValidationError(
            "name an educator and/or a safeguarding lead", code="nothing_to_assign"
        )
    educator_code = educator_code or session["educator_code"]
    lead_code = safeguarding_lead_code or session["safeguarding_lead_code"]
    educator = None
    if educator_code:
        educator = _check_educator(
            store,
            str(educator_code),
            session_on=str(session["session_on"]),
            start_minute=int(session["start_minute"]),
            duration_minutes=int(session["duration_minutes"]),
            exclude_session=int(session["id"]),
        )
    lead = None
    if lead_code:
        lead = _check_safeguarding(
            store,
            str(lead_code),
            str(educator["code"]) if educator else None,
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_sessions SET educator_code = ?,"
            " safeguarding_lead_code = ?, updated_at = ? WHERE id = ?",
            (
                educator["code"] if educator else None,
                lead["code"] if lead else None,
                now_iso(),
                session["id"],
            ),
        )
        store.audit(
            conn,
            actor,
            "education.session_assign",
            "education_programme",
            str(session["programme_code"]),
            f"session #{session['id']} educator"
            f" {educator['code'] if educator else '-'} safeguarding"
            f" {lead['code'] if lead else '-'}",
        )
    return get_session(store, int(session["id"]))


def check_in_session(
    store: Store, actor: str, session_id: int, *, on: str | None = None
) -> Row:
    session = _enrich_session(store, _session_row(store, session_id))
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['id']} is {session['status']}; only a"
            " scheduled session can check in",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day != str(session["session_on"]):
        raise ValidationError(
            f"check-in {day} is not the session date {session['session_on']}",
            code="date_order",
        )
    if not session["educator_code"]:
        raise ConflictError(
            f"session {session['id']} has no educator", code="educator_missing"
        )
    _check_educator(
        store,
        str(session["educator_code"]),
        session_on=str(session["session_on"]),
        start_minute=int(session["start_minute"]),
        duration_minutes=int(session["duration_minutes"]),
        exclude_session=int(session["id"]),
    )
    if session["minors_booked"] and not session["safeguarding_lead_code"]:
        raise ConflictError(
            f"session {session['id']} has {session['booked_children']}"
            " children booked and no safeguarding lead",
            code="safeguarding_missing",
        )
    if not session["ratio_met"]:
        raise ConflictError(
            f"session {session['id']} is under-ratio:"
            f" {session['booked_children']} children need"
            f" {session['adults_required']} adults, have"
            f" {session['booked_adults']}",
            code="ratio_not_met",
        )
    _check_venue(
        store,
        str(session["exhibit_code"]),
        str(session["tank_code"]) if session["tank_code"] else None,
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_sessions SET status = 'checked-in',"
            " checked_in_on = ?, updated_at = ? WHERE id = ?",
            (day, now_iso(), session["id"]),
        )
        store.audit(
            conn,
            actor,
            "education.session_check_in",
            "education_programme",
            str(session["programme_code"]),
            f"session #{session['id']} checked in, party" f" {session['booked_party']}",
        )
    return get_session(store, int(session["id"]))


def complete_session(
    store: Store, actor: str, session_id: int, *, on: str | None = None
) -> Row:
    session = _session_row(store, session_id)
    if session["status"] != "checked-in":
        raise ConflictError(
            f"session {session['id']} is {session['status']}; only a"
            " checked-in session can complete",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day < str(session["session_on"]):
        raise ValidationError(
            f"completion {day} is before the session {session['session_on']}",
            code="date_order",
        )
    unrecorded = store.scalar(
        "SELECT COUNT(*) FROM education_bookings WHERE session_id = ?"
        " AND status = 'checked-in' AND attended_children IS NULL",
        (session["id"],),
    )
    if unrecorded:
        raise ConflictError(
            f"{int(unrecorded)} checked-in booking(s) have no attendance"
            " recorded yet",
            code="attendance_missing",
        )
    attendance = require_row(
        store.one(
            "SELECT COALESCE(SUM(attended_children), 0) AS children,"
            " COALESCE(SUM(attended_adults), 0) AS adults"
            " FROM education_bookings WHERE session_id = ?"
            " AND status = 'checked-in'",
            (session["id"],),
        ),
        "attendance totals",
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET status = 'no-show', fee_cents = 0,"
            " updated_at = ? WHERE session_id = ? AND status = 'booked'",
            (now_iso(), session["id"]),
        )
        conn.execute(
            "UPDATE education_bookings SET status = 'completed',"
            " updated_at = ? WHERE session_id = ? AND status = 'checked-in'",
            (now_iso(), session["id"]),
        )
        conn.execute(
            "UPDATE education_bookings SET status = 'cancelled',"
            " cancel_reason = 'session completed without a place',"
            " updated_at = ? WHERE session_id = ? AND status = 'waitlisted'",
            (now_iso(), session["id"]),
        )
        conn.execute(
            "UPDATE education_sessions SET status = 'completed',"
            " completed_on = ?, attendance_children = ?,"
            " attendance_adults = ?, updated_at = ? WHERE id = ?",
            (
                day,
                int(attendance["children"]),
                int(attendance["adults"]),
                now_iso(),
                session["id"],
            ),
        )
        store.audit(
            conn,
            actor,
            "education.session_complete",
            "education_programme",
            str(session["programme_code"]),
            f"session #{session['id']} attendance"
            f" {int(attendance['children'])} children"
            f" {int(attendance['adults'])} adults",
        )
    return get_session(store, int(session["id"]))


def cancel_session(
    store: Store, actor: str, session_id: int, *, reason: str, on: str | None = None
) -> Row:
    session = _session_row(store, session_id)
    if session["status"] not in ("scheduled", "checked-in"):
        raise ConflictError(
            f"session {session['id']} is {session['status']} and cannot"
            " be cancelled",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET status = 'cancelled',"
            " cancel_reason = ?, fee_cents = 0, updated_at = ?"
            " WHERE session_id = ?"
            " AND status IN ('booked', 'waitlisted', 'checked-in')",
            (f"session cancelled: {reason}", now_iso(), session["id"]),
        )
        conn.execute(
            "UPDATE education_sessions SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), session["id"]),
        )
        store.audit(
            conn,
            actor,
            "education.session_cancel",
            "education_programme",
            str(session["programme_code"]),
            f"session #{session['id']} cancelled: {reason}",
        )
    return get_session(store, int(session["id"]))


# -- bookings


def _promote_waitlist(store: Store, conn: sqlite3.Connection, session: Row) -> None:
    """Promote waitlisted groups in order while places remain."""
    totals = _booked_totals(store, int(session["id"]))
    places = int(session["capacity"]) - int(totals["party"])
    if places <= 0:
        return
    waiting = store.all(
        "SELECT * FROM education_bookings WHERE session_id = ?"
        " AND status = 'waitlisted' ORDER BY id",
        (session["id"],),
    )
    for booking in waiting:
        party = int(booking["children"]) + int(booking["adults"])
        if party > places:
            continue
        fee = party * int(session["programme_fee_cents"])
        conn.execute(
            "UPDATE education_bookings SET status = 'booked',"
            " fee_cents = ?, updated_at = ? WHERE id = ?",
            (fee, now_iso(), booking["id"]),
        )
        places -= party


def book_group(
    store: Store,
    actor: str,
    session_id: int,
    *,
    group_name: str,
    children: int = 0,
    adults: int = 0,
    youngest_age: int | None = None,
    oldest_age: int | None = None,
    contact_email: str = "",
    booked_on: str | None = None,
    allow_waitlist: bool = True,
) -> Row:
    session = _enrich_session(store, _session_row(store, session_id))
    if session["status"] != "scheduled":
        raise ConflictError(
            f"session {session['id']} is {session['status']}; bookings"
            " take only on a scheduled session",
            code="invalid_transition",
        )
    group_name = validate_text(group_name, "group_name")
    children = validate_int(children, "children", minimum=0, maximum=500)
    adults = validate_int(adults, "adults", minimum=0, maximum=500)
    party = children + adults
    if party == 0:
        raise ValidationError("a booking needs at least one person", code="empty_party")
    audience = str(session["audience"])
    if audience in ("school", "family") and children == 0:
        raise ValidationError(
            f"a {audience} booking needs at least one child", code="children_required"
        )
    if audience == "adult" and children > 0:
        raise ValidationError(
            "an adult programme takes no children", code="children_not_allowed"
        )
    if children > 0:
        if youngest_age is None or oldest_age is None:
            raise ValidationError(
                "bookings with children need youngest and oldest ages",
                code="ages_required",
            )
        youngest_age = validate_int(youngest_age, "youngest_age", minimum=0, maximum=17)
        oldest_age = validate_int(oldest_age, "oldest_age", minimum=0, maximum=17)
        if youngest_age > oldest_age:
            raise ValidationError("age range is reversed", code="invalid_range")
        if youngest_age < int(session["age_min"]) or oldest_age > int(
            session["age_max"]
        ):
            raise ConflictError(
                f"ages {youngest_age}-{oldest_age} fall outside the"
                f" programme's {session['age_min']}-{session['age_max']}",
                code="age_out_of_range",
            )
        needed = math.ceil(children / int(session["max_children_per_adult"]))
        if adults < needed:
            raise ConflictError(
                f"{children} children need at least {needed} adult(s)"
                f" (1 per {session['max_children_per_adult']});"
                f" booking has {adults}",
                code="ratio_not_met",
            )
    else:
        youngest_age = oldest_age = None
    contact_email = optional_text(contact_email, "contact_email", max_len=200)
    if contact_email and "@" not in contact_email:
        raise ValidationError("contact_email must contain @", code="invalid_email")
    day = date_or_today(booked_on, "booked_on")
    if day > str(session["session_on"]):
        raise ValidationError(
            f"booking {day} is after the session {session['session_on']}",
            code="date_order",
        )
    if party <= int(session["places_left"]):
        status = "booked"
        fee = party * int(session["programme_fee_cents"])
    elif allow_waitlist:
        status = "waitlisted"
        fee = 0
    else:
        raise ConflictError(
            f"session {session['id']} has {session['places_left']}"
            f" place(s) left; party of {party} does not fit",
            code="session_full",
        )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO education_bookings (session_id, group_name,"
            " contact_email, children, adults, youngest_age, oldest_age,"
            " status, fee_cents, booked_on, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session["id"],
                group_name,
                contact_email,
                children,
                adults,
                youngest_age,
                oldest_age,
                status,
                fee,
                day,
                now_iso(),
                now_iso(),
            ),
        )
        booking_id = int(require_row(cursor.lastrowid, "booking id"))
        store.audit(
            conn,
            actor,
            "education.book",
            "education_programme",
            str(session["programme_code"]),
            f"{group_name} {status} on session #{session['id']}:"
            f" {children} children {adults} adults",
        )
    return get_booking(store, booking_id)


def get_booking(store: Store, booking_id: int) -> Row:
    booking = _booking_row(store, booking_id)
    booking["party"] = int(booking["children"]) + int(booking["adults"])
    return booking


def list_bookings(
    store: Store, *, session_id: int | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if session_id is not None:
        clauses.append("b.session_id = ?")
        params.append(validate_int(session_id, "session id", minimum=1))
    if status is not None:
        clauses.append("b.status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    sql = (
        "SELECT b.*, s.programme_code, s.session_on,"
        " s.status AS session_status FROM education_bookings b"
        " JOIN education_sessions s ON s.id = b.session_id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY b.session_id, b.id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["party"] = int(row["children"]) + int(row["adults"])
    return rows


def cancel_booking(
    store: Store, actor: str, booking_id: int, *, reason: str, on: str | None = None
) -> Row:
    booking = _booking_row(store, booking_id)
    if booking["status"] not in ("booked", "waitlisted"):
        raise ConflictError(
            f"booking {booking['id']} is {booking['status']} and cannot"
            " be cancelled",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    date_or_today(on, "on")
    session = _session_row(store, int(booking["session_id"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET status = 'cancelled',"
            " cancel_reason = ?, fee_cents = 0, updated_at = ? WHERE id = ?",
            (reason, now_iso(), booking["id"]),
        )
        _promote_waitlist(store, conn, session)
        store.audit(
            conn,
            actor,
            "education.booking_cancel",
            "education_programme",
            str(session["programme_code"]),
            f"booking #{booking['id']} ({booking['group_name']})"
            f" cancelled: {reason}",
        )
    return get_booking(store, int(booking["id"]))


def check_in_booking(store: Store, actor: str, booking_id: int) -> Row:
    booking = _booking_row(store, booking_id)
    if booking["status"] != "booked":
        raise ConflictError(
            f"booking {booking['id']} is {booking['status']}; only a"
            " booked group can check in",
            code="invalid_transition",
        )
    if booking["session_status"] not in ("scheduled", "checked-in"):
        raise ConflictError(
            f"session is {booking['session_status']}; no booking check-in",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET status = 'checked-in',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), booking["id"]),
        )
        store.audit(
            conn,
            actor,
            "education.booking_check_in",
            "education_programme",
            str(booking["programme_code"]),
            f"booking #{booking['id']} ({booking['group_name']}) checked in",
        )
    return get_booking(store, int(booking["id"]))


def record_attendance(
    store: Store,
    actor: str,
    booking_id: int,
    *,
    attended_children: int,
    attended_adults: int,
) -> Row:
    booking = _booking_row(store, booking_id)
    if booking["status"] != "checked-in":
        raise ConflictError(
            f"booking {booking['id']} is {booking['status']}; attendance"
            " records for checked-in groups",
            code="invalid_transition",
        )
    attended_children = validate_int(attended_children, "attended_children", minimum=0)
    attended_adults = validate_int(attended_adults, "attended_adults", minimum=0)
    if attended_children > int(booking["children"]):
        raise ValidationError(
            f"attended children {attended_children} exceeds booked"
            f" {booking['children']}",
            code="attendance_exceeds_booked",
        )
    if attended_adults > int(booking["adults"]):
        raise ValidationError(
            f"attended adults {attended_adults} exceeds booked" f" {booking['adults']}",
            code="attendance_exceeds_booked",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET attended_children = ?,"
            " attended_adults = ?, updated_at = ? WHERE id = ?",
            (attended_children, attended_adults, now_iso(), booking["id"]),
        )
        store.audit(
            conn,
            actor,
            "education.attendance",
            "education_programme",
            str(booking["programme_code"]),
            f"booking #{booking['id']} attendance {attended_children}"
            f" children {attended_adults} adults",
        )
    return get_booking(store, int(booking["id"]))


def mark_no_show(store: Store, actor: str, booking_id: int) -> Row:
    booking = _booking_row(store, booking_id)
    if booking["status"] not in ("booked", "checked-in"):
        raise ConflictError(
            f"booking {booking['id']} is {booking['status']} and cannot"
            " be a no-show",
            code="invalid_transition",
        )
    session = _session_row(store, int(booking["session_id"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE education_bookings SET status = 'no-show',"
            " fee_cents = 0, attended_children = 0, attended_adults = 0,"
            " updated_at = ? WHERE id = ?",
            (now_iso(), booking["id"]),
        )
        if session["status"] == "scheduled":
            _promote_waitlist(store, conn, session)
        store.audit(
            conn,
            actor,
            "education.no_show",
            "education_programme",
            str(session["programme_code"]),
            f"booking #{booking['id']} ({booking['group_name']}) no-show",
        )
    return get_booking(store, int(booking["id"]))


def record_feedback(
    store: Store,
    actor: str,
    session_id: int,
    *,
    score: int,
    comment: str = "",
    on: str | None = None,
) -> Row:
    session = _session_row(store, session_id)
    if session["status"] != "completed":
        raise ConflictError(
            f"session {session['id']} is {session['status']}; feedback"
            " lands only on completed sessions",
            code="invalid_transition",
        )
    score = validate_int(score, "score", minimum=1, maximum=5)
    comment = optional_text(comment, "comment", max_len=500)
    day = date_or_today(on, "on")
    if day < str(session["session_on"]):
        raise ValidationError(
            f"feedback {day} is before the session {session['session_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO education_feedback (session_id, score, comment,"
            " recorded_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (session["id"], score, comment, day, now_iso()),
        )
        feedback_id = int(require_row(cursor.lastrowid, "feedback id"))
        store.audit(
            conn,
            actor,
            "education.feedback",
            "education_programme",
            str(session["programme_code"]),
            f"session #{session['id']} feedback {score}/5",
        )
    row = require_row(
        store.one("SELECT * FROM education_feedback WHERE id = ?", (feedback_id,)),
        "feedback",
    )
    enriched = get_session(store, int(session["id"]))
    row["feedback_mean"] = enriched["feedback_mean"]
    row["feedback_count"] = enriched["feedback_count"]
    return row


# -- due list and report


def due_education(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    horizon = add_days(day, DUE_HORIZON_DAYS)
    due: list[Row] = []
    for session in list_sessions(store, limit=1000):
        code = str(session["programme_code"])
        label = f"session #{session['id']} {session['session_on']}"
        if (
            session["status"] in ("scheduled", "checked-in")
            and str(session["session_on"]) < day
        ):
            due.append(
                {
                    "code": code,
                    "kind": "session-overdue",
                    "session_id": session["id"],
                    "reason": f"{label} is {session['status']}"
                    f" {days_between(str(session['session_on']), day)}"
                    " day(s) past its date",
                    "overdue": True,
                }
            )
            continue
        if session["status"] != "scheduled":
            continue
        if not (day <= str(session["session_on"]) <= horizon):
            continue
        if not session["educator_code"]:
            due.append(
                {
                    "code": code,
                    "kind": "educator-missing",
                    "session_id": session["id"],
                    "reason": f"{label} has no educator",
                    "overdue": False,
                }
            )
        if session["safeguarding_required"] and not session["safeguarding_lead_code"]:
            due.append(
                {
                    "code": code,
                    "kind": "safeguarding-missing",
                    "session_id": session["id"],
                    "reason": f"{label} expects minors and has no" " safeguarding lead",
                    "overdue": False,
                }
            )
        if float(session["fill_percent"]) < UNFILLED_PERCENT:
            due.append(
                {
                    "code": code,
                    "kind": "session-unfilled",
                    "session_id": session["id"],
                    "reason": f"{label} is {session['fill_percent']:g}%"
                    f" full ({session['booked_party']}/{session['capacity']})",
                    "overdue": False,
                }
            )
        if not session["ratio_met"]:
            due.append(
                {
                    "code": code,
                    "kind": "ratio-not-met",
                    "session_id": session["id"],
                    "reason": f"{label} has {session['booked_children']}"
                    f" children and {session['booked_adults']} adults,"
                    f" needs {session['adults_required']}",
                    "overdue": True,
                }
            )
        if int(session["waitlisted_groups"]) > 0:
            due.append(
                {
                    "code": code,
                    "kind": "waitlist-waiting",
                    "session_id": session["id"],
                    "reason": f"{label} has {session['waitlisted_groups']}"
                    " waitlisted group(s)",
                    "overdue": False,
                }
            )
    due.sort(
        key=lambda row: (
            not row["overdue"],
            row["kind"],
            row["code"],
            row["session_id"],
        )
    )
    return due


def education_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    sessions = require_row(
        store.one(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled,"
            " SUM(CASE WHEN status IN ('scheduled', 'checked-in')"
            "   THEN 1 ELSE 0 END) AS upcoming,"
            " COALESCE(SUM(attendance_children), 0) AS att_children,"
            " COALESCE(SUM(attendance_adults), 0) AS att_adults,"
            " COALESCE(SUM(CASE WHEN status = 'completed'"
            "   THEN capacity ELSE 0 END), 0) AS completed_capacity"
            " FROM education_sessions"
            " WHERE session_on BETWEEN ? AND ?",
            (start, day),
        ),
        "session totals",
    )
    bookings = require_row(
        store.one(
            "SELECT COUNT(*) AS n,"
            " COALESCE(SUM(CASE WHEN b.status IN ('booked', 'checked-in',"
            "   'completed') THEN b.fee_cents ELSE 0 END), 0) AS fees,"
            " SUM(CASE WHEN b.status = 'no-show' THEN 1 ELSE 0 END)"
            "   AS no_shows,"
            " SUM(CASE WHEN b.status = 'waitlisted' THEN 1 ELSE 0 END)"
            "   AS waitlisted"
            " FROM education_bookings b"
            " JOIN education_sessions s ON s.id = b.session_id"
            " WHERE s.session_on BETWEEN ? AND ?",
            (start, day),
        ),
        "booking totals",
    )
    by_programme = store.all(
        "SELECT p.code AS programme_code, p.audience,"
        " COUNT(s.id) AS sessions,"
        " COALESCE(SUM(s.attendance_children + s.attendance_adults), 0)"
        "   AS attendance"
        " FROM education_programmes p"
        " LEFT JOIN education_sessions s ON s.programme_code = p.code"
        "   AND s.session_on BETWEEN ? AND ?"
        " GROUP BY p.code, p.audience ORDER BY p.code",
        (start, day),
    )
    feedback_by_programme = {
        str(row["programme_code"]): row
        for row in store.all(
            "SELECT s.programme_code, AVG(f.score) AS feedback_mean,"
            " COUNT(*) AS feedback_count"
            " FROM education_feedback f"
            " JOIN education_sessions s ON s.id = f.session_id"
            " WHERE s.session_on BETWEEN ? AND ?"
            " GROUP BY s.programme_code",
            (start, day),
        )
    }
    for row in by_programme:
        feedback = feedback_by_programme.get(str(row["programme_code"]))
        row["feedback_mean"] = (
            round(float(feedback["feedback_mean"]), 2) if feedback else None
        )
        row["feedback_count"] = int(feedback["feedback_count"]) if feedback else 0
    by_audience = store.all(
        "SELECT p.audience, COUNT(s.id) AS sessions,"
        " COALESCE(SUM(s.attendance_children + s.attendance_adults), 0)"
        "   AS attendance"
        " FROM education_programmes p"
        " LEFT JOIN education_sessions s ON s.programme_code = p.code"
        "   AND s.session_on BETWEEN ? AND ?"
        " GROUP BY p.audience ORDER BY p.audience",
        (start, day),
    )
    feedback_by_audience = {
        str(row["audience"]): row
        for row in store.all(
            "SELECT p.audience, AVG(f.score) AS feedback_mean"
            " FROM education_feedback f"
            " JOIN education_sessions s ON s.id = f.session_id"
            " JOIN education_programmes p ON p.code = s.programme_code"
            " WHERE s.session_on BETWEEN ? AND ?"
            " GROUP BY p.audience",
            (start, day),
        )
    }
    for row in by_audience:
        feedback = feedback_by_audience.get(str(row["audience"]))
        row["feedback_mean"] = (
            round(float(feedback["feedback_mean"]), 2) if feedback else None
        )
    attendance = int(sessions["att_children"]) + int(sessions["att_adults"])
    completed_capacity = int(sessions["completed_capacity"])
    booking_count = int(bookings["n"] or 0)
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "sessions": int(sessions["n"] or 0),
        "completed_sessions": int(sessions["completed"] or 0),
        "cancelled_sessions": int(sessions["cancelled"] or 0),
        "upcoming_sessions": int(sessions["upcoming"] or 0),
        "bookings": booking_count,
        "attendance_children": int(sessions["att_children"]),
        "attendance_adults": int(sessions["att_adults"]),
        "attendance": attendance,
        "fill_percent": percent(float(attendance), float(completed_capacity)),
        "fees_cents": int(bookings["fees"]),
        "no_shows": int(bookings["no_shows"] or 0),
        "no_show_percent": percent(
            float(bookings["no_shows"] or 0), float(booking_count)
        ),
        "waitlisted_groups": int(bookings["waitlisted"] or 0),
        "by_programme": by_programme,
        "by_audience": by_audience,
        "due": len(due_education(store, as_of=day)),
    }
