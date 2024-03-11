"""Keeper operations: staff, shifts, tasks and dive/cleaning sessions.

The people side of animal care. Keepers carry a role and, where they
dive, a certification level with an expiry date; an expired or absent
certification blocks dive tasks and dive sessions outright. Shifts are
checked against the keeper's other shifts the same day (no overlap),
against the shifts either side of midnight (a minimum rest period),
and against the keeper's contracted weekly hours. Tasks move through
open -> in-progress -> done (or blocked/cancelled), completion by
someone other than the assignee needs a senior role, and a recurring
task spawns its next occurrence when completed. Dive sessions in a
large tank need a certified buddy, and the same keeper cannot be in
two tanks at once.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.tanks import get_tank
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

ROLES = (
    "senior-keeper",
    "keeper",
    "diver",
    "educator",
    "technician",
    "vet-tech",
    "manager",
)
SENIOR_ROLES = ("senior-keeper", "manager")
KEEPER_STATUSES = ("active", "on-leave", "inactive")
KEEPER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("on-leave", "inactive"),
    "on-leave": ("active", "inactive"),
    "inactive": ("active",),
}
DIVE_CERT_LEVELS = ("none", "open-water", "advanced", "rescue", "divemaster")
SHIFT_KINDS = ("day", "evening", "night", "on-call")
SHIFT_STATUSES = ("scheduled", "completed", "absent", "cancelled")
TASK_KINDS = (
    "feeding",
    "water-test",
    "cleaning",
    "dive",
    "maintenance",
    "health-check",
    "education",
    "general",
)
TASK_PRIORITIES = ("low", "normal", "high", "urgent")
TASK_STATUSES = ("open", "in-progress", "blocked", "done", "cancelled")
TASK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in-progress", "blocked", "done", "cancelled"),
    "in-progress": ("blocked", "done", "cancelled"),
    "blocked": ("open", "in-progress", "cancelled"),
    "done": (),
    "cancelled": (),
}
DIVE_PURPOSES = ("cleaning", "inspection", "feeding", "repair", "survey")
DIVE_STATUSES = ("planned", "completed", "aborted")
# A shift longer than this is a data-entry error, not a roster.
MAX_SHIFT_MINUTES = 16 * 60
# Minimum rest between the end of one shift and the start of the next.
MIN_REST_MINUTES = 8 * 60
# Tanks at or above this volume need a certified buddy in the water.
BUDDY_TANK_LITRES = 50_000.0
# Longest single dive session the tool will record.
MAX_DIVE_MINUTES = 240


# -- keepers --------------------------------------------------------------


def get_keeper(store: Store, code: str) -> Row:
    code = validate_code(code, "keeper code")
    row = store.one("SELECT * FROM keepers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"keeper {code} does not exist", code="keeper_not_found")
    return row


def require_active_keeper(store: Store, code: str, what: str) -> Row:
    """Fetch a keeper and refuse unless they are active.

    The one shared implementation for the check every domain module
    needs before giving a keeper work; modules must not redefine it
    locally.
    """
    keeper = get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _require_active(keeper: Row, what: str) -> None:
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot "
            f"be given {what}",
            code="keeper_not_active",
        )


def dive_cert_valid_on(keeper: Row, on: str) -> bool:
    """True when the keeper holds a dive cert that is live on ``on``."""
    if keeper["dive_cert_level"] == "none":
        return False
    expires = keeper["dive_cert_expires_on"]
    return expires is not None and str(expires) >= on


def _require_dive_cert(keeper: Row, on: str, what: str) -> None:
    if keeper["dive_cert_level"] == "none":
        raise ConflictError(
            f"keeper {keeper['code']} holds no dive certification and "
            f"cannot be given {what}",
            code="no_dive_cert",
        )
    if not dive_cert_valid_on(keeper, on):
        raise ConflictError(
            f"keeper {keeper['code']}'s dive certification expired on "
            f"{keeper['dive_cert_expires_on']}, before {on}",
            code="dive_cert_expired",
        )


def create_keeper(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    role: str = "keeper",
    hired_on: str | None = None,
    dive_cert_level: str = "none",
    dive_cert_expires_on: str | None = None,
    first_aid_expires_on: str | None = None,
    max_weekly_hours: float = 40.0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "keeper code")
    name = validate_text(name, "name")
    role = validate_choice(role, ROLES, "role")
    hired = parse_date(hired_on, "hired_on") if hired_on else today_iso()
    level = validate_choice(dive_cert_level, DIVE_CERT_LEVELS, "dive_cert_level")
    cert_expires = (
        parse_date(dive_cert_expires_on, "dive_cert_expires_on")
        if dive_cert_expires_on
        else None
    )
    if level != "none" and cert_expires is None:
        raise ValidationError(
            "a dive certification needs an expiry date",
            code="dive_cert_expiry_required",
        )
    if level == "none" and cert_expires is not None:
        raise ValidationError(
            "dive_cert_expires_on given but dive_cert_level is none",
            code="dive_cert_mismatch",
        )
    first_aid = (
        parse_date(first_aid_expires_on, "first_aid_expires_on")
        if first_aid_expires_on
        else None
    )
    max_weekly_hours = validate_float(
        max_weekly_hours, "max_weekly_hours", minimum=1, maximum=80
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM keepers WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"keeper {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO keepers (code, name, role, status, hired_on,"
            " dive_cert_level, dive_cert_expires_on, first_aid_expires_on,"
            " max_weekly_hours, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                role,
                hired,
                level,
                cert_expires,
                first_aid,
                max_weekly_hours,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(conn, actor, "create", "keeper", code, f"{name} ({role})")
    return get_keeper(store, code)


def list_keepers(
    store: Store, *, status: str | None = None, role: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM keepers"
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, KEEPER_STATUSES, "status"))
    if role is not None:
        clauses.append("role = ?")
        params.append(validate_choice(role, ROLES, "role"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def set_keeper_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, KEEPER_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        keeper = get_keeper(store, code)
        current = str(keeper["status"])
        if status == current:
            raise ConflictError(
                f"keeper {keeper['code']} is already {status}", code="no_change"
            )
        if status not in KEEPER_TRANSITIONS[current]:
            raise ConflictError(
                f"keeper cannot go from {current} to {status}",
                code="invalid_transition",
            )
        if status != "active":
            open_tasks = conn.execute(
                "SELECT COUNT(*) FROM keeper_tasks WHERE keeper_code = ?"
                " AND status IN ('open', 'in-progress', 'blocked')",
                (keeper["code"],),
            ).fetchone()[0]
            if open_tasks:
                raise ConflictError(
                    f"keeper {keeper['code']} still has {open_tasks} open"
                    " task(s); reassign or finish them first",
                    code="keeper_has_open_tasks",
                )
        conn.execute(
            "UPDATE keepers SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), keeper["code"]),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "keeper", str(keeper["code"]), detail)
    return get_keeper(store, code)


def renew_dive_cert(
    store: Store,
    actor: str,
    code: str,
    *,
    level: str,
    expires_on: str,
) -> Row:
    level = validate_choice(level, DIVE_CERT_LEVELS, "dive_cert_level")
    if level == "none":
        raise ValidationError(
            "renewing a dive certification needs a real level",
            code="dive_cert_mismatch",
        )
    expires = parse_date(expires_on, "expires_on")
    with store.mutate(actor) as conn:
        keeper = get_keeper(store, code)
        conn.execute(
            "UPDATE keepers SET dive_cert_level = ?, dive_cert_expires_on = ?,"
            " updated_at = ? WHERE code = ?",
            (level, expires, now_iso(), keeper["code"]),
        )
        store.audit(
            conn,
            actor,
            "dive-cert",
            "keeper",
            str(keeper["code"]),
            f"{level} until {expires}",
        )
    return get_keeper(store, code)


def expiring_certs(
    store: Store, *, within_days: int = 30, as_of: str | None = None
) -> list[Row]:
    """Keepers whose dive or first-aid certification lapses soon."""
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=3650)
    start = parse_date(as_of, "as_of") if as_of else today_iso()
    horizon = (date.fromisoformat(start) + timedelta(days=within_days)).isoformat()
    rows = store.all(
        "SELECT * FROM keepers WHERE status = 'active' AND ("
        " (dive_cert_expires_on IS NOT NULL AND dive_cert_expires_on <= ?)"
        " OR (first_aid_expires_on IS NOT NULL AND first_aid_expires_on <= ?))"
        " ORDER BY code",
        (horizon, horizon),
    )
    for row in rows:
        row["dive_cert_expired"] = bool(
            row["dive_cert_expires_on"] and str(row["dive_cert_expires_on"]) < start
        )
        row["first_aid_expired"] = bool(
            row["first_aid_expires_on"] and str(row["first_aid_expires_on"]) < start
        )
    return rows


# -- shifts ---------------------------------------------------------------


def _enrich_shift(row: Row) -> Row:
    row["starts_at"] = format_minutes(int(row["start_minute"]))
    row["ends_at"] = format_minutes(int(row["end_minute"]))
    row["hours"] = round((int(row["end_minute"]) - int(row["start_minute"])) / 60, 2)
    return row


def get_shift(store: Store, shift_id: int) -> Row:
    row = store.one(
        "SELECT s.*, k.name AS keeper_name FROM keeper_shifts s"
        " JOIN keepers k ON k.code = s.keeper_code WHERE s.id = ?",
        (shift_id,),
    )
    if row is None:
        raise NotFoundError(f"shift {shift_id} does not exist", code="shift_not_found")
    return _enrich_shift(row)


def _week_bounds(day: str) -> tuple[str, str]:
    parsed = date.fromisoformat(day)
    monday = parsed - timedelta(days=parsed.weekday())
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()


def weekly_hours(store: Store, keeper_code: str, day: str) -> float:
    monday, sunday = _week_bounds(day)
    minutes = store.scalar(
        "SELECT COALESCE(SUM(end_minute - start_minute), 0) FROM keeper_shifts"
        " WHERE keeper_code = ? AND shift_date BETWEEN ? AND ?"
        " AND status IN ('scheduled', 'completed')",
        (keeper_code, monday, sunday),
    )
    return round(float(minutes) / 60, 2)


def schedule_shift(
    store: Store,
    actor: str,
    *,
    keeper_code: str,
    shift_date: str,
    start_time: str,
    end_time: str,
    kind: str = "day",
    exhibit_code: str | None = None,
    notes: str = "",
) -> Row:
    day = parse_date(shift_date, "shift_date")
    start = parse_time_minutes(start_time, "start_time")
    end = parse_time_minutes(end_time, "end_time")
    kind = validate_choice(kind, SHIFT_KINDS, "kind")
    notes = optional_text(notes, "notes")
    if end <= start:
        raise ValidationError(
            "shift end_time must be after start_time (overnight shifts "
            "are recorded as two shifts)",
            code="invalid_shift_span",
        )
    if end - start > MAX_SHIFT_MINUTES:
        raise ValidationError(
            f"a shift may not exceed {MAX_SHIFT_MINUTES // 60} hours",
            code="shift_too_long",
        )
    with store.mutate(actor) as conn:
        keeper = get_keeper(store, keeper_code)
        _require_active(keeper, "a shift")
        if day < str(keeper["hired_on"]):
            raise ConflictError(
                f"shift date {day} is before keeper {keeper['code']} was "
                f"hired on {keeper['hired_on']}",
                code="shift_before_hired",
            )
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        same_day = conn.execute(
            "SELECT * FROM keeper_shifts WHERE keeper_code = ?"
            " AND shift_date = ? AND status IN ('scheduled', 'completed')",
            (keeper["code"], day),
        ).fetchall()
        for other in same_day:
            if start < int(other["end_minute"]) and int(other["start_minute"]) < end:
                raise ConflictError(
                    f"keeper {keeper['code']} already has shift "
                    f"{other['id']} {format_minutes(int(other['start_minute']))}"
                    f"-{format_minutes(int(other['end_minute']))} on {day}",
                    code="shift_overlap",
                )
        _check_rest(conn, str(keeper["code"]), day, start, end)
        hours = weekly_hours(store, str(keeper["code"]), day)
        new_hours = (end - start) / 60
        if hours + new_hours > float(keeper["max_weekly_hours"]):
            raise ConflictError(
                f"keeper {keeper['code']} would reach "
                f"{hours + new_hours:.1f}h that week, over their "
                f"{keeper['max_weekly_hours']:g}h limit",
                code="weekly_hours_exceeded",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO keeper_shifts (keeper_code, shift_date, start_minute,"
            " end_minute, kind, exhibit_code, status, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?)",
            (
                keeper["code"],
                day,
                start,
                end,
                kind,
                exhibit["code"] if exhibit else None,
                notes,
                stamp,
                stamp,
            ),
        )
        shift_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "schedule",
            "shift",
            str(shift_id),
            f"{keeper['code']} {day} {format_minutes(start)}-"
            f"{format_minutes(end)} {kind}",
        )
    return get_shift(store, shift_id)


def _check_rest(
    conn: sqlite3.Connection, keeper_code: str, day: str, start: int, end: int
) -> None:
    parsed = date.fromisoformat(day)
    previous = (parsed - timedelta(days=1)).isoformat()
    following = (parsed + timedelta(days=1)).isoformat()
    for other in conn.execute(
        "SELECT * FROM keeper_shifts WHERE keeper_code = ?"
        " AND shift_date IN (?, ?) AND status IN ('scheduled', 'completed')",
        (keeper_code, previous, following),
    ).fetchall():
        if str(other["shift_date"]) == previous:
            rest = (24 * 60 - int(other["end_minute"])) + start
            if rest < MIN_REST_MINUTES:
                raise ConflictError(
                    f"only {rest // 60}h{rest % 60:02d}m rest after shift "
                    f"{other['id']} on {previous}; minimum is "
                    f"{MIN_REST_MINUTES // 60}h",
                    code="insufficient_rest",
                )
        else:
            rest = (24 * 60 - end) + int(other["start_minute"])
            if rest < MIN_REST_MINUTES:
                raise ConflictError(
                    f"only {rest // 60}h{rest % 60:02d}m rest before shift "
                    f"{other['id']} on {following}; minimum is "
                    f"{MIN_REST_MINUTES // 60}h",
                    code="insufficient_rest",
                )


def list_shifts(
    store: Store,
    *,
    keeper_code: str | None = None,
    shift_date: str | None = None,
    status: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT s.*, k.name AS keeper_name FROM keeper_shifts s"
        " JOIN keepers k ON k.code = s.keeper_code"
    )
    clauses: list[str] = []
    params: list[str] = []
    if keeper_code is not None:
        clauses.append("s.keeper_code = ?")
        params.append(str(get_keeper(store, keeper_code)["code"]))
    if shift_date is not None:
        clauses.append("s.shift_date = ?")
        params.append(parse_date(shift_date, "shift_date"))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SHIFT_STATUSES, "status"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.shift_date, s.start_minute, s.keeper_code"
    return [_enrich_shift(row) for row in store.all(sql, tuple(params))]


def set_shift_status(
    store: Store, actor: str, shift_id: int, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, SHIFT_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    if status in ("absent", "cancelled") and not reason:
        raise ValidationError(
            f"marking a shift {status} needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        shift = get_shift(store, shift_id)
        current = str(shift["status"])
        if current != "scheduled" or status == "scheduled":
            raise ConflictError(
                f"shift {shift_id} is {current}; only a scheduled shift "
                "can be completed, marked absent or cancelled",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE keeper_shifts SET status = ?, notes = CASE WHEN ? != ''"
            " THEN notes || ' [' || ? || ']' ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (status, reason, reason, now_iso(), shift_id),
        )
        store.audit(
            conn,
            actor,
            "status",
            "shift",
            str(shift_id),
            f"{current} -> {status}" + (f": {reason}" if reason else ""),
        )
    return get_shift(store, shift_id)


def roster(store: Store, day: str | None = None) -> Row:
    """One day's roster: shifts, headcount and coverage by exhibit."""
    day = parse_date(day, "date") if day else today_iso()
    shifts = list_shifts(store, shift_date=day, status="scheduled")
    shifts += list_shifts(store, shift_date=day, status="completed")
    shifts.sort(key=lambda s: (int(s["start_minute"]), str(s["keeper_code"])))
    coverage: dict[str, int] = {}
    for shift in shifts:
        key = str(shift["exhibit_code"] or "unassigned")
        coverage[key] = coverage.get(key, 0) + 1
    return {
        "date": day,
        "shift_count": len(shifts),
        "keeper_count": len({str(s["keeper_code"]) for s in shifts}),
        "total_hours": round(sum(float(s["hours"]) for s in shifts), 2),
        "coverage_by_exhibit": coverage,
        "shifts": shifts,
    }


def hours_report(store: Store, day: str | None = None) -> list[Row]:
    """Scheduled/completed hours per keeper for the week containing day."""
    day = parse_date(day, "date") if day else today_iso()
    monday, sunday = _week_bounds(day)
    rows = store.all(
        "SELECT k.code AS keeper_code, k.name, k.role, k.max_weekly_hours,"
        " COUNT(s.id) AS shift_count,"
        " COALESCE(SUM(s.end_minute - s.start_minute), 0) AS minutes"
        " FROM keepers k LEFT JOIN keeper_shifts s"
        "   ON s.keeper_code = k.code AND s.shift_date BETWEEN ? AND ?"
        "   AND s.status IN ('scheduled', 'completed')"
        " WHERE k.status = 'active' GROUP BY k.code ORDER BY k.code",
        (monday, sunday),
    )
    for row in rows:
        row["week_start"] = monday
        row["week_end"] = sunday
        row["hours"] = round(float(row.pop("minutes")) / 60, 2)
        row["utilisation_percent"] = percent(
            float(row["hours"]), float(row["max_weekly_hours"])
        )
    return rows


# -- tasks ----------------------------------------------------------------


def get_task(store: Store, task_id: int) -> Row:
    row = store.one(
        "SELECT t.*, k.name AS keeper_name FROM keeper_tasks t"
        " LEFT JOIN keepers k ON k.code = t.keeper_code WHERE t.id = ?",
        (task_id,),
    )
    if row is None:
        raise NotFoundError(f"task {task_id} does not exist", code="task_not_found")
    if row["due_minute"] is not None:
        row["due_time"] = format_minutes(int(row["due_minute"]))
    return row


def _validate_task_target(
    store: Store,
    kind: str,
    keeper_code: str | None,
    tank_code: str | None,
    exhibit_code: str | None,
    due_on: str,
) -> tuple[Row | None, Row | None, Row | None]:
    keeper = get_keeper(store, keeper_code) if keeper_code else None
    if keeper is not None:
        _require_active(keeper, "a task")
        if kind == "dive":
            _require_dive_cert(keeper, due_on, "a dive task")
    tank = get_tank(store, tank_code) if tank_code else None
    exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
    if (
        tank is not None
        and exhibit is not None
        and tank["exhibit_code"] != exhibit["code"]
    ):
        raise ConflictError(
            f"tank {tank['code']} is in exhibit {tank['exhibit_code']}, "
            f"not {exhibit['code']}",
            code="tank_exhibit_mismatch",
        )
    if kind in ("feeding", "water-test", "dive") and tank is None:
        raise ValidationError(f"a {kind} task needs a tank", code="task_tank_required")
    return keeper, tank, exhibit


def create_task(
    store: Store,
    actor: str,
    *,
    title: str,
    kind: str = "general",
    priority: str = "normal",
    keeper_code: str | None = None,
    tank_code: str | None = None,
    exhibit_code: str | None = None,
    due_on: str | None = None,
    due_time: str | None = None,
    recurrence_days: int | None = None,
    notes: str = "",
) -> Row:
    title = validate_text(title, "title", max_len=160)
    kind = validate_choice(kind, TASK_KINDS, "kind")
    priority = validate_choice(priority, TASK_PRIORITIES, "priority")
    due = parse_date(due_on, "due_on") if due_on else today_iso()
    due_minute = parse_time_minutes(due_time, "due_time") if due_time else None
    if recurrence_days is not None:
        recurrence_days = validate_int(
            recurrence_days, "recurrence_days", minimum=1, maximum=365
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        keeper, tank, exhibit = _validate_task_target(
            store, kind, keeper_code, tank_code, exhibit_code, due
        )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO keeper_tasks (title, kind, priority, status,"
            " keeper_code, tank_code, exhibit_code, due_on, due_minute,"
            " recurrence_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                kind,
                priority,
                keeper["code"] if keeper else None,
                tank["code"] if tank else None,
                exhibit["code"] if exhibit else None,
                due,
                due_minute,
                recurrence_days,
                notes,
                stamp,
                stamp,
            ),
        )
        task_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "task",
            str(task_id),
            f"{kind}/{priority} due {due}: {title}",
        )
    return get_task(store, task_id)


def list_tasks(
    store: Store,
    *,
    status: str | None = None,
    keeper_code: str | None = None,
    tank_code: str | None = None,
    kind: str | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT t.*, k.name AS keeper_name FROM keeper_tasks t"
        " LEFT JOIN keepers k ON k.code = t.keeper_code"
    )
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("t.status = ?")
        params.append(validate_choice(status, TASK_STATUSES, "status"))
    if keeper_code is not None:
        clauses.append("t.keeper_code = ?")
        params.append(str(get_keeper(store, keeper_code)["code"]))
    if tank_code is not None:
        clauses.append("t.tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if kind is not None:
        clauses.append("t.kind = ?")
        params.append(validate_choice(kind, TASK_KINDS, "kind"))
    if overdue_as_of is not None:
        clauses.append(
            "t.due_on < ? AND t.status IN ('open', 'in-progress', 'blocked')"
        )
        params.append(parse_date(overdue_as_of, "as_of"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += (
        " ORDER BY CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1"
        " WHEN 'normal' THEN 2 ELSE 3 END, t.due_on, t.id"
    )
    rows = store.all(sql, tuple(params))
    for row in rows:
        if row["due_minute"] is not None:
            row["due_time"] = format_minutes(int(row["due_minute"]))
    return rows


def assign_task(store: Store, actor: str, task_id: int, keeper_code: str | None) -> Row:
    with store.mutate(actor) as conn:
        task = get_task(store, task_id)
        if task["status"] in ("done", "cancelled"):
            raise ConflictError(
                f"task {task_id} is {task['status']} and cannot be reassigned",
                code="invalid_transition",
            )
        keeper = None
        if keeper_code is not None:
            keeper, _, _ = _validate_task_target(
                store,
                str(task["kind"]),
                keeper_code,
                str(task["tank_code"]) if task["tank_code"] else None,
                str(task["exhibit_code"]) if task["exhibit_code"] else None,
                str(task["due_on"]),
            )
        conn.execute(
            "UPDATE keeper_tasks SET keeper_code = ?, updated_at = ?" " WHERE id = ?",
            (keeper["code"] if keeper else None, now_iso(), task_id),
        )
        store.audit(
            conn,
            actor,
            "assign",
            "task",
            str(task_id),
            f"{task['keeper_code'] or 'unassigned'} -> "
            f"{keeper['code'] if keeper else 'unassigned'}",
        )
    return get_task(store, task_id)


def set_task_status(
    store: Store,
    actor: str,
    task_id: int,
    status: str,
    *,
    completed_by: str | None = None,
    completed_on: str | None = None,
    reason: str = "",
) -> Row:
    status = validate_choice(status, TASK_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    if status in ("blocked", "cancelled") and not reason:
        raise ValidationError(
            f"marking a task {status} needs a reason", code="reason_required"
        )
    done_on = parse_date(completed_on, "completed_on") if completed_on else today_iso()
    next_task_id: int | None = None
    with store.mutate(actor) as conn:
        task = get_task(store, task_id)
        current = str(task["status"])
        if status not in TASK_TRANSITIONS[current]:
            raise ConflictError(
                f"task {task_id} cannot go from {current} to {status}",
                code="invalid_transition",
            )
        completer_code: str | None = None
        if status == "done":
            completer_code = _check_completer(store, task, completed_by)
        conn.execute(
            "UPDATE keeper_tasks SET status = ?, blocked_reason = ?,"
            " completed_on = ?, completed_by = ?, updated_at = ? WHERE id = ?",
            (
                status,
                reason if status == "blocked" else "",
                done_on if status == "done" else None,
                completer_code,
                now_iso(),
                task_id,
            ),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "task", str(task_id), detail)
        if status == "done" and task["recurrence_days"]:
            next_due = (
                date.fromisoformat(str(task["due_on"]))
                + timedelta(days=int(task["recurrence_days"]))
            ).isoformat()
            # A late completion must not spawn an already-overdue task.
            if next_due <= done_on:
                next_due = (
                    date.fromisoformat(done_on)
                    + timedelta(days=int(task["recurrence_days"]))
                ).isoformat()
            stamp = now_iso()
            cursor = conn.execute(
                "INSERT INTO keeper_tasks (title, kind, priority, status,"
                " keeper_code, tank_code, exhibit_code, due_on, due_minute,"
                " recurrence_days, notes, created_at, updated_at)"
                " VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task["title"],
                    task["kind"],
                    task["priority"],
                    task["keeper_code"],
                    task["tank_code"],
                    task["exhibit_code"],
                    next_due,
                    task["due_minute"],
                    task["recurrence_days"],
                    task["notes"],
                    stamp,
                    stamp,
                ),
            )
            next_task_id = int(cursor.lastrowid or 0)
            store.audit(
                conn,
                actor,
                "recur",
                "task",
                str(next_task_id),
                f"next occurrence of task {task_id}, due {next_due}",
            )
    result = get_task(store, task_id)
    if next_task_id is not None:
        result["next_task_id"] = next_task_id
        result["next_due_on"] = str(get_task(store, next_task_id)["due_on"])
    return result


def _check_completer(store: Store, task: Row, completed_by: str | None) -> str | None:
    assignee = task["keeper_code"]
    if completed_by is None:
        return str(assignee) if assignee else None
    completer = get_keeper(store, completed_by)
    if assignee and completer["code"] != assignee:
        if completer["role"] not in SENIOR_ROLES:
            raise ConflictError(
                f"task is assigned to {assignee}; only they or a senior "
                f"keeper/manager can complete it, not {completer['code']}",
                code="not_assignee",
            )
    return str(completer["code"])


def workload_report(store: Store, as_of: str | None = None) -> list[Row]:
    """Open/overdue task load per keeper, unassigned tasks included."""
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    rows = store.all(
        "SELECT COALESCE(t.keeper_code, 'UNASSIGNED') AS keeper_code,"
        " COUNT(*) AS open_tasks,"
        " SUM(CASE WHEN t.due_on < ? THEN 1 ELSE 0 END) AS overdue_tasks,"
        " SUM(CASE WHEN t.priority IN ('high', 'urgent') THEN 1 ELSE 0 END)"
        "   AS high_priority_tasks,"
        " SUM(CASE WHEN t.status = 'blocked' THEN 1 ELSE 0 END) AS blocked_tasks"
        " FROM keeper_tasks t"
        " WHERE t.status IN ('open', 'in-progress', 'blocked')"
        " GROUP BY t.keeper_code ORDER BY overdue_tasks DESC, keeper_code",
        (day,),
    )
    for row in rows:
        row["as_of"] = day
    return rows


# -- dive sessions --------------------------------------------------------


def get_dive(store: Store, dive_id: int) -> Row:
    row = store.one(
        "SELECT d.*, k.name AS keeper_name, b.name AS buddy_name"
        " FROM dive_sessions d JOIN keepers k ON k.code = d.keeper_code"
        " LEFT JOIN keepers b ON b.code = d.buddy_code WHERE d.id = ?",
        (dive_id,),
    )
    if row is None:
        raise NotFoundError(f"dive {dive_id} does not exist", code="dive_not_found")
    row["started_at"] = format_minutes(int(row["start_minute"]))
    return row


def _check_dive_overlap(
    conn: sqlite3.Connection,
    keeper_code: str,
    day: str,
    start: int,
    duration: int,
) -> None:
    end = start + duration
    for other in conn.execute(
        "SELECT * FROM dive_sessions WHERE dive_date = ?"
        " AND status IN ('planned', 'completed')"
        " AND (keeper_code = ? OR buddy_code = ?)",
        (day, keeper_code, keeper_code),
    ).fetchall():
        other_end = int(other["start_minute"]) + int(other["duration_minutes"])
        if start < other_end and int(other["start_minute"]) < end:
            raise ConflictError(
                f"keeper {keeper_code} is already diving in session "
                f"{other['id']} at that time on {day}",
                code="dive_overlap",
            )


def plan_dive(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    keeper_code: str,
    dive_date: str,
    start_time: str,
    duration_minutes: int = 60,
    purpose: str = "cleaning",
    buddy_code: str | None = None,
    notes: str = "",
) -> Row:
    day = parse_date(dive_date, "dive_date")
    start = parse_time_minutes(start_time, "start_time")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=MAX_DIVE_MINUTES
    )
    if start + duration_minutes > 24 * 60:
        raise ValidationError("dive runs past midnight", code="dive_past_midnight")
    purpose = validate_choice(purpose, DIVE_PURPOSES, "purpose")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
            )
        keeper = get_keeper(store, keeper_code)
        _require_active(keeper, "a dive")
        _require_dive_cert(keeper, day, "a dive")
        buddy: Row | None = None
        if buddy_code is not None:
            buddy = get_keeper(store, buddy_code)
            if buddy["code"] == keeper["code"]:
                raise ValidationError(
                    "the buddy diver must be someone else", code="buddy_is_diver"
                )
            _require_active(buddy, "a dive")
            _require_dive_cert(buddy, day, "a dive as buddy")
        elif float(tank["volume_litres"]) >= BUDDY_TANK_LITRES:
            raise ConflictError(
                f"tank {tank['code']} holds {tank['volume_litres']:g} litres; "
                "dives in a tank this size need a certified buddy",
                code="buddy_required",
            )
        _check_dive_overlap(conn, str(keeper["code"]), day, start, duration_minutes)
        if buddy is not None:
            _check_dive_overlap(conn, str(buddy["code"]), day, start, duration_minutes)
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO dive_sessions (tank_code, keeper_code, buddy_code,"
            " dive_date, start_minute, duration_minutes, purpose, status,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?)",
            (
                tank["code"],
                keeper["code"],
                buddy["code"] if buddy else None,
                day,
                start,
                duration_minutes,
                purpose,
                notes,
                stamp,
                stamp,
            ),
        )
        dive_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "plan",
            "dive",
            str(dive_id),
            f"{keeper['code']} in {tank['code']} {day} "
            f"{format_minutes(start)} {purpose}",
        )
    return get_dive(store, dive_id)


def list_dives(
    store: Store,
    *,
    tank_code: str | None = None,
    keeper_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT d.*, k.name AS keeper_name, b.name AS buddy_name"
        " FROM dive_sessions d JOIN keepers k ON k.code = d.keeper_code"
        " LEFT JOIN keepers b ON b.code = d.buddy_code"
    )
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("d.tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if keeper_code is not None:
        clauses.append("(d.keeper_code = ? OR d.buddy_code = ?)")
        code = str(get_keeper(store, keeper_code)["code"])
        params.extend([code, code])
    if status is not None:
        clauses.append("d.status = ?")
        params.append(validate_choice(status, DIVE_STATUSES, "status"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY d.dive_date, d.start_minute, d.id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["started_at"] = format_minutes(int(row["start_minute"]))
    return rows


def complete_dive(
    store: Store,
    actor: str,
    dive_id: int,
    *,
    visibility_m: float | None = None,
    water_temp_c: float | None = None,
    findings: str = "",
    actual_duration_minutes: int | None = None,
) -> Row:
    findings = optional_text(findings, "findings", max_len=1000)
    if visibility_m is not None:
        visibility_m = validate_float(
            visibility_m, "visibility_m", minimum=0, maximum=100
        )
    if water_temp_c is not None:
        water_temp_c = validate_float(
            water_temp_c, "water_temp_c", minimum=-2, maximum=40
        )
    if actual_duration_minutes is not None:
        actual_duration_minutes = validate_int(
            actual_duration_minutes,
            "actual_duration_minutes",
            minimum=1,
            maximum=MAX_DIVE_MINUTES,
        )
    with store.mutate(actor) as conn:
        dive = get_dive(store, dive_id)
        if dive["status"] != "planned":
            raise ConflictError(
                f"dive {dive_id} is {dive['status']}, not planned",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE dive_sessions SET status = 'completed', visibility_m = ?,"
            " water_temp_c = ?, findings = ?,"
            " duration_minutes = COALESCE(?, duration_minutes),"
            " updated_at = ? WHERE id = ?",
            (
                visibility_m,
                water_temp_c,
                findings,
                actual_duration_minutes,
                now_iso(),
                dive_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "complete",
            "dive",
            str(dive_id),
            findings[:120] or "no findings recorded",
        )
    return get_dive(store, dive_id)


def abort_dive(store: Store, actor: str, dive_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        dive = get_dive(store, dive_id)
        if dive["status"] != "planned":
            raise ConflictError(
                f"dive {dive_id} is {dive['status']}, not planned",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE dive_sessions SET status = 'aborted', abort_reason = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), dive_id),
        )
        store.audit(conn, actor, "abort", "dive", str(dive_id), reason)
    return get_dive(store, dive_id)


def dive_report(store: Store, *, since: str | None = None) -> list[Row]:
    """Completed/aborted dive effort per tank, optionally since a date."""
    since_date = parse_date(since, "since") if since is not None else None
    rows = store.all(
        "SELECT d.tank_code, t.name AS tank_name,"
        " SUM(CASE WHEN d.status = 'completed' THEN 1 ELSE 0 END) AS completed,"
        " SUM(CASE WHEN d.status = 'aborted' THEN 1 ELSE 0 END) AS aborted,"
        " SUM(CASE WHEN d.status = 'planned' THEN 1 ELSE 0 END) AS planned,"
        " COALESCE(SUM(CASE WHEN d.status = 'completed'"
        "   THEN d.duration_minutes ELSE 0 END), 0) AS minutes_underwater,"
        " MAX(CASE WHEN d.status = 'completed' THEN d.dive_date END)"
        "   AS last_dive_on"
        " FROM dive_sessions d JOIN tanks t ON t.code = d.tank_code"
        " WHERE (? IS NULL OR d.dive_date >= ?)"
        " GROUP BY d.tank_code ORDER BY d.tank_code",
        (since_date, since_date),
    )
    for row in rows:
        row["hours_underwater"] = round(float(row["minutes_underwater"]) / 60, 2)
    return rows
