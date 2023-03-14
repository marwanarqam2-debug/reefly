"""Volunteer program: checks, rostering, hours and recognition.

Volunteers work around animals, children and the public, so who may
be rostered where is a safeguarding question before it is a rota
question:

* A volunteer starts as an ``applicant`` and becomes ``active`` only
  when the core checks (induction, safeguarding, background check)
  and every check their role requires are passed and unexpired.
  Roles add their own requirements: divers need a dive certificate
  and first aid, animal-care volunteers need animal-handling
  training, retail volunteers need food hygiene, and so on.
* Checks and training are dated records with expiry. The latest
  passed record of each kind governs; a failed safeguarding or
  background check suspends an active volunteer immediately.
* A shift is rostered to an exhibit and/or an event, always under a
  named active keeper as supervisor. Rostering re-checks eligibility
  *on the shift date* -- a check that expires the week before the
  shift blocks it today -- and refuses clashes with the volunteer's
  other shifts, weeks over their hour cap, events on another day or
  cancelled, and supervisors already watching too many volunteers at
  once. Suspended and inactive volunteers cannot be rostered.
* Shift needs state how many volunteers of a role a day actually
  wants; rostering against a need must match it and cannot overfill
  it, so unfilled needs surface in the report instead of being
  discovered on the morning.
* Hours are logged by completing a shift (never more than the shift
  length) and accumulate towards recognition milestones that must be
  earned before they can be awarded.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.events import get_event
from reefly.exhibits import get_exhibit
from reefly.keepers import get_keeper
from reefly.store import Row, Store, require_row
from reefly.values import (
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)
from reefly.visitors import EMAIL_RE

ROLES = (
    "guide",
    "educator",
    "animal-care",
    "diver",
    "gardener",
    "retail",
    "admin",
    "other",
)
STATUSES = ("applicant", "active", "inactive", "suspended")
CHECK_KINDS = (
    "induction",
    "safeguarding",
    "background-check",
    "first-aid",
    "dive-cert",
    "animal-handling",
    "food-hygiene",
    "manual-handling",
)
# Checks every volunteer needs, whatever the role.
CORE_REQUIREMENTS = ("induction", "safeguarding", "background-check")
# Extra checks a role adds on top of the core.
ROLE_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "guide": (),
    "educator": (),
    "animal-care": ("animal-handling",),
    "diver": ("dive-cert", "first-aid"),
    "gardener": ("manual-handling",),
    "retail": ("food-hygiene",),
    "admin": (),
    "other": (),
}
# Kinds that never expire; everything else must carry an expiry date.
NON_EXPIRING = ("induction",)
# A failed record of one of these suspends an active volunteer.
SUSPENDING_KINDS = ("safeguarding", "background-check")
SHIFT_STATUSES = ("rostered", "completed", "cancelled", "no-show")
MILESTONES = (50, 100, 250, 500, 1000, 2000)
# One keeper can supervise at most this many volunteers at once.
MAX_PER_SUPERVISOR = 8

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applicant": ("active", "inactive"),
    "active": ("inactive", "suspended"),
    "inactive": ("active",),
    "suspended": ("active", "inactive"),
}


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def requirements_for(role: str) -> tuple[str, ...]:
    """Every check kind a role needs, core first, without duplicates."""
    role = validate_choice(role, ROLES, "role")
    seen: list[str] = []
    for kind in CORE_REQUIREMENTS + ROLE_REQUIREMENTS[role]:
        if kind not in seen:
            seen.append(kind)
    return tuple(seen)


# -- volunteers ---------------------------------------------------------------


def _total_hours(store: Store, volunteer_code: str) -> float:
    row = require_row(
        store.one(
            "SELECT COALESCE(SUM(hours_logged), 0) AS hours"
            " FROM volunteer_shifts WHERE volunteer_code = ?"
            " AND status = 'completed'",
            (volunteer_code,),
        )
    )
    return round(float(row["hours"]), 2)


def _volunteer_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    code = str(row["code"])
    reference = as_of or today_iso()
    row["total_hours"] = _total_hours(store, code)
    counts = {
        str(r["status"]): int(r["n"])
        for r in store.all(
            "SELECT status, COUNT(*) AS n FROM volunteer_shifts"
            " WHERE volunteer_code = ? GROUP BY status",
            (code,),
        )
    }
    row["shifts_completed"] = counts.get("completed", 0)
    row["shifts_rostered"] = counts.get("rostered", 0)
    row["shifts_no_show"] = counts.get("no-show", 0)
    row["checks"] = check_summary(store, code, on=reference)
    row["eligibility_problems"] = eligibility_problems(
        store, row, str(row["role"]), reference
    )
    row["eligible"] = not row["eligibility_problems"]
    awarded = {
        int(r["milestone_hours"])
        for r in store.all(
            "SELECT milestone_hours FROM volunteer_recognitions"
            " WHERE volunteer_code = ?",
            (code,),
        )
    }
    row["recognitions"] = sorted(awarded)
    row["pending_recognitions"] = [
        m for m in MILESTONES if row["total_hours"] >= m and m not in awarded
    ]
    row["next_milestone_hours"] = next(
        (m for m in MILESTONES if row["total_hours"] < m), None
    )
    return row


def get_volunteer(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "volunteer code")
    row = store.one("SELECT * FROM volunteers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"volunteer {code} does not exist", code="volunteer_not_found"
        )
    return _volunteer_extras(store, row, as_of=as_of)


def _raw_volunteer(store: Store, code: str) -> Row:
    code = validate_code(code, "volunteer code")
    row = store.one("SELECT * FROM volunteers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"volunteer {code} does not exist", code="volunteer_not_found"
        )
    return row


def create_volunteer(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    role: str = "guide",
    email: str = "",
    phone: str = "",
    joined_on: str | None = None,
    max_weekly_hours: float = 20.0,
    emergency_contact: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "volunteer code")
    name = validate_text(name, "name")
    role = validate_choice(role, ROLES, "role")
    email = optional_text(email, "email", max_len=120)
    if email and not EMAIL_RE.match(email):
        raise ValidationError(
            f"email {email!r} is not a valid address", code="invalid_email"
        )
    phone = optional_text(phone, "phone", max_len=40)
    joined = _date_or_today(joined_on, "joined_on")
    cap = validate_float(max_weekly_hours, "max_weekly_hours", minimum=1, maximum=60)
    emergency_contact = optional_text(
        emergency_contact, "emergency_contact", max_len=120
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM volunteers WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"volunteer {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO volunteers (code, name, email, phone, role,"
            " status, joined_on, max_weekly_hours, emergency_contact,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'applicant', ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                email,
                phone,
                role,
                joined,
                cap,
                emergency_contact,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(conn, actor, "create", "volunteer", code, f"{name} ({role})")
    return get_volunteer(store, code)


def list_volunteers(
    store: Store,
    *,
    status: str | None = None,
    role: str | None = None,
    eligible_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM volunteers WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, STATUSES, "status"))
    if role:
        sql += " AND role = ?"
        params.append(validate_choice(role, ROLES, "role"))
    sql += " ORDER BY code"
    rows = [
        _volunteer_extras(store, row, as_of=as_of)
        for row in store.all(sql, tuple(params))
    ]
    if eligible_only:
        rows = [r for r in rows if r["eligible"]]
    return rows


def set_volunteer_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        volunteer = _raw_volunteer(store, code)
        current = str(volunteer["status"])
        if status == current:
            raise ConflictError(
                f"volunteer {code} is already {status}", code="no_change"
            )
        if status not in _TRANSITIONS[current]:
            raise ConflictError(
                f"a {current} volunteer cannot become {status}",
                code="invalid_status_transition",
            )
        if status == "suspended" and not reason:
            raise ValidationError(
                "suspending a volunteer needs a reason",
                code="reason_required",
            )
        if current == "suspended" and status == "active" and not reason:
            raise ValidationError(
                "reinstating a suspended volunteer needs a reason",
                code="reason_required",
            )
        if status == "active":
            problems = _check_problems(
                store, str(volunteer["code"]), str(volunteer["role"]), day
            )
            if problems:
                raise ConflictError(
                    f"volunteer {code} cannot be activated:" f" {'; '.join(problems)}",
                    code="checks_incomplete",
                )
        conn.execute(
            "UPDATE volunteers SET status = ?, status_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (status, reason, now_iso(), volunteer["code"]),
        )
        store.audit(
            conn,
            actor,
            f"volunteer-{status}",
            "volunteer",
            str(volunteer["code"]),
            reason or f"{current} -> {status}",
        )
    return get_volunteer(store, code, as_of=day)


# -- checks and training ------------------------------------------------------


def _latest_passed(store: Store, volunteer_code: str, kind: str) -> Row | None:
    return store.one(
        "SELECT * FROM volunteer_checks WHERE volunteer_code = ?"
        " AND kind = ? AND outcome = 'passed'"
        " ORDER BY completed_on DESC, id DESC LIMIT 1",
        (volunteer_code, kind),
    )


def _check_problems(store: Store, volunteer_code: str, role: str, on: str) -> list[str]:
    problems: list[str] = []
    for kind in requirements_for(role):
        latest = _latest_passed(store, volunteer_code, kind)
        if latest is None:
            problems.append(f"no passed {kind} check")
        elif str(latest["completed_on"]) > on:
            problems.append(
                f"{kind} check is dated {latest['completed_on']}," f" after {on}"
            )
        elif latest["expires_on"] and str(latest["expires_on"]) < on:
            problems.append(f"{kind} check expired on {latest['expires_on']}")
    return problems


def eligibility_problems(store: Store, volunteer: Row, role: str, on: str) -> list[str]:
    """Why ``volunteer`` may not work ``role`` on ``on``; empty is fine."""
    problems: list[str] = []
    if volunteer["status"] != "active":
        problems.append(f"volunteer is {volunteer['status']}, not active")
    problems.extend(_check_problems(store, str(volunteer["code"]), role, on))
    return problems


def check_summary(store: Store, volunteer_code: str, *, on: str) -> list[Row]:
    volunteer = _raw_volunteer(store, volunteer_code)
    summary: list[Row] = []
    for kind in CHECK_KINDS:
        latest = _latest_passed(store, str(volunteer["code"]), kind)
        required = kind in requirements_for(str(volunteer["role"]))
        if latest is None:
            state = "missing" if required else "not-held"
            summary.append(
                {
                    "kind": kind,
                    "required": required,
                    "state": state,
                    "completed_on": None,
                    "expires_on": None,
                }
            )
            continue
        expires = latest["expires_on"]
        if expires and str(expires) < on:
            state = "expired"
        elif (
            expires
            and (date.fromisoformat(str(expires)) - date.fromisoformat(on)).days <= 30
        ):
            state = "expiring-soon"
        else:
            state = "valid"
        summary.append(
            {
                "kind": kind,
                "required": required,
                "state": state,
                "completed_on": latest["completed_on"],
                "expires_on": expires,
            }
        )
    return summary


def record_check(
    store: Store,
    actor: str,
    volunteer_code: str,
    *,
    kind: str,
    outcome: str = "passed",
    completed_on: str | None = None,
    expires_on: str | None = None,
    reference: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, CHECK_KINDS, "kind")
    outcome = validate_choice(outcome, ("passed", "failed"), "outcome")
    completed = _date_or_today(completed_on, "completed_on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    if kind in NON_EXPIRING and expires is not None:
        raise ValidationError(
            f"a {kind} check does not expire; drop expires_on",
            code="check_never_expires",
        )
    if kind not in NON_EXPIRING and outcome == "passed" and expires is None:
        raise ValidationError(
            f"a passed {kind} check needs an expiry date",
            code="expiry_required",
        )
    if expires is not None and expires <= completed:
        raise ValidationError(
            "expires_on must be after completed_on", code="invalid_range"
        )
    reference = optional_text(reference, "reference", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        volunteer = _raw_volunteer(store, volunteer_code)
        cursor = conn.execute(
            "INSERT INTO volunteer_checks (volunteer_code, kind,"
            " outcome, completed_on, expires_on, reference, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                volunteer["code"],
                kind,
                outcome,
                completed,
                expires,
                reference,
                notes,
                now_iso(),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            f"check-{outcome}",
            "volunteer",
            str(volunteer["code"]),
            f"{kind} {outcome}" + (f", expires {expires}" if expires else ""),
        )
        suspended = False
        if (
            outcome == "failed"
            and kind in SUSPENDING_KINDS
            and volunteer["status"] == "active"
        ):
            conn.execute(
                "UPDATE volunteers SET status = 'suspended',"
                " status_reason = ?, updated_at = ? WHERE code = ?",
                (
                    f"failed {kind} check on {completed}",
                    now_iso(),
                    volunteer["code"],
                ),
            )
            store.audit(
                conn,
                actor,
                "volunteer-suspended",
                "volunteer",
                str(volunteer["code"]),
                f"failed {kind} check",
            )
            suspended = True
    row = require_row(
        store.one("SELECT * FROM volunteer_checks WHERE id = ?", (check_id,))
    )
    row["volunteer_suspended"] = suspended
    return row


def list_checks(store: Store, volunteer_code: str) -> list[Row]:
    volunteer = _raw_volunteer(store, volunteer_code)
    return store.all(
        "SELECT * FROM volunteer_checks WHERE volunteer_code = ?"
        " ORDER BY completed_on, id",
        (volunteer["code"],),
    )


def expiring_checks(
    store: Store, *, within_days: int = 30, as_of: str | None = None
) -> list[Row]:
    """Latest passed checks expiring inside the window (or already out)."""
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=3650)
    reference = _date_or_today(as_of, "as_of")
    horizon = (date.fromisoformat(reference) + timedelta(days=within_days)).isoformat()
    rows = store.all(
        "SELECT vc.*, v.name AS volunteer_name, v.status AS"
        " volunteer_status, v.role AS volunteer_role"
        " FROM volunteer_checks vc"
        " JOIN volunteers v ON v.code = vc.volunteer_code"
        " WHERE vc.outcome = 'passed' AND vc.expires_on IS NOT NULL"
        " AND vc.expires_on <= ?"
        " AND v.status IN ('applicant', 'active')"
        " AND vc.id = (SELECT id FROM volunteer_checks newer"
        "   WHERE newer.volunteer_code = vc.volunteer_code"
        "   AND newer.kind = vc.kind AND newer.outcome = 'passed'"
        "   ORDER BY newer.completed_on DESC, newer.id DESC LIMIT 1)"
        " ORDER BY vc.expires_on, vc.volunteer_code",
        (horizon,),
    )
    for row in rows:
        row["days_until_expiry"] = (
            date.fromisoformat(str(row["expires_on"])) - date.fromisoformat(reference)
        ).days
        row["required"] = str(row["kind"]) in requirements_for(
            str(row["volunteer_role"])
        )
    return rows


# -- shift needs --------------------------------------------------------------


def _validate_window(
    shift_date: str, start_time: str, end_time: str
) -> tuple[str, int, int]:
    day = parse_date(shift_date, "shift_date")
    start = parse_time_minutes(start_time, "start_time")
    end = parse_time_minutes(end_time, "end_time")
    if end <= start:
        raise ValidationError("end_time must be after start_time", code="invalid_range")
    return day, start, end


def _require_supervisor(store: Store, keeper_code: str) -> Row:
    keeper = get_keeper(store, keeper_code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"supervisor {keeper['code']} is {keeper['status']} and"
            " cannot supervise volunteers",
            code="supervisor_not_active",
        )
    return keeper


def _validate_place(
    store: Store,
    exhibit_code: str | None,
    event_code: str | None,
    shift_date: str,
    start: int,
    end: int,
) -> tuple[Row | None, Row | None]:
    if not exhibit_code and not event_code:
        raise ValidationError(
            "a volunteer shift belongs to an exhibit, an event, or both",
            code="place_required",
        )
    exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
    if exhibit is not None and exhibit["status"] == "closed":
        raise ConflictError(
            f"exhibit {exhibit['code']} is closed", code="exhibit_closed"
        )
    event = get_event(store, event_code) if event_code else None
    if event is not None:
        if event["status"] == "cancelled":
            raise ConflictError(
                f"event {event['code']} is cancelled",
                code="event_cancelled",
            )
        if str(event["event_date"]) != shift_date:
            raise ConflictError(
                f"event {event['code']} runs on {event['event_date']},"
                f" not {shift_date}",
                code="event_date_mismatch",
            )
        if exhibit is not None and event["exhibit_code"] not in (
            None,
            exhibit["code"],
        ):
            raise ConflictError(
                f"event {event['code']} is in exhibit"
                f" {event['exhibit_code']}, not {exhibit['code']}",
                code="event_exhibit_mismatch",
            )
        event_start = parse_time_minutes(str(event["start_time"]), "start_time")
        event_end = event_start + int(event["duration_minutes"])
        # Volunteers arrive early and clear up afterwards, but a shift
        # that does not touch the event window is a rota mistake.
        if end <= event_start - 60 or start >= event_end + 60:
            raise ConflictError(
                f"shift {format_minutes(start)}-{format_minutes(end)}"
                f" does not overlap event {event['code']}"
                f" ({format_minutes(event_start)}-"
                f"{format_minutes(min(event_end, 1439))})",
                code="shift_outside_event",
            )
    return exhibit, event


def _need_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    filled = int(
        require_row(
            store.one(
                "SELECT COUNT(*) AS n FROM volunteer_shifts"
                " WHERE need_code = ?"
                " AND status IN ('rostered', 'completed')",
                (row["code"],),
            )
        )["n"]
    )
    row["filled"] = filled
    row["unfilled"] = max(0, int(row["slots"]) - filled)
    row["start_time"] = format_minutes(int(row["start_minutes"]))
    row["end_time"] = format_minutes(int(row["end_minutes"]))
    return row


def get_need(store: Store, code: str) -> Row:
    code = validate_code(code, "need code")
    row = store.one("SELECT * FROM volunteer_shift_needs WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"volunteer shift need {code} does not exist",
            code="need_not_found",
        )
    return _need_extras(store, row)


def create_need(
    store: Store,
    actor: str,
    *,
    code: str,
    role: str,
    supervisor_keeper_code: str,
    shift_date: str,
    start_time: str,
    end_time: str,
    exhibit_code: str | None = None,
    event_code: str | None = None,
    slots: int = 1,
    notes: str = "",
) -> Row:
    code = validate_code(code, "need code")
    role = validate_choice(role, ROLES, "role")
    slots = validate_int(slots, "slots", minimum=1, maximum=100)
    day, start, end = _validate_window(shift_date, start_time, end_time)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM volunteer_shift_needs WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"volunteer shift need {code} already exists",
                code="duplicate",
            )
        supervisor = _require_supervisor(store, supervisor_keeper_code)
        exhibit, event = _validate_place(
            store, exhibit_code, event_code, day, start, end
        )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO volunteer_shift_needs (code, role,"
            " exhibit_code, event_code, supervisor_keeper_code,"
            " shift_date, start_minutes, end_minutes, slots, status,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
            (
                code,
                role,
                exhibit["code"] if exhibit else None,
                event["code"] if event else None,
                supervisor["code"],
                day,
                start,
                end,
                slots,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "volunteer_shift_need",
            code,
            f"{slots} x {role} on {day}",
        )
    return get_need(store, code)


def list_needs(
    store: Store,
    *,
    on: str | None = None,
    status: str | None = None,
    unfilled_only: bool = False,
    from_date: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM volunteer_shift_needs WHERE 1 = 1"
    params: list[object] = []
    if on:
        sql += " AND shift_date = ?"
        params.append(parse_date(on, "on"))
    if from_date:
        sql += " AND shift_date >= ?"
        params.append(parse_date(from_date, "from_date"))
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, ("open", "cancelled"), "status"))
    sql += " ORDER BY shift_date, start_minutes, code"
    rows = [_need_extras(store, r) for r in store.all(sql, tuple(params))]
    if unfilled_only:
        rows = [r for r in rows if r["status"] == "open" and r["unfilled"] > 0]
    return rows


def cancel_need(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        need = get_need(store, code)
        if need["status"] == "cancelled":
            raise ConflictError(
                f"shift need {code} is already cancelled", code="no_change"
            )
        cursor = conn.execute(
            "UPDATE volunteer_shifts SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE need_code = ?"
            " AND status = 'rostered'",
            (f"need cancelled: {reason}", now_iso(), need["code"]),
        )
        released = cursor.rowcount
        conn.execute(
            "UPDATE volunteer_shift_needs SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), need["code"]),
        )
        store.audit(
            conn,
            actor,
            "cancel",
            "volunteer_shift_need",
            str(need["code"]),
            f"{reason}; {released} rostered shift(s) released",
        )
    result = get_need(store, code)
    result["shifts_released"] = released
    return result


# -- rostering ----------------------------------------------------------------


def _shift_extras(row: Row) -> Row:
    row = dict(row)
    row["start_time"] = format_minutes(int(row["start_minutes"]))
    row["end_time"] = format_minutes(int(row["end_minutes"]))
    row["scheduled_hours"] = round(
        (int(row["end_minutes"]) - int(row["start_minutes"])) / 60, 2
    )
    return row


def get_shift(store: Store, shift_id: int) -> Row:
    shift_id = validate_int(shift_id, "shift_id", minimum=1)
    row = store.one(
        "SELECT vs.*, v.name AS volunteer_name FROM volunteer_shifts vs"
        " JOIN volunteers v ON v.code = vs.volunteer_code"
        " WHERE vs.id = ?",
        (shift_id,),
    )
    if row is None:
        raise NotFoundError(
            f"volunteer shift {shift_id} does not exist",
            code="shift_not_found",
        )
    return _shift_extras(row)


def list_shifts(
    store: Store,
    *,
    volunteer_code: str | None = None,
    on: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
    event_code: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT vs.*, v.name AS volunteer_name FROM volunteer_shifts vs"
        " JOIN volunteers v ON v.code = vs.volunteer_code WHERE 1 = 1"
    )
    params: list[object] = []
    if volunteer_code:
        sql += " AND vs.volunteer_code = ?"
        params.append(validate_code(volunteer_code, "volunteer code"))
    if on:
        sql += " AND vs.shift_date = ?"
        params.append(parse_date(on, "on"))
    if status:
        sql += " AND vs.status = ?"
        params.append(validate_choice(status, SHIFT_STATUSES, "status"))
    if exhibit_code:
        sql += " AND vs.exhibit_code = ?"
        params.append(validate_code(exhibit_code, "exhibit code"))
    if event_code:
        sql += " AND vs.event_code = ?"
        params.append(validate_code(event_code, "event code"))
    sql += " ORDER BY vs.shift_date, vs.start_minutes, vs.id"
    return [_shift_extras(r) for r in store.all(sql, tuple(params))]


def _week_hours(store: Store, volunteer_code: str, day: str) -> float:
    parsed = date.fromisoformat(day)
    monday = parsed - timedelta(days=parsed.weekday())
    sunday = monday + timedelta(days=6)
    row = require_row(
        store.one(
            "SELECT COALESCE(SUM(CASE WHEN status = 'completed'"
            " THEN hours_logged ELSE (end_minutes - start_minutes)"
            " / 60.0 END), 0) AS hours FROM volunteer_shifts"
            " WHERE volunteer_code = ?"
            " AND status IN ('rostered', 'completed')"
            " AND shift_date BETWEEN ? AND ?",
            (volunteer_code, monday.isoformat(), sunday.isoformat()),
        )
    )
    return float(row["hours"])


def roster_shift(
    store: Store,
    actor: str,
    volunteer_code: str,
    *,
    supervisor_keeper_code: str,
    shift_date: str,
    start_time: str,
    end_time: str,
    role: str | None = None,
    exhibit_code: str | None = None,
    event_code: str | None = None,
    need_code: str | None = None,
    notes: str = "",
) -> Row:
    day, start, end = _validate_window(shift_date, start_time, end_time)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        volunteer = _raw_volunteer(store, volunteer_code)
        shift_role = (
            validate_choice(role, ROLES, "role") if role else str(volunteer["role"])
        )
        supervisor = _require_supervisor(store, supervisor_keeper_code)
        need = None
        if need_code:
            need = get_need(store, need_code)
            if need["status"] != "open":
                raise ConflictError(
                    f"shift need {need_code} is {need['status']}",
                    code="need_not_open",
                )
            mismatches = []
            if need["role"] != shift_role:
                mismatches.append(f"role {need['role']}")
            if str(need["shift_date"]) != day:
                mismatches.append(f"date {need['shift_date']}")
            if int(need["start_minutes"]) != start or int(need["end_minutes"]) != end:
                mismatches.append(f"time {need['start_time']}-{need['end_time']}")
            if need["supervisor_keeper_code"] != supervisor["code"]:
                mismatches.append(f"supervisor {need['supervisor_keeper_code']}")
            if exhibit_code and need["exhibit_code"] != validate_code(
                exhibit_code, "exhibit code"
            ):
                mismatches.append(f"exhibit {need['exhibit_code']}")
            if event_code and need["event_code"] != validate_code(
                event_code, "event code"
            ):
                mismatches.append(f"event {need['event_code']}")
            if mismatches:
                raise ConflictError(
                    f"shift does not match need {need_code}:"
                    f" {'; '.join(mismatches)}",
                    code="need_mismatch",
                )
            if int(need["unfilled"]) < 1:
                raise ConflictError(
                    f"shift need {need_code} is already filled"
                    f" ({need['filled']}/{need['slots']})",
                    code="need_filled",
                )
            exhibit_code = exhibit_code or (
                str(need["exhibit_code"]) if need["exhibit_code"] else None
            )
            event_code = event_code or (
                str(need["event_code"]) if need["event_code"] else None
            )
        exhibit, event = _validate_place(
            store, exhibit_code, event_code, day, start, end
        )
        problems = eligibility_problems(store, volunteer, shift_role, day)
        if problems:
            raise ConflictError(
                f"volunteer {volunteer['code']} cannot be rostered"
                f" as {shift_role} on {day}: {'; '.join(problems)}",
                code="volunteer_not_eligible",
            )
        clash = store.one(
            "SELECT id, start_minutes, end_minutes FROM volunteer_shifts"
            " WHERE volunteer_code = ? AND shift_date = ?"
            " AND status IN ('rostered', 'completed')"
            " AND start_minutes < ? AND end_minutes > ?",
            (volunteer["code"], day, end, start),
        )
        if clash:
            raise ConflictError(
                f"volunteer {volunteer['code']} already has shift"
                f" {clash['id']} on {day}"
                f" {format_minutes(int(clash['start_minutes']))}-"
                f"{format_minutes(int(clash['end_minutes']))}",
                code="shift_clash",
            )
        hours = (end - start) / 60
        week = _week_hours(store, str(volunteer["code"]), day)
        if week + hours > float(volunteer["max_weekly_hours"]):
            raise ConflictError(
                f"volunteer {volunteer['code']} would reach"
                f" {week + hours:.1f} hours that week, over their"
                f" {float(volunteer['max_weekly_hours']):g} hour cap",
                code="weekly_hours_cap",
            )
        supervised = int(
            require_row(
                store.one(
                    "SELECT COUNT(*) AS n FROM volunteer_shifts"
                    " WHERE supervisor_keeper_code = ?"
                    " AND shift_date = ? AND status = 'rostered'"
                    " AND start_minutes < ? AND end_minutes > ?",
                    (supervisor["code"], day, end, start),
                )
            )["n"]
        )
        if supervised >= MAX_PER_SUPERVISOR:
            raise ConflictError(
                f"supervisor {supervisor['code']} already has"
                f" {supervised} volunteers rostered at that time"
                f" (max {MAX_PER_SUPERVISOR})",
                code="supervisor_capacity",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO volunteer_shifts (volunteer_code, need_code,"
            " role, exhibit_code, event_code, supervisor_keeper_code,"
            " shift_date, start_minutes, end_minutes, status, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'rostered', ?, ?, ?)",
            (
                volunteer["code"],
                need["code"] if need else None,
                shift_role,
                exhibit["code"] if exhibit else None,
                event["code"] if event else None,
                supervisor["code"],
                day,
                start,
                end,
                notes,
                stamp,
                stamp,
            ),
        )
        shift_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "roster",
            "volunteer",
            str(volunteer["code"]),
            f"{shift_role} on {day} {format_minutes(start)}-"
            f"{format_minutes(end)} under {supervisor['code']}",
        )
    return get_shift(store, shift_id)


def complete_shift(
    store: Store,
    actor: str,
    shift_id: int,
    *,
    hours: float | None = None,
    notes: str = "",
) -> Row:
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        shift = get_shift(store, shift_id)
        if shift["status"] != "rostered":
            raise ConflictError(
                f"shift {shift_id} is {shift['status']} and cannot" " be completed",
                code="invalid_shift_transition",
            )
        scheduled = float(shift["scheduled_hours"])
        logged = (
            validate_float(hours, "hours", minimum=0.25, maximum=24)
            if hours is not None
            else scheduled
        )
        if logged > scheduled:
            raise ValidationError(
                f"hours logged ({logged:g}) cannot exceed the"
                f" scheduled shift ({scheduled:g} hours)",
                code="hours_exceed_shift",
            )
        conn.execute(
            "UPDATE volunteer_shifts SET status = 'completed',"
            " hours_logged = ?,"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (logged, notes, notes, now_iso(), shift_id),
        )
        store.audit(
            conn,
            actor,
            "shift-completed",
            "volunteer",
            str(shift["volunteer_code"]),
            f"shift {shift_id} on {shift['shift_date']}:" f" {logged:g} hours",
        )
    result = get_shift(store, shift_id)
    volunteer = get_volunteer(store, str(shift["volunteer_code"]))
    result["volunteer_total_hours"] = volunteer["total_hours"]
    result["pending_recognitions"] = volunteer["pending_recognitions"]
    return result


def _close_shift(
    store: Store,
    actor: str,
    shift_id: int,
    status: str,
    *,
    reason: str,
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    if status == "cancelled" and not reason:
        raise ValidationError(
            "cancelling a shift needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        shift = get_shift(store, shift_id)
        if shift["status"] != "rostered":
            raise ConflictError(
                f"shift {shift_id} is {shift['status']} and cannot" f" become {status}",
                code="invalid_shift_transition",
            )
        conn.execute(
            "UPDATE volunteer_shifts SET status = ?,"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (status, reason, now_iso(), shift_id),
        )
        store.audit(
            conn,
            actor,
            f"shift-{status}",
            "volunteer",
            str(shift["volunteer_code"]),
            f"shift {shift_id} on {shift['shift_date']}"
            + (f": {reason}" if reason else ""),
        )
    return get_shift(store, shift_id)


def cancel_shift(store: Store, actor: str, shift_id: int, *, reason: str) -> Row:
    return _close_shift(store, actor, shift_id, "cancelled", reason=reason)


def no_show_shift(store: Store, actor: str, shift_id: int, *, reason: str = "") -> Row:
    return _close_shift(store, actor, shift_id, "no-show", reason=reason)


# -- recognition and report ---------------------------------------------------


def award_recognition(
    store: Store,
    actor: str,
    volunteer_code: str,
    *,
    milestone_hours: int,
    on: str | None = None,
    notes: str = "",
) -> Row:
    milestone = validate_int(milestone_hours, "milestone_hours", minimum=1)
    if milestone not in MILESTONES:
        raise ValidationError(
            "milestone_hours must be one of"
            f" {', '.join(str(m) for m in MILESTONES)}",
            code="invalid_milestone",
        )
    day = _date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        volunteer = _raw_volunteer(store, volunteer_code)
        total = _total_hours(store, str(volunteer["code"]))
        if total < milestone:
            raise ConflictError(
                f"volunteer {volunteer['code']} has {total:g} hours;"
                f" the {milestone} hour milestone is not earned yet",
                code="milestone_not_earned",
            )
        if conn.execute(
            "SELECT 1 FROM volunteer_recognitions"
            " WHERE volunteer_code = ? AND milestone_hours = ?",
            (volunteer["code"], milestone),
        ).fetchone():
            raise ConflictError(
                f"volunteer {volunteer['code']} already holds the"
                f" {milestone} hour recognition",
                code="recognition_exists",
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_recognitions (volunteer_code,"
            " milestone_hours, awarded_on, awarded_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (volunteer["code"], milestone, day, actor, notes, now_iso()),
        )
        award_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "recognition",
            "volunteer",
            str(volunteer["code"]),
            f"{milestone} hour milestone at {total:g} hours",
        )
    return require_row(
        store.one("SELECT * FROM volunteer_recognitions WHERE id = ?", (award_id,))
    )


def list_recognitions(store: Store, volunteer_code: str | None = None) -> list[Row]:
    sql = (
        "SELECT vr.*, v.name AS volunteer_name"
        " FROM volunteer_recognitions vr"
        " JOIN volunteers v ON v.code = vr.volunteer_code WHERE 1 = 1"
    )
    params: list[object] = []
    if volunteer_code:
        sql += " AND vr.volunteer_code = ?"
        params.append(validate_code(volunteer_code, "volunteer code"))
    sql += " ORDER BY vr.awarded_on, vr.id"
    return store.all(sql, tuple(params))


def volunteer_report(
    store: Store, *, as_of: str | None = None, within_days: int = 30
) -> Row:
    reference = _date_or_today(as_of, "as_of")
    volunteers = list_volunteers(store, as_of=reference)
    by_status = {
        status: sum(1 for v in volunteers if v["status"] == status)
        for status in STATUSES
        if any(v["status"] == status for v in volunteers)
    }
    active_by_role = {
        role: sum(
            1 for v in volunteers if v["status"] == "active" and v["role"] == role
        )
        for role in ROLES
        if any(v["status"] == "active" and v["role"] == role for v in volunteers)
    }
    hours_by_role = {
        str(r["role"]): round(float(r["hours"]), 2)
        for r in store.all(
            "SELECT role, SUM(hours_logged) AS hours"
            " FROM volunteer_shifts WHERE status = 'completed'"
            " GROUP BY role ORDER BY role"
        )
    }
    hours_by_exhibit = {
        str(r["exhibit_code"]): round(float(r["hours"]), 2)
        for r in store.all(
            "SELECT exhibit_code, SUM(hours_logged) AS hours"
            " FROM volunteer_shifts WHERE status = 'completed'"
            " AND exhibit_code IS NOT NULL"
            " GROUP BY exhibit_code ORDER BY exhibit_code"
        )
    }
    unfilled = list_needs(store, unfilled_only=True, from_date=reference)
    completed = sum(int(v["shifts_completed"]) for v in volunteers)
    no_shows = sum(int(v["shifts_no_show"]) for v in volunteers)
    return {
        "as_of": reference,
        "volunteers_by_status": by_status,
        "active_by_role": active_by_role,
        "active_volunteers": by_status.get("active", 0),
        "eligible_volunteers": sum(1 for v in volunteers if v["eligible"]),
        "total_hours": round(sum(float(v["total_hours"]) for v in volunteers), 2),
        "hours_by_role": hours_by_role,
        "hours_by_exhibit": hours_by_exhibit,
        "shifts_completed": completed,
        "shifts_no_show": no_shows,
        "no_show_percent": percent(no_shows, completed + no_shows),
        "expiring_checks": expiring_checks(
            store, within_days=within_days, as_of=reference
        ),
        "unfilled_needs": unfilled,
        "unfilled_slots": sum(int(n["unfilled"]) for n in unfilled),
        "pending_recognitions": [
            {
                "volunteer_code": v["code"],
                "total_hours": v["total_hours"],
                "milestones": v["pending_recognitions"],
            }
            for v in volunteers
            if v["pending_recognitions"]
        ],
        "top_volunteers": [
            {"code": v["code"], "name": v["name"], "total_hours": v["total_hours"]}
            for v in sorted(volunteers, key=lambda v: -float(v["total_hours"]))[:5]
            if float(v["total_hours"]) > 0
        ],
    }
