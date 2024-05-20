"""Guest accessibility: equipment loans, quiet sessions, assistance.

Accessibility is an operations promise, not a poster: the
wheelchair has to be there, charged, clean and not already lent
out, and the sensory-friendly hour has to actually be quiet.

* Loanable equipment (wheelchairs, strollers, sensory kits,
  hearing loops, mobility scooters) is tracked unit by unit with
  a refundable deposit, a home exhibit and a maintenance interval.
  A unit walks ``available -> on-loan -> available`` with
  ``maintenance``, ``out-of-service``, ``lost`` and ``retired``
  exits; only an available unit can be lent, and a unit overdue
  for maintenance cannot be lent until serviced.
* Loans are same-day: due back the day they go out. Returning
  late accrues a daily charge; damage adds an assessed charge;
  loss charges the full deposit. Total charges are capped at the
  deposit, and the balance of the deposit is refunded. A senior
  keeper or manager may waive the deposit up front, in which case
  charges are still recorded as owed.
* Quiet sessions (sensory-friendly hours) are scheduled per
  exhibit or venue-wide and must not clash with a public event,
  a guest-experience session or another quiet session in the
  same place -- a feeding show next door defeats the purpose.
* Assistance requests (mobility, visual, hearing, cognitive,
  other) walk ``open -> assigned -> in-progress -> completed``
  with a cancelled exit, are assigned only to active keepers,
  and complete only with a recorded outcome.
* ``access due`` surfaces overdue loans, maintenance-due units,
  unassigned or overdue assistance and upcoming quiet sessions;
  the report rolls up utilisation, charges and request outcomes.
"""

from __future__ import annotations

from reefly import exhibits, keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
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
from reefly.visitors import money_cents

EQUIPMENT_KINDS = (
    "wheelchair",
    "stroller",
    "sensory-kit",
    "hearing-loop",
    "mobility-scooter",
    "other",
)
EQUIPMENT_STATUSES = (
    "available",
    "on-loan",
    "maintenance",
    "out-of-service",
    "lost",
    "retired",
)
LOAN_STATUSES = ("active", "returned", "lost")
RETURN_CONDITIONS = ("good", "damaged", "lost")
QUIET_STATUSES = ("scheduled", "cancelled", "completed")
ASSISTANCE_KINDS = ("mobility", "visual", "hearing", "cognitive", "other")
ASSISTANCE_STATUSES = (
    "open",
    "assigned",
    "in-progress",
    "completed",
    "cancelled",
)
# Late return charge per day overdue, before the deposit cap.
LATE_CHARGE_CENTS_PER_DAY = 500
DEFAULT_MAINTENANCE_INTERVAL_DAYS = 90


def loan_charge_cents(
    *, deposit_cap_cents: int, days_late: int, damage_cents: int, lost: bool
) -> int:
    """Total charge for a loan, capped at the deposit.

    Loss always charges the whole deposit; otherwise the late
    charge plus assessed damage, never more than the deposit.
    """
    if lost:
        return deposit_cap_cents
    return min(
        deposit_cap_cents,
        max(0, days_late) * LATE_CHARGE_CENTS_PER_DAY + damage_cents,
    )


def _equipment_row(store: Store, code: str) -> Row:
    code = validate_code(code, "equipment code")
    row = store.one("SELECT * FROM access_equipment WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"access equipment {code} does not exist",
            code="equipment_not_found",
        )
    return row


def _loan_row(store: Store, code: str) -> Row:
    code = validate_code(code, "loan code")
    row = store.one(
        "SELECT l.*, e.kind AS equipment_kind, e.name AS equipment_name"
        " FROM access_loans l"
        " JOIN access_equipment e ON e.code = l.equipment_code"
        " WHERE l.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"loan {code} does not exist", code="loan_not_found")
    return row


def _quiet_row(store: Store, code: str) -> Row:
    code = validate_code(code, "quiet session code")
    row = store.one("SELECT * FROM quiet_sessions WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"quiet session {code} does not exist", code="quiet_not_found"
        )
    return row


def _assistance_row(store: Store, code: str) -> Row:
    code = validate_code(code, "assistance code")
    row = store.one("SELECT * FROM assistance_requests WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"assistance request {code} does not exist",
            code="assistance_not_found",
        )
    return row


def _maintenance_due_on(equipment: Row) -> str | None:
    if not equipment["last_maintenance_on"]:
        return None
    return add_days(
        str(equipment["last_maintenance_on"]),
        int(equipment["maintenance_interval_days"]),
    )


def _enrich_equipment(store: Store, equipment: Row, as_of: str) -> Row:
    totals = store.one(
        "SELECT COUNT(*) AS loans,"
        " COALESCE(SUM(charge_cents), 0) AS charges_cents,"
        " SUM(CASE WHEN status = 'active' AND due_on < ?"
        "     THEN 1 ELSE 0 END) AS overdue_loans"
        " FROM access_loans WHERE equipment_code = ?",
        (as_of, equipment["code"]),
    )
    equipment.update({k: int(v or 0) for k, v in (totals or {}).items()})
    equipment["maintenance_due_on"] = _maintenance_due_on(equipment)
    equipment["maintenance_overdue"] = bool(
        equipment["maintenance_due_on"]
        and str(equipment["maintenance_due_on"]) <= as_of
        and equipment["status"] == "available"
    )
    active = store.one(
        "SELECT code, guest_name, due_on FROM access_loans"
        " WHERE equipment_code = ? AND status = 'active'",
        (equipment["code"],),
    )
    equipment["active_loan"] = active["code"] if active else None
    return equipment


def create_equipment(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    name: str,
    deposit: str = "0",
    exhibit_code: str | None = None,
    maintenance_interval_days: int = DEFAULT_MAINTENANCE_INTERVAL_DAYS,
    last_maintenance_on: str | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "equipment code")
    kind = validate_choice(kind, EQUIPMENT_KINDS, "kind")
    name = validate_text(name, "name", max_len=160)
    deposit_cents = money_cents(deposit, "deposit")
    maintenance_interval_days = validate_int(
        maintenance_interval_days,
        "maintenance_interval_days",
        minimum=1,
        maximum=3650,
    )
    day = date_or_today(on, "on")
    serviced = (
        parse_date(last_maintenance_on, "last_maintenance_on")
        if last_maintenance_on
        else day
    )
    if serviced > day:
        raise ValidationError("last_maintenance_on is in the future", code="date_order")
    notes = optional_text(notes, "notes")
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    if store.one("SELECT code FROM access_equipment WHERE code = ?", (code,)):
        raise ConflictError(f"equipment {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO access_equipment (code, kind, name,"
            " deposit_cents, exhibit_code, status,"
            " maintenance_interval_days, last_maintenance_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'available', ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                name,
                deposit_cents,
                exhibit["code"] if exhibit else None,
                maintenance_interval_days,
                serviced,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "access.equipment_created",
            "access_equipment",
            code,
            f"{name} ({kind}) deposit {deposit_cents} cents",
        )
    return get_equipment(store, code, as_of=day)


def get_equipment(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    equipment = _enrich_equipment(store, _equipment_row(store, code), day)
    equipment["loans"] = store.all(
        "SELECT * FROM access_loans WHERE equipment_code = ?"
        " ORDER BY loaned_on, code",
        (equipment["code"],),
    )
    return equipment


def list_equipment(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if kind:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EQUIPMENT_KINDS, "kind"))
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, EQUIPMENT_STATUSES, "status"))
    sql = "SELECT * FROM access_equipment"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_equipment(store, row, day) for row in store.all(sql, tuple(params))]


def set_equipment_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    reason: str = "",
    on: str | None = None,
) -> Row:
    """Move a unit into maintenance / out-of-service / retired, or back.

    Returning to ``available`` from maintenance records the
    service date, restarting the maintenance interval. A unit on
    loan cannot change status behind its loan's back.
    """
    equipment = _equipment_row(store, code)
    status = validate_choice(
        status, ("available", "maintenance", "out-of-service", "retired"), "status"
    )
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    current = str(equipment["status"])
    if current == "on-loan":
        raise ConflictError(
            f"equipment {equipment['code']} is on loan; return it"
            " before changing its status",
            code="equipment_on_loan",
        )
    if current in ("lost", "retired"):
        raise ConflictError(
            f"equipment {equipment['code']} is {current} and cannot" " change status",
            code="invalid_transition",
        )
    if status == current:
        raise ConflictError(
            f"equipment {equipment['code']} is already {status}",
            code="invalid_transition",
        )
    if status in ("maintenance", "out-of-service") and not reason:
        raise ValidationError(
            f"moving equipment to {status} needs a reason",
            code="reason_required",
        )
    serviced = day if (status == "available" and current == "maintenance") else None
    with store.mutate(actor) as conn:
        if serviced:
            conn.execute(
                "UPDATE access_equipment SET status = ?,"
                " last_maintenance_on = ?, status_reason = ?,"
                " updated_at = ? WHERE code = ?",
                (status, serviced, reason, now_iso(), equipment["code"]),
            )
        else:
            conn.execute(
                "UPDATE access_equipment SET status = ?,"
                " status_reason = ?, updated_at = ? WHERE code = ?",
                (status, reason, now_iso(), equipment["code"]),
            )
        store.audit(
            conn,
            actor,
            "access.equipment_status",
            "access_equipment",
            str(equipment["code"]),
            f"{current} -> {status} on {day}" + (f": {reason}" if reason else ""),
        )
    return get_equipment(store, str(equipment["code"]), as_of=day)


def loan_equipment(
    store: Store,
    actor: str,
    equipment_code: str,
    *,
    code: str,
    guest_name: str,
    deposit_collected: str | None = None,
    deposit_waived_by: str | None = None,
    on: str | None = None,
) -> Row:
    equipment = _equipment_row(store, equipment_code)
    code = validate_code(code, "loan code")
    guest_name = validate_text(guest_name, "guest_name", max_len=160)
    day = date_or_today(on, "on")
    if equipment["status"] != "available":
        raise ConflictError(
            f"equipment {equipment['code']} is {equipment['status']}"
            " and cannot be lent",
            code="equipment_unavailable",
        )
    due = _maintenance_due_on(equipment)
    if due and due <= day:
        raise ConflictError(
            f"equipment {equipment['code']} was due maintenance on"
            f" {due}; service it before lending",
            code="maintenance_overdue",
        )
    cap = int(equipment["deposit_cents"])
    if deposit_waived_by:
        approver = keepers.require_active_keeper(
            store, deposit_waived_by, "waive an accessibility deposit"
        )
        if approver["role"] not in keepers.SENIOR_ROLES:
            raise ConflictError(
                f"keeper {approver['code']} is a {approver['role']};"
                " only a senior keeper or manager may waive a"
                " deposit",
                code="senior_required",
            )
        if deposit_collected is not None:
            raise ValidationError(
                "deposit both collected and waived", code="deposit_conflict"
            )
        collected = 0
    else:
        collected = money_cents(deposit_collected, "deposit_collected", default=cap)
        if collected != cap:
            raise ValidationError(
                f"deposit collected must equal the {cap} cent"
                " deposit (or be senior-waived)",
                code="deposit_mismatch",
            )
    if store.one("SELECT code FROM access_loans WHERE code = ?", (code,)):
        raise ConflictError(f"loan {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO access_loans (code, equipment_code,"
            " guest_name, loaned_on, due_on, status,"
            " deposit_cap_cents, deposit_collected_cents,"
            " deposit_waived_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
            (
                code,
                equipment["code"],
                guest_name,
                day,
                day,
                cap,
                collected,
                deposit_waived_by.upper() if deposit_waived_by else None,
                now_iso(),
                now_iso(),
            ),
        )
        conn.execute(
            "UPDATE access_equipment SET status = 'on-loan',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), equipment["code"]),
        )
        store.audit(
            conn,
            actor,
            "access.loan_created",
            "access_loan",
            code,
            f"{equipment['code']} lent to {guest_name} on {day},"
            f" due back same day; deposit {collected} cents"
            + (" (waived)" if deposit_waived_by else ""),
        )
    return get_loan(store, code, as_of=day)


def get_loan(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    loan = _loan_row(store, code)
    loan["days_overdue"] = (
        max(0, days_between(str(loan["due_on"]), day))
        if loan["status"] == "active"
        else max(
            0,
            days_between(
                str(loan["due_on"]), str(loan["returned_on"] or loan["due_on"])
            ),
        )
    )
    loan["deposit_refunded_cents"] = (
        max(0, int(loan["deposit_collected_cents"]) - int(loan["charge_cents"]))
        if loan["status"] != "active"
        else 0
    )
    return loan


def list_loans(
    store: Store,
    *,
    status: str | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("l.status = ?")
        params.append(validate_choice(status, LOAN_STATUSES, "status"))
    if overdue_as_of:
        clauses.append("l.status = 'active' AND l.due_on < ?")
        params.append(parse_date(overdue_as_of, "overdue_as_of"))
    sql = "SELECT l.code FROM access_loans l"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY l.loaned_on, l.code"
    day = overdue_as_of or None
    return [
        get_loan(store, str(row["code"]), as_of=day)
        for row in store.all(sql, tuple(params))
    ]


def return_loan(
    store: Store,
    actor: str,
    code: str,
    *,
    condition: str = "good",
    damage: str = "0",
    on: str | None = None,
) -> Row:
    loan = _loan_row(store, code)
    condition = validate_choice(condition, RETURN_CONDITIONS, "condition")
    damage_cents = money_cents(damage, "damage")
    day = date_or_today(on, "on")
    if loan["status"] != "active":
        raise ConflictError(
            f"loan {loan['code']} is {loan['status']} and cannot be" " returned again",
            code="invalid_transition",
        )
    if day < str(loan["loaned_on"]):
        raise ValidationError("return date is before the loan date", code="date_order")
    if condition == "good" and damage_cents:
        raise ValidationError(
            "a damage charge needs condition 'damaged'",
            code="damage_mismatch",
        )
    days_late = max(0, days_between(str(loan["due_on"]), day))
    charge = loan_charge_cents(
        deposit_cap_cents=int(loan["deposit_cap_cents"]),
        days_late=days_late,
        damage_cents=damage_cents,
        lost=condition == "lost",
    )
    loan_status = "lost" if condition == "lost" else "returned"
    equipment_status = {
        "good": "available",
        "damaged": "maintenance",
        "lost": "lost",
    }[condition]
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE access_loans SET status = ?, returned_on = ?,"
            " return_condition = ?, damage_cents = ?,"
            " charge_cents = ?, updated_at = ? WHERE code = ?",
            (
                loan_status,
                day,
                condition,
                damage_cents,
                charge,
                now_iso(),
                loan["code"],
            ),
        )
        conn.execute(
            "UPDATE access_equipment SET status = ?,"
            " status_reason = ?, updated_at = ? WHERE code = ?",
            (
                equipment_status,
                f"returned {condition} on loan {loan['code']}"
                if condition != "good"
                else "",
                now_iso(),
                loan["equipment_code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "access.loan_returned",
            "access_loan",
            str(loan["code"]),
            f"returned {condition} on {day}, {days_late} day(s)"
            f" late; charge {charge} cents capped at deposit"
            f" {loan['deposit_cap_cents']}",
        )
    result = get_loan(store, str(loan["code"]), as_of=day)
    result["equipment_status"] = equipment_status
    return result


def _overlaps(start_a: int, duration_a: int, start_b: int, duration_b: int) -> bool:
    return start_a < start_b + duration_b and start_b < start_a + duration_a


def _same_place(
    exhibit_a: object, exhibit_b: object, *, venue_wide_clashes: bool
) -> bool:
    if exhibit_a is None or exhibit_b is None:
        return venue_wide_clashes
    return exhibit_a == exhibit_b


def _check_quiet_clashes(
    store: Store,
    *,
    exhibit_code: str | None,
    session_date: str,
    start_minutes: int,
    duration_minutes: int,
) -> None:
    for event in store.all(
        "SELECT code, start_time, duration_minutes, exhibit_code"
        " FROM events WHERE event_date = ? AND status = 'scheduled'",
        (session_date,),
    ):
        if _same_place(
            exhibit_code, event["exhibit_code"], venue_wide_clashes=True
        ) and _overlaps(
            start_minutes,
            duration_minutes,
            parse_time_minutes(str(event["start_time"])),
            int(event["duration_minutes"]),
        ):
            raise ConflictError(
                f"quiet session overlaps event {event['code']} at"
                f" {event['start_time']}; it would not be quiet",
                code="quiet_clash",
            )
    for session in store.all(
        "SELECT s.code, s.start_time, e.duration_minutes,"
        " s.exhibit_code FROM experience_sessions s"
        " JOIN experiences e ON e.code = s.experience_code"
        " WHERE s.session_date = ? AND s.status = 'scheduled'",
        (session_date,),
    ):
        if _same_place(
            exhibit_code, session["exhibit_code"], venue_wide_clashes=True
        ) and _overlaps(
            start_minutes,
            duration_minutes,
            parse_time_minutes(str(session["start_time"])),
            int(session["duration_minutes"]),
        ):
            raise ConflictError(
                f"quiet session overlaps experience session"
                f" {session['code']} at {session['start_time']}",
                code="quiet_clash",
            )
    for quiet in store.all(
        "SELECT code, start_time, duration_minutes, exhibit_code"
        " FROM quiet_sessions"
        " WHERE session_date = ? AND status = 'scheduled'",
        (session_date,),
    ):
        if _same_place(
            exhibit_code, quiet["exhibit_code"], venue_wide_clashes=True
        ) and _overlaps(
            start_minutes,
            duration_minutes,
            parse_time_minutes(str(quiet["start_time"])),
            int(quiet["duration_minutes"]),
        ):
            raise ConflictError(
                f"quiet session overlaps quiet session"
                f" {quiet['code']} at {quiet['start_time']}",
                code="quiet_clash",
            )


def schedule_quiet_session(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    session_date: str,
    start_time: str,
    duration_minutes: int = 60,
    capacity: int = 50,
    exhibit_code: str | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "quiet session code")
    title = validate_text(title, "title", max_len=160)
    day = parse_date(session_date, "session_date")
    start_minutes = parse_time_minutes(start_time, "start_time")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=24 * 60
    )
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=100_000)
    notes = optional_text(notes, "notes")
    booked_on = date_or_today(on, "on")
    if day < booked_on:
        raise ValidationError(
            f"session_date {day} is before {booked_on}", code="date_order"
        )
    if start_minutes + duration_minutes > 24 * 60:
        raise ValidationError(
            "quiet session would run past midnight", code="session_too_late"
        )
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    if exhibit is not None and capacity > int(exhibit["visitor_capacity"]) > 0:
        raise ConflictError(
            f"capacity {capacity} exceeds exhibit {exhibit['code']}"
            f" visitor capacity {exhibit['visitor_capacity']}",
            code="capacity_exceeded",
        )
    if store.one("SELECT code FROM quiet_sessions WHERE code = ?", (code,)):
        raise ConflictError(
            f"quiet session {code} already exists", code="already_exists"
        )
    _check_quiet_clashes(
        store,
        exhibit_code=str(exhibit["code"]) if exhibit else None,
        session_date=day,
        start_minutes=start_minutes,
        duration_minutes=duration_minutes,
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO quiet_sessions (code, title, exhibit_code,"
            " session_date, start_time, duration_minutes, capacity,"
            " status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?)",
            (
                code,
                title,
                exhibit["code"] if exhibit else None,
                day,
                format_minutes(start_minutes),
                duration_minutes,
                capacity,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "access.quiet_scheduled",
            "quiet_session",
            code,
            f"{title} on {day} at {format_minutes(start_minutes)}"
            + (f" in {exhibit['code']}" if exhibit else " venue-wide"),
        )
    return get_quiet_session(store, code)


def get_quiet_session(store: Store, code: str) -> Row:
    quiet = _quiet_row(store, code)
    quiet["ends_at"] = format_minutes(
        parse_time_minutes(str(quiet["start_time"])) + int(quiet["duration_minutes"])
    )
    return quiet


def list_quiet_sessions(
    store: Store,
    *,
    status: str | None = None,
    on_or_after: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, QUIET_STATUSES, "status"))
    if on_or_after:
        clauses.append("session_date >= ?")
        params.append(parse_date(on_or_after, "on_or_after"))
    sql = "SELECT code FROM quiet_sessions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY session_date, start_time, code"
    return [
        get_quiet_session(store, str(row["code"]))
        for row in store.all(sql, tuple(params))
    ]


def set_quiet_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    reason: str = "",
    on: str | None = None,
) -> Row:
    quiet = _quiet_row(store, code)
    status = validate_choice(status, ("cancelled", "completed"), "status")
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if quiet["status"] != "scheduled":
        raise ConflictError(
            f"quiet session {quiet['code']} is {quiet['status']}",
            code="invalid_transition",
        )
    if status == "cancelled" and not reason:
        raise ValidationError(
            "cancelling a quiet session needs a reason",
            code="reason_required",
        )
    if status == "completed" and day < str(quiet["session_date"]):
        raise ValidationError("quiet session has not run yet", code="date_order")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE quiet_sessions SET status = ?,"
            " status_reason = ?, updated_at = ? WHERE code = ?",
            (status, reason, now_iso(), quiet["code"]),
        )
        store.audit(
            conn,
            actor,
            "access.quiet_status",
            "quiet_session",
            str(quiet["code"]),
            f"{status} on {day}" + (f": {reason}" if reason else ""),
        )
    return get_quiet_session(store, str(quiet["code"]))


def create_assistance(
    store: Store,
    actor: str,
    *,
    code: str,
    guest_name: str,
    kind: str,
    needed_on: str,
    description: str,
    exhibit_code: str | None = None,
    start_time: str | None = None,
    on: str | None = None,
) -> Row:
    code = validate_code(code, "assistance code")
    guest_name = validate_text(guest_name, "guest_name", max_len=160)
    kind = validate_choice(kind, ASSISTANCE_KINDS, "kind")
    needed = parse_date(needed_on, "needed_on")
    description = validate_text(description, "description", max_len=500)
    day = date_or_today(on, "on")
    start = (
        format_minutes(parse_time_minutes(start_time, "start_time"))
        if start_time
        else None
    )
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    if store.one("SELECT code FROM assistance_requests WHERE code = ?", (code,)):
        raise ConflictError(
            f"assistance request {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO assistance_requests (code, guest_name,"
            " kind, exhibit_code, requested_on, needed_on,"
            " start_time, description, status, created_at,"
            " updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                code,
                guest_name,
                kind,
                exhibit["code"] if exhibit else None,
                day,
                needed,
                start,
                description,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "access.assistance_created",
            "assistance_request",
            code,
            f"{kind} assistance for {guest_name} needed {needed}",
        )
    return get_assistance(store, code)


def get_assistance(store: Store, code: str) -> Row:
    return _assistance_row(store, code)


def list_assistance(
    store: Store,
    *,
    status: str | None = None,
    keeper_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, ASSISTANCE_STATUSES, "status"))
    if keeper_code:
        clauses.append("keeper_code = ?")
        params.append(keepers.get_keeper(store, keeper_code)["code"])
    sql = "SELECT * FROM assistance_requests"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY needed_on, start_time, code"
    return store.all(sql, tuple(params))


def assign_assistance(store: Store, actor: str, code: str, keeper_code: str) -> Row:
    request = _assistance_row(store, code)
    if request["status"] not in ("open", "assigned"):
        raise ConflictError(
            f"assistance request {request['code']} is"
            f" {request['status']} and cannot be assigned",
            code="invalid_transition",
        )
    keeper = keepers.require_active_keeper(
        store, keeper_code, "take an assistance request"
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE assistance_requests SET status = 'assigned',"
            " keeper_code = ?, updated_at = ? WHERE code = ?",
            (keeper["code"], now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "access.assistance_assigned",
            "assistance_request",
            str(request["code"]),
            f"assigned to keeper {keeper['code']}",
        )
    return get_assistance(store, str(request["code"]))


def set_assistance_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    outcome: str = "",
    reason: str = "",
    on: str | None = None,
) -> Row:
    request = _assistance_row(store, code)
    status = validate_choice(
        status, ("in-progress", "completed", "cancelled"), "status"
    )
    outcome = optional_text(outcome, "outcome", max_len=500)
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    current = str(request["status"])
    allowed = {
        "in-progress": ("assigned",),
        "completed": ("assigned", "in-progress"),
        "cancelled": ("open", "assigned", "in-progress"),
    }[status]
    if current not in allowed:
        raise ConflictError(
            f"assistance request {request['code']} is {current};"
            f" it cannot become {status}",
            code="invalid_transition",
        )
    if status == "completed" and not outcome:
        raise ValidationError(
            "completing assistance needs a recorded outcome",
            code="outcome_required",
        )
    if status == "cancelled" and not reason:
        raise ValidationError(
            "cancelling assistance needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE assistance_requests SET status = ?,"
            " outcome = ?, status_reason = ?,"
            " completed_on = ?, updated_at = ? WHERE code = ?",
            (
                status,
                outcome or str(request["outcome"]),
                reason,
                day if status == "completed" else request["completed_on"],
                now_iso(),
                request["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "access.assistance_status",
            "assistance_request",
            str(request["code"]),
            f"{current} -> {status} on {day}"
            + (f": {outcome or reason}" if outcome or reason else ""),
        )
    return get_assistance(store, str(request["code"]))


def due_accessibility(
    store: Store, *, as_of: str | None = None, within_days: int = 7
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=90)
    rows: list[Row] = []
    for loan in list_loans(store, overdue_as_of=day):
        rows.append(
            {
                "code": loan["code"],
                "kind": "overdue-loan",
                "reason": "equipment loan overdue",
                "due_on": loan["due_on"],
                "detail": (
                    f"{loan['equipment_code']} with {loan['guest_name']},"
                    f" {loan['days_overdue']} day(s) overdue"
                ),
            }
        )
    for equipment in list_equipment(store, as_of=day):
        if equipment["maintenance_overdue"]:
            rows.append(
                {
                    "code": equipment["code"],
                    "kind": "maintenance",
                    "reason": "equipment maintenance overdue",
                    "due_on": equipment["maintenance_due_on"],
                    "detail": f"{equipment['kind']} cannot be lent until serviced",
                }
            )
    horizon = add_days(day, within_days)
    for request in list_assistance(store):
        if (
            request["status"] in ("open", "assigned", "in-progress")
            and str(request["needed_on"]) <= horizon
        ):
            rows.append(
                {
                    "code": request["code"],
                    "kind": "assistance",
                    "reason": (
                        "assistance unassigned"
                        if request["status"] == "open"
                        else f"assistance {request['status']}"
                    ),
                    "due_on": request["needed_on"],
                    "detail": (
                        f"{request['kind']} for {request['guest_name']}"
                        + (
                            f" with keeper {request['keeper_code']}"
                            if request["keeper_code"]
                            else ""
                        )
                    ),
                }
            )
    for quiet in list_quiet_sessions(store, status="scheduled", on_or_after=day):
        if str(quiet["session_date"]) <= horizon:
            rows.append(
                {
                    "code": quiet["code"],
                    "kind": "quiet-session",
                    "reason": "quiet session upcoming",
                    "due_on": quiet["session_date"],
                    "detail": (
                        f"{quiet['title']} at {quiet['start_time']}"
                        + (
                            f" in {quiet['exhibit_code']}"
                            if quiet["exhibit_code"]
                            else " venue-wide"
                        )
                    ),
                }
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"]), str(r["kind"])))
    return rows


def accessibility_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_kind = store.all(
        "SELECT e.kind AS kind, COUNT(DISTINCT e.code) AS units,"
        " COUNT(DISTINCT CASE WHEN e.status = 'available'"
        "   THEN e.code END) AS available,"
        " COUNT(DISTINCT CASE WHEN e.status = 'on-loan'"
        "   THEN e.code END) AS on_loan,"
        " COUNT(l.code) AS loans,"
        " COALESCE(SUM(CASE WHEN l.status = 'active'"
        "   AND l.due_on < ? THEN 1 ELSE 0 END), 0) AS overdue,"
        " COALESCE(SUM(CASE WHEN l.status = 'lost'"
        "   THEN 1 ELSE 0 END), 0) AS lost,"
        " COALESCE(SUM(l.charge_cents), 0) AS charges_cents,"
        " COALESCE(SUM(l.deposit_collected_cents), 0)"
        "   AS deposits_collected_cents"
        " FROM access_equipment e"
        " LEFT JOIN access_loans l ON l.equipment_code = e.code"
        " GROUP BY e.kind ORDER BY e.kind",
        (day,),
    )
    for row in by_kind:
        for key in (
            "units",
            "available",
            "on_loan",
            "loans",
            "overdue",
            "lost",
            "charges_cents",
            "deposits_collected_cents",
        ):
            row[key] = int(row[key])
        row["loans_per_unit"] = (
            round(row["loans"] / row["units"], 2) if row["units"] else 0.0
        )
        row["utilisation_percent"] = percent(row["on_loan"], row["units"])
    assistance = store.all(
        "SELECT status, COUNT(*) AS requests FROM assistance_requests"
        " GROUP BY status ORDER BY status"
    )
    for row in assistance:
        row["requests"] = int(row["requests"])
    quiet = (
        store.one(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END)"
            "   AS scheduled,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled FROM quiet_sessions"
        )
        or {}
    )
    totals = {
        key: sum(int(row[key]) for row in by_kind)
        for key in (
            "units",
            "available",
            "on_loan",
            "loans",
            "overdue",
            "lost",
            "charges_cents",
        )
    }
    completed = sum(
        int(row["requests"]) for row in assistance if row["status"] == "completed"
    )
    closed = sum(
        int(row["requests"])
        for row in assistance
        if row["status"] in ("completed", "cancelled")
    )
    return {
        "as_of": day,
        **totals,
        "assistance_requests": sum(int(r["requests"]) for r in assistance),
        "assistance_completed": completed,
        "assistance_completion_percent": percent(completed, closed),
        "quiet_sessions": int(quiet.get("total") or 0),
        "quiet_scheduled": int(quiet.get("scheduled") or 0),
        "quiet_completed": int(quiet.get("completed") or 0),
        "quiet_cancelled": int(quiet.get("cancelled") or 0),
        "by_kind": by_kind,
        "assistance_by_status": assistance,
    }
