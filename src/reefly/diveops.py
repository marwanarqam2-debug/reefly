"""Dive operations: team dive plans, checklists and cylinders.

The keepers module records a single diver's session with an optional
buddy. This module is the safety case around a working dive: a plan
for a tank with a named team -- at least a diver and a buddy in the
water, exactly one surface supervisor who does not dive, optional
standby -- a standard pre-dive checklist that must be completed by
team members before approval, and breathing-gas cylinders whose
visual and hydrostatic inspections must be in date.

Rules that make it more than a register:

* Certification gates everything. In-water roles need a dive
  certificate live on the planned date; the supervisor needs rescue
  level or better and first aid in date. The plan's depth and
  bottom time may not exceed the weakest in-water certificate
  (open-water 18 m / 45 min, advanced and rescue 30 m / 60 min,
  divemaster 40 m / 90 min).
* No diving in a quarantine tank, in a tank with an unresolved
  biosecurity outbreak, or in a tank under active chemical
  treatment; a maintenance tank only accepts repair and inspection
  dives. The checks run at planning and again at approval.
* A keeper cannot be on two overlapping plans on the same day.
* Approval needs the full checklist, a cylinder assigned to every
  in-water diver at 180 bar or better, and an approver who is not
  the supervisor. Entry is only on the planned date; completion
  needs an end pressure for every cylinder, and finishing below
  the 50 bar reserve needs a linked safety incident. Aborting
  needs a reason and may link an incident.
"""

from __future__ import annotations

from reefly import keepers, tanks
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
    validate_float,
    validate_int,
    validate_text,
)

PURPOSES = ("cleaning", "inspection", "feeding", "repair", "survey", "animal-care")
ROLES = ("diver", "buddy", "supervisor", "standby")
IN_WATER_ROLES = ("diver", "buddy")
PLAN_STATUSES = ("draft", "approved", "in_water", "completed", "aborted", "cancelled")
CHECKLIST = (
    "buddy-check",
    "gas-analysis",
    "weights-and-buoyancy",
    "exposure-protection",
    "communications",
    "emergency-oxygen",
    "surface-cover",
    "animal-count",
)
# Certification ceilings: (max depth metres, max bottom minutes).
CERT_LIMITS = {
    "open-water": (18.0, 45),
    "advanced": (30.0, 60),
    "rescue": (30.0, 60),
    "divemaster": (40.0, 90),
}
SUPERVISOR_LEVELS = ("rescue", "divemaster")
MIN_START_BAR = 180.0
RESERVE_BAR = 50.0
CYLINDER_STATUSES = ("available", "quarantined", "retired")
INSPECTION_WARNING_DAYS = 30


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _check_tank_diveable(store: Store, tank: Row, purpose: str) -> None:
    if tank["status"] == "decommissioned":
        raise ConflictError(
            f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
        )
    if tank["status"] == "quarantine":
        raise ConflictError(
            f"tank {tank['code']} is under quarantine; no diving",
            code="tank_quarantine",
        )
    if tank["status"] == "maintenance" and purpose not in ("repair", "inspection"):
        raise ConflictError(
            f"tank {tank['code']} is under maintenance; only repair"
            f" and inspection dives may be planned, not {purpose}",
            code="tank_maintenance",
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
            f" {outbreak['code']} ({outbreak['status']}); no diving",
            code="tank_outbreak",
        )
    treatment = store.one(
        "SELECT id FROM treatment_courses WHERE tank_code = ?"
        " AND status = 'active' ORDER BY id LIMIT 1",
        (tank["code"],),
    )
    if treatment:
        raise ConflictError(
            f"tank {tank['code']} is under active chemical treatment"
            f" (course {treatment['id']}); no diving",
            code="tank_under_treatment",
        )


# -- cylinders --------------------------------------------------------------------


def _cylinder_row(store: Store, code: str) -> Row:
    code = validate_code(code, "cylinder code")
    row = store.one("SELECT * FROM dive_cylinders WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"dive cylinder {code} does not exist", code="cylinder_not_found"
        )
    return row


def _enrich_cylinder(cylinder: Row, as_of: str) -> Row:
    visual_due = add_days(
        str(cylinder["last_visual_on"]), int(cylinder["visual_interval_days"])
    )
    hydro_due = add_days(
        str(cylinder["last_hydro_on"]), int(cylinder["hydro_interval_days"])
    )
    cylinder["visual_due_on"] = visual_due
    cylinder["hydro_due_on"] = hydro_due
    cylinder["inspection_overdue"] = bool(visual_due < as_of or hydro_due < as_of)
    cylinder["inspection_due_soon"] = bool(
        not cylinder["inspection_overdue"]
        and min(days_between(as_of, visual_due), days_between(as_of, hydro_due))
        <= INSPECTION_WARNING_DAYS
    )
    return cylinder


def create_cylinder(
    store: Store,
    actor: str,
    *,
    code: str,
    size_litres: float,
    last_visual_on: str,
    last_hydro_on: str,
    visual_interval_days: int = 365,
    hydro_interval_days: int = 1825,
    notes: str = "",
) -> Row:
    code = validate_code(code, "cylinder code")
    size_litres = validate_float(size_litres, "size_litres", minimum=1, maximum=30)
    visual = parse_date(last_visual_on, "last_visual_on")
    hydro = parse_date(last_hydro_on, "last_hydro_on")
    visual_interval_days = validate_int(
        visual_interval_days, "visual_interval_days", minimum=30, maximum=730
    )
    hydro_interval_days = validate_int(
        hydro_interval_days, "hydro_interval_days", minimum=365, maximum=3650
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM dive_cylinders WHERE code = ?", (code,)):
        raise ConflictError(
            f"dive cylinder {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO dive_cylinders (code, size_litres,"
            " last_visual_on, last_hydro_on, visual_interval_days,"
            " hydro_interval_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                size_litres,
                visual,
                hydro,
                visual_interval_days,
                hydro_interval_days,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "diveops.cylinder_create", "dive_cylinder", code, "")
    return get_cylinder(store, code)


def get_cylinder(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_cylinder(_cylinder_row(store, code), day)


def list_cylinders(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, CYLINDER_STATUSES, "status"))
    sql = "SELECT * FROM dive_cylinders"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_cylinder(row, day) for row in store.all(sql, tuple(params))]


def set_cylinder_status(
    store: Store, actor: str, code: str, status: str, *, reason: str
) -> Row:
    cylinder = _cylinder_row(store, code)
    status = validate_choice(status, CYLINDER_STATUSES, "status")
    if cylinder["status"] == status:
        raise ConflictError(
            f"dive cylinder {cylinder['code']} is already {status}",
            code="no_change",
        )
    reason = validate_text(reason, "reason", max_len=300)
    if status != "available":
        assigned = int(
            store.scalar(
                "SELECT COUNT(*) FROM dive_cylinder_use u"
                " JOIN dive_plans p ON p.code = u.plan_code"
                " WHERE u.cylinder_code = ?"
                " AND p.status IN ('draft', 'approved', 'in_water')",
                (cylinder["code"],),
            )
            or 0
        )
        if assigned:
            raise ConflictError(
                f"dive cylinder {cylinder['code']} is assigned to"
                f" {assigned} open plan(s)",
                code="cylinder_assigned",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_cylinders SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), cylinder["code"]),
        )
        store.audit(
            conn,
            actor,
            "diveops.cylinder_status",
            "dive_cylinder",
            str(cylinder["code"]),
            f"{cylinder['status']} -> {status}: {reason}",
        )
    return get_cylinder(store, str(cylinder["code"]))


def record_inspection(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    on: str | None = None,
    keeper_code: str,
) -> Row:
    cylinder = _cylinder_row(store, code)
    kind = validate_choice(kind, ("visual", "hydro"), "kind")
    keeper = _require_active_keeper(store, keeper_code, "inspect cylinders")
    day = date_or_today(on, "on")
    column = "last_visual_on" if kind == "visual" else "last_hydro_on"
    if day < str(cylinder[column]):
        raise ValidationError(
            f"{kind} inspection {day} is before the last recorded"
            f" {cylinder[column]}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            f"UPDATE dive_cylinders SET {column} = ?, updated_at = ?"  # noqa: S608
            " WHERE code = ?",
            (day, now_iso(), cylinder["code"]),
        )
        store.audit(
            conn,
            actor,
            "diveops.cylinder_inspection",
            "dive_cylinder",
            str(cylinder["code"]),
            f"{kind} by {keeper['code']} on {day}",
        )
    return get_cylinder(store, str(cylinder["code"]), as_of=day)


# -- plans and team -----------------------------------------------------------------


def _plan_row(store: Store, code: str) -> Row:
    code = validate_code(code, "plan code")
    row = store.one(
        "SELECT p.*, t.exhibit_code, t.status AS tank_status"
        " FROM dive_plans p JOIN tanks t ON t.code = p.tank_code"
        " WHERE p.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"dive plan {code} does not exist", code="plan_not_found")
    return row


def _team(store: Store, plan_code: str) -> list[Row]:
    return store.all(
        "SELECT m.*, k.name AS keeper_name, k.dive_cert_level,"
        " k.dive_cert_expires_on, k.first_aid_expires_on,"
        " k.status AS keeper_status"
        " FROM dive_team_members m JOIN keepers k ON k.code = m.keeper_code"
        " WHERE m.plan_code = ?"
        " ORDER BY CASE m.role WHEN 'diver' THEN 0 WHEN 'buddy' THEN 1"
        " WHEN 'supervisor' THEN 2 ELSE 3 END, m.keeper_code",
        (plan_code,),
    )


def _enrich_plan(store: Store, plan: Row) -> Row:
    team = _team(store, str(plan["code"]))
    plan["team"] = team
    plan["in_water"] = [m["keeper_code"] for m in team if m["role"] in IN_WATER_ROLES]
    supervisors = [m["keeper_code"] for m in team if m["role"] == "supervisor"]
    plan["supervisor"] = supervisors[0] if supervisors else None
    checks = store.all(
        "SELECT * FROM dive_checks WHERE plan_code = ? ORDER BY item",
        (plan["code"],),
    )
    plan["checks"] = checks
    done = {str(c["item"]) for c in checks}
    plan["checklist_complete"] = done >= set(CHECKLIST)
    plan["checklist_missing"] = [item for item in CHECKLIST if item not in done]
    plan["cylinders"] = store.all(
        "SELECT * FROM dive_cylinder_use WHERE plan_code = ?" " ORDER BY keeper_code",
        (plan["code"],),
    )
    plan["start_time"] = format_minutes(int(plan["start_minute"]))
    return plan


def create_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    purpose: str,
    planned_on: str,
    start_time: str,
    planned_duration_minutes: int = 45,
    max_depth_m: float = 6,
    notes: str = "",
) -> Row:
    code = validate_code(code, "plan code")
    purpose = validate_choice(purpose, PURPOSES, "purpose")
    planned = parse_date(planned_on, "planned_on")
    start_minute = parse_time_minutes(start_time, "start_time")
    planned_duration_minutes = validate_int(
        planned_duration_minutes, "planned_duration_minutes", minimum=5, maximum=240
    )
    if start_minute + planned_duration_minutes > 24 * 60:
        raise ValidationError("dive runs past midnight", code="dive_past_midnight")
    max_depth_m = validate_float(max_depth_m, "max_depth_m", minimum=0.5, maximum=40)
    notes = optional_text(notes, "notes")
    tank = tanks.get_tank(store, tank_code)
    _check_tank_diveable(store, tank, purpose)
    if store.one("SELECT code FROM dive_plans WHERE code = ?", (code,)):
        raise ConflictError(f"dive plan {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO dive_plans (code, tank_code, purpose,"
            " planned_on, start_minute, planned_duration_minutes,"
            " max_depth_m, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                purpose,
                planned,
                start_minute,
                planned_duration_minutes,
                max_depth_m,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "diveops.plan_create",
            "dive_plan",
            code,
            f"{purpose} in {tank['code']} on {planned}",
        )
    return get_plan(store, code)


def get_plan(store: Store, code: str) -> Row:
    return _enrich_plan(store, _plan_row(store, code))


def list_plans(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    planned_on: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("p.tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if status is not None:
        clauses.append("p.status = ?")
        params.append(validate_choice(status, PLAN_STATUSES, "status"))
    if planned_on is not None:
        clauses.append("p.planned_on = ?")
        params.append(parse_date(planned_on, "planned_on"))
    sql = (
        "SELECT p.*, t.exhibit_code, t.status AS tank_status"
        " FROM dive_plans p JOIN tanks t ON t.code = p.tank_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY p.planned_on DESC, p.start_minute, p.code LIMIT ?"
    params.append(limit)
    return [_enrich_plan(store, row) for row in store.all(sql, tuple(params))]


def _require_draft(plan: Row, what: str) -> None:
    if plan["status"] != "draft":
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; {what}"
            " only changes while it is a draft",
            code="plan_not_draft",
        )


def _check_member_eligible(keeper: Row, role: str, planned_on: str) -> None:
    if role == "supervisor":
        if keeper["dive_cert_level"] not in SUPERVISOR_LEVELS:
            raise ConflictError(
                f"supervisor {keeper['code']} holds"
                f" {keeper['dive_cert_level']}; surface supervision"
                " needs rescue level or better",
                code="supervisor_underqualified",
            )
        expires = keeper["dive_cert_expires_on"]
        if not expires or str(expires) < planned_on:
            raise ConflictError(
                f"supervisor {keeper['code']}'s dive certification"
                f" expired on {expires}, before {planned_on}",
                code="dive_cert_expired",
            )
        first_aid = keeper["first_aid_expires_on"]
        if not first_aid or str(first_aid) < planned_on:
            raise ConflictError(
                f"supervisor {keeper['code']} has no first-aid"
                f" certificate in date on {planned_on}",
                code="first_aid_expired",
            )
        return
    if keeper["dive_cert_level"] == "none":
        raise ConflictError(
            f"keeper {keeper['code']} holds no dive certification"
            f" and cannot be {role}",
            code="no_dive_cert",
        )
    expires = keeper["dive_cert_expires_on"]
    if not expires or str(expires) < planned_on:
        raise ConflictError(
            f"keeper {keeper['code']}'s dive certification expired"
            f" on {expires}, before {planned_on}",
            code="dive_cert_expired",
        )


def add_team_member(
    store: Store, actor: str, plan_code: str, *, keeper_code: str, role: str
) -> Row:
    plan = _plan_row(store, plan_code)
    _require_draft(plan, "the team")
    role = validate_choice(role, ROLES, "role")
    keeper = _require_active_keeper(store, keeper_code, "join a dive team")
    _check_member_eligible(keeper, role, str(plan["planned_on"]))
    team = _team(store, str(plan["code"]))
    if any(m["keeper_code"] == keeper["code"] for m in team):
        raise ConflictError(
            f"keeper {keeper['code']} is already on plan {plan['code']};"
            " one person, one role -- the supervisor does not dive",
            code="already_on_team",
        )
    if role == "supervisor" and any(m["role"] == "supervisor" for m in team):
        raise ConflictError(
            f"plan {plan['code']} already has a surface supervisor",
            code="supervisor_exists",
        )
    start = int(plan["start_minute"])
    end = start + int(plan["planned_duration_minutes"])
    clash = store.one(
        "SELECT p.code FROM dive_team_members m"
        " JOIN dive_plans p ON p.code = m.plan_code"
        " WHERE m.keeper_code = ? AND p.planned_on = ?"
        " AND p.status IN ('draft', 'approved', 'in_water')"
        " AND p.code != ?"
        " AND p.start_minute < ?"
        " AND p.start_minute + p.planned_duration_minutes > ?",
        (keeper["code"], plan["planned_on"], plan["code"], end, start),
    )
    if clash:
        raise ConflictError(
            f"keeper {keeper['code']} is already on plan"
            f" {clash['code']} at an overlapping time on"
            f" {plan['planned_on']}",
            code="team_overlap",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO dive_team_members (plan_code, keeper_code,"
            " role, created_at) VALUES (?, ?, ?, ?)",
            (plan["code"], keeper["code"], role, now_iso()),
        )
        store.audit(
            conn,
            actor,
            "diveops.team_add",
            "dive_plan",
            str(plan["code"]),
            f"{keeper['code']} as {role}",
        )
    return get_plan(store, str(plan["code"]))


def remove_team_member(
    store: Store, actor: str, plan_code: str, *, keeper_code: str, reason: str
) -> Row:
    plan = _plan_row(store, plan_code)
    _require_draft(plan, "the team")
    keeper_code = validate_code(keeper_code, "keeper code")
    reason = validate_text(reason, "reason", max_len=300)
    if not store.one(
        "SELECT keeper_code FROM dive_team_members"
        " WHERE plan_code = ? AND keeper_code = ?",
        (plan["code"], keeper_code),
    ):
        raise NotFoundError(
            f"keeper {keeper_code} is not on plan {plan['code']}",
            code="team_member_not_found",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "DELETE FROM dive_cylinder_use WHERE plan_code = ?" " AND keeper_code = ?",
            (plan["code"], keeper_code),
        )
        conn.execute(
            "DELETE FROM dive_team_members WHERE plan_code = ?" " AND keeper_code = ?",
            (plan["code"], keeper_code),
        )
        store.audit(
            conn,
            actor,
            "diveops.team_remove",
            "dive_plan",
            str(plan["code"]),
            f"{keeper_code}: {reason}",
        )
    return get_plan(store, str(plan["code"]))


def record_check(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    item: str,
    keeper_code: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] not in ("draft", "approved"):
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; the"
            " checklist is settled before entry",
            code="invalid_transition",
        )
    item = validate_choice(item, CHECKLIST, "item")
    keeper_code = validate_code(keeper_code, "keeper code")
    if not store.one(
        "SELECT keeper_code FROM dive_team_members"
        " WHERE plan_code = ? AND keeper_code = ?",
        (plan["code"], keeper_code),
    ):
        raise ConflictError(
            f"keeper {keeper_code} is not on the team for"
            f" {plan['code']} and cannot sign its checklist",
            code="checker_not_on_team",
        )
    day = date_or_today(on, "on")
    if day > str(plan["planned_on"]):
        raise ValidationError(
            f"checklist item signed {day}, after the planned dive"
            f" {plan['planned_on']}",
            code="date_order",
        )
    notes = optional_text(notes, "notes", max_len=300)
    if store.one(
        "SELECT item FROM dive_checks WHERE plan_code = ? AND item = ?",
        (plan["code"], item),
    ):
        raise ConflictError(
            f"checklist item {item} is already signed for {plan['code']}",
            code="already_checked",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO dive_checks (plan_code, item, checked_by,"
            " checked_on, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (plan["code"], item, keeper_code, day, notes, now_iso()),
        )
        store.audit(
            conn,
            actor,
            "diveops.check",
            "dive_plan",
            str(plan["code"]),
            f"{item} by {keeper_code}",
        )
    return get_plan(store, str(plan["code"]))


def assign_cylinder(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    cylinder_code: str,
    keeper_code: str,
    start_bar: float,
) -> Row:
    plan = _plan_row(store, plan_code)
    _require_draft(plan, "cylinder assignment")
    cylinder = _enrich_cylinder(
        _cylinder_row(store, cylinder_code), str(plan["planned_on"])
    )
    if cylinder["status"] != "available":
        raise ConflictError(
            f"dive cylinder {cylinder['code']} is {cylinder['status']}",
            code="cylinder_unavailable",
        )
    if cylinder["inspection_overdue"]:
        raise ConflictError(
            f"dive cylinder {cylinder['code']} inspection is overdue"
            f" (visual due {cylinder['visual_due_on']}, hydro due"
            f" {cylinder['hydro_due_on']}) on {plan['planned_on']}",
            code="cylinder_inspection_overdue",
        )
    keeper_code = validate_code(keeper_code, "keeper code")
    member = store.one(
        "SELECT role FROM dive_team_members WHERE plan_code = ?" " AND keeper_code = ?",
        (plan["code"], keeper_code),
    )
    if member is None or member["role"] not in IN_WATER_ROLES:
        raise ConflictError(
            f"keeper {keeper_code} is not an in-water member of"
            f" {plan['code']} and needs no cylinder",
            code="not_in_water",
        )
    start_bar = validate_float(start_bar, "start_bar", minimum=1, maximum=350)
    if start_bar < MIN_START_BAR:
        raise ConflictError(
            f"cylinder {cylinder['code']} starts at {start_bar} bar;"
            f" a working dive needs at least {MIN_START_BAR:g} bar",
            code="cylinder_pressure_low",
        )
    same_plan = store.one(
        "SELECT keeper_code FROM dive_cylinder_use"
        " WHERE plan_code = ? AND cylinder_code = ?"
        " AND keeper_code != ?",
        (plan["code"], cylinder["code"], keeper_code),
    )
    if same_plan:
        raise ConflictError(
            f"dive cylinder {cylinder['code']} is already assigned"
            f" to {same_plan['keeper_code']} on this plan",
            code="cylinder_double_assigned",
        )
    clash = store.one(
        "SELECT u.plan_code FROM dive_cylinder_use u"
        " JOIN dive_plans p ON p.code = u.plan_code"
        " WHERE u.cylinder_code = ? AND p.planned_on = ?"
        " AND p.status IN ('draft', 'approved', 'in_water')"
        " AND p.code != ?",
        (cylinder["code"], plan["planned_on"], plan["code"]),
    )
    if clash:
        raise ConflictError(
            f"dive cylinder {cylinder['code']} is already assigned"
            f" to plan {clash['plan_code']} on {plan['planned_on']}",
            code="cylinder_double_assigned",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO dive_cylinder_use (plan_code, cylinder_code,"
            " keeper_code, start_bar, created_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(plan_code, keeper_code) DO UPDATE SET"
            " cylinder_code = excluded.cylinder_code,"
            " start_bar = excluded.start_bar, end_bar = NULL",
            (plan["code"], cylinder["code"], keeper_code, start_bar, now_iso()),
        )
        store.audit(
            conn,
            actor,
            "diveops.cylinder_assign",
            "dive_plan",
            str(plan["code"]),
            f"{cylinder['code']} to {keeper_code} at {start_bar:g} bar",
        )
    return get_plan(store, str(plan["code"]))


def record_end_pressure(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    keeper_code: str,
    end_bar: float,
) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] not in ("in_water", "completed"):
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; end"
            " pressures are recorded once the team is in the water",
            code="invalid_transition",
        )
    keeper_code = validate_code(keeper_code, "keeper code")
    use = store.one(
        "SELECT * FROM dive_cylinder_use WHERE plan_code = ?" " AND keeper_code = ?",
        (plan["code"], keeper_code),
    )
    if use is None:
        raise NotFoundError(
            f"keeper {keeper_code} has no cylinder on {plan['code']}",
            code="cylinder_use_not_found",
        )
    end_bar = validate_float(end_bar, "end_bar", minimum=0, maximum=350)
    if end_bar > float(use["start_bar"]):
        raise ValidationError(
            f"end pressure {end_bar} bar exceeds the start pressure"
            f" {use['start_bar']} bar",
            code="pressure_increased",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_cylinder_use SET end_bar = ?"
            " WHERE plan_code = ? AND keeper_code = ?",
            (end_bar, plan["code"], keeper_code),
        )
        store.audit(
            conn,
            actor,
            "diveops.cylinder_end",
            "dive_plan",
            str(plan["code"]),
            f"{keeper_code} ended at {end_bar:g} bar",
        )
    return get_plan(store, str(plan["code"]))


# -- approval and execution ----------------------------------------------------------


def approve_plan(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    approver_code: str,
    on: str | None = None,
) -> Row:
    plan = _enrich_plan(store, _plan_row(store, plan_code))
    _require_draft(plan, "approval")
    approver = _require_active_keeper(store, approver_code, "approve dive plans")
    day = date_or_today(on, "on")
    if day > str(plan["planned_on"]):
        raise ValidationError(
            f"approval {day} is after the planned dive {plan['planned_on']}",
            code="date_order",
        )
    if approver["code"] == plan["supervisor"]:
        raise ConflictError(
            "the surface supervisor cannot approve their own dive plan",
            code="approver_is_supervisor",
        )
    tank = tanks.get_tank(store, str(plan["tank_code"]))
    _check_tank_diveable(store, tank, str(plan["purpose"]))
    team = plan["team"]
    divers = [m for m in team if m["role"] == "diver"]
    buddies = [m for m in team if m["role"] == "buddy"]
    if not divers or not buddies:
        raise ConflictError(
            "a working dive needs at least one diver and one buddy"
            f" in the water; plan {plan['code']} has {len(divers)}"
            f" diver(s) and {len(buddies)} buddy(ies)",
            code="buddy_rule",
        )
    if plan["supervisor"] is None:
        raise ConflictError(
            f"plan {plan['code']} has no surface supervisor",
            code="supervisor_missing",
        )
    for member in team:
        keeper = keepers.get_keeper(store, str(member["keeper_code"]))
        if keeper["status"] != "active":
            raise ConflictError(
                f"keeper {keeper['code']} is {keeper['status']} and" " cannot dive",
                code="keeper_not_active",
            )
        _check_member_eligible(keeper, str(member["role"]), str(plan["planned_on"]))
    in_water = [m for m in team if m["role"] in IN_WATER_ROLES]
    depth_limit = min(CERT_LIMITS[str(m["dive_cert_level"])][0] for m in in_water)
    if float(plan["max_depth_m"]) > depth_limit:
        raise ConflictError(
            f"planned depth {plan['max_depth_m']} m exceeds the"
            f" {depth_limit:g} m limit of the weakest in-water"
            " certificate",
            code="depth_over_cert_limit",
        )
    bottom_limit = min(CERT_LIMITS[str(m["dive_cert_level"])][1] for m in in_water)
    if int(plan["planned_duration_minutes"]) > bottom_limit:
        raise ConflictError(
            f"planned bottom time {plan['planned_duration_minutes']}"
            f" minutes exceeds the {bottom_limit}-minute limit of"
            " the weakest in-water certificate",
            code="duration_over_cert_limit",
        )
    if not plan["checklist_complete"]:
        raise ConflictError(
            "pre-dive checklist is incomplete; missing: "
            + ", ".join(plan["checklist_missing"]),
            code="checklist_incomplete",
        )
    assigned = {str(u["keeper_code"]) for u in plan["cylinders"]}
    missing = [m["keeper_code"] for m in in_water if m["keeper_code"] not in assigned]
    if missing:
        raise ConflictError(
            "in-water diver(s) without a cylinder: " + ", ".join(missing),
            code="cylinder_missing",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_plans SET status = 'approved',"
            " approved_by = ?, approved_on = ?, updated_at = ?"
            " WHERE code = ?",
            (approver["code"], day, now_iso(), plan["code"]),
        )
        store.audit(
            conn,
            actor,
            "diveops.plan_approve",
            "dive_plan",
            str(plan["code"]),
            f"approved by {approver['code']}",
        )
    return get_plan(store, str(plan["code"]))


def enter_water(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    on: str | None = None,
    start_time: str | None = None,
) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] != "approved":
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; only an"
            " approved plan enters the water",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day != str(plan["planned_on"]):
        raise ConflictError(
            f"plan {plan['code']} is for {plan['planned_on']}, not"
            f" {day}; replan rather than dive off-plan",
            code="entry_off_plan",
        )
    tank = tanks.get_tank(store, str(plan["tank_code"]))
    _check_tank_diveable(store, tank, str(plan["purpose"]))
    entered_minute = (
        parse_time_minutes(start_time, "start_time")
        if start_time
        else int(plan["start_minute"])
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_plans SET status = 'in_water',"
            " entered_minute = ?, updated_at = ? WHERE code = ?",
            (entered_minute, now_iso(), plan["code"]),
        )
        store.audit(
            conn,
            actor,
            "diveops.plan_enter",
            "dive_plan",
            str(plan["code"]),
            f"entered {format_minutes(entered_minute)}",
        )
    return get_plan(store, str(plan["code"]))


def _validate_incident(store: Store, incident_code: str | None) -> str | None:
    if not incident_code:
        return None
    code = validate_code(incident_code, "incident code")
    if not store.one("SELECT code FROM incidents WHERE code = ?", (code,)):
        raise NotFoundError(
            f"incident {code} does not exist", code="incident_not_found"
        )
    return code


def complete_plan(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    actual_duration_minutes: int,
    findings: str = "",
    visibility_m: float | None = None,
    water_temp_c: float | None = None,
    incident_code: str | None = None,
) -> Row:
    plan = _enrich_plan(store, _plan_row(store, plan_code))
    if plan["status"] != "in_water":
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; only a"
            " team in the water can complete",
            code="invalid_transition",
        )
    actual_duration_minutes = validate_int(
        actual_duration_minutes, "actual_duration_minutes", minimum=1, maximum=480
    )
    findings = optional_text(findings, "findings", max_len=1000)
    if visibility_m is not None:
        visibility_m = validate_float(
            visibility_m, "visibility_m", minimum=0, maximum=100
        )
    if water_temp_c is not None:
        water_temp_c = validate_float(
            water_temp_c, "water_temp_c", minimum=-2, maximum=40
        )
    incident = _validate_incident(store, incident_code)
    missing_end = [
        str(u["keeper_code"]) for u in plan["cylinders"] if u["end_bar"] is None
    ]
    if missing_end:
        raise ConflictError(
            "end pressure not recorded for: " + ", ".join(missing_end),
            code="end_pressure_missing",
        )
    below_reserve = [
        str(u["keeper_code"])
        for u in plan["cylinders"]
        if float(u["end_bar"]) < RESERVE_BAR
    ]
    if below_reserve and not incident:
        raise ConflictError(
            "diver(s) finished below the "
            f"{RESERVE_BAR:g} bar reserve ({', '.join(below_reserve)});"
            " link a safety incident before completing",
            code="below_reserve",
        )
    if (
        actual_duration_minutes > int(plan["planned_duration_minutes"]) + 30
        and not findings
    ):
        raise ValidationError(
            "the dive ran more than 30 minutes over plan;" " findings must explain why",
            code="findings_required",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_plans SET status = 'completed',"
            " actual_duration_minutes = ?, findings = ?,"
            " visibility_m = ?, water_temp_c = ?, incident_code = ?,"
            " updated_at = ? WHERE code = ?",
            (
                actual_duration_minutes,
                findings,
                visibility_m,
                water_temp_c,
                incident,
                now_iso(),
                plan["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "diveops.plan_complete",
            "dive_plan",
            str(plan["code"]),
            f"{actual_duration_minutes} minutes",
        )
    return get_plan(store, str(plan["code"]))


def abort_plan(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    reason: str,
    incident_code: str | None = None,
) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] not in ("approved", "in_water"):
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']}; abort"
            " applies to an approved or in-water plan (cancel a draft)",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    incident = _validate_incident(store, incident_code)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_plans SET status = 'aborted',"
            " abort_reason = ?, incident_code = ?, updated_at = ?"
            " WHERE code = ?",
            (reason, incident, now_iso(), plan["code"]),
        )
        store.audit(
            conn, actor, "diveops.plan_abort", "dive_plan", str(plan["code"]), reason
        )
    return get_plan(store, str(plan["code"]))


def cancel_plan(store: Store, actor: str, plan_code: str, *, reason: str) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] not in ("draft", "approved"):
        raise ConflictError(
            f"dive plan {plan['code']} is {plan['status']} and cannot" " be cancelled",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE dive_plans SET status = 'cancelled',"
            " abort_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), plan["code"]),
        )
        store.audit(
            conn, actor, "diveops.plan_cancel", "dive_plan", str(plan["code"]), reason
        )
    return get_plan(store, str(plan["code"]))


# -- due list and report --------------------------------------------------------------


def due_diveops(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for plan in list_plans(store, limit=1000):
        if plan["status"] == "draft" and str(plan["planned_on"]) <= add_days(day, 1):
            due.append(
                {
                    "code": plan["code"],
                    "kind": "plan-unapproved",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        f"{plan['purpose']} dive planned"
                        f" {plan['planned_on']} is still a draft"
                        + (
                            "; checklist missing "
                            + ", ".join(plan["checklist_missing"])
                            if plan["checklist_missing"]
                            else ""
                        )
                    ),
                    "overdue": str(plan["planned_on"]) < day,
                }
            )
        elif plan["status"] == "in_water" and str(plan["planned_on"]) < day:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "team-still-in-water",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        f"team entered {plan['planned_on']} and the"
                        " plan was never completed or aborted"
                    ),
                    "overdue": True,
                }
            )
        elif plan["status"] == "approved" and str(plan["planned_on"]) < day:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "plan-missed",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        f"approved dive for {plan['planned_on']} never"
                        " entered the water"
                    ),
                    "overdue": True,
                }
            )
    for cylinder in list_cylinders(store, status="available", as_of=day):
        if cylinder["inspection_overdue"]:
            due.append(
                {
                    "code": cylinder["code"],
                    "kind": "cylinder-inspection-overdue",
                    "tank_code": None,
                    "reason": (
                        f"visual due {cylinder['visual_due_on']},"
                        f" hydro due {cylinder['hydro_due_on']}"
                    ),
                    "overdue": True,
                }
            )
        elif cylinder["inspection_due_soon"]:
            due.append(
                {
                    "code": cylinder["code"],
                    "kind": "cylinder-inspection-due",
                    "tank_code": None,
                    "reason": (
                        f"visual due {cylinder['visual_due_on']},"
                        f" hydro due {cylinder['hydro_due_on']}"
                    ),
                    "overdue": False,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def diveops_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS plans,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'aborted' THEN 1 ELSE 0 END)"
            "   AS aborted,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled,"
            " COALESCE(SUM(actual_duration_minutes), 0) AS dive_minutes,"
            " AVG(actual_duration_minutes) AS avg_minutes,"
            " SUM(CASE WHEN incident_code IS NOT NULL THEN 1 ELSE 0 END)"
            "   AS with_incident,"
            " MAX(max_depth_m) AS deepest_m"
            " FROM dive_plans WHERE planned_on BETWEEN ? AND ?",
            (start, day),
        ),
        "dive plan totals",
    )
    by_purpose = store.all(
        "SELECT purpose, COUNT(*) AS plans,"
        " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
        "   AS completed"
        " FROM dive_plans WHERE planned_on BETWEEN ? AND ?"
        " GROUP BY purpose ORDER BY plans DESC, purpose",
        (start, day),
    )
    gas = require_row(
        store.one(
            "SELECT COUNT(*) AS cylinder_uses,"
            " SUM(CASE WHEN end_bar IS NOT NULL AND end_bar < ?"
            "   THEN 1 ELSE 0 END) AS below_reserve,"
            " AVG(CASE WHEN end_bar IS NOT NULL"
            "   THEN start_bar - end_bar END) AS avg_gas_used_bar"
            " FROM dive_cylinder_use u"
            " JOIN dive_plans p ON p.code = u.plan_code"
            " WHERE p.planned_on BETWEEN ? AND ?",
            (RESERVE_BAR, start, day),
        ),
        "cylinder use totals",
    )
    plans = int(totals["plans"] or 0)
    avg_minutes = totals["avg_minutes"]
    avg_gas = gas["avg_gas_used_bar"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "plans": plans,
        "completed": int(totals["completed"] or 0),
        "aborted": int(totals["aborted"] or 0),
        "cancelled": int(totals["cancelled"] or 0),
        "completion_percent": percent(float(totals["completed"] or 0), float(plans)),
        "dive_minutes": int(totals["dive_minutes"] or 0),
        "avg_duration_minutes": (
            round(float(avg_minutes), 1) if avg_minutes is not None else None
        ),
        "deepest_m": totals["deepest_m"],
        "plans_with_incident": int(totals["with_incident"] or 0),
        "cylinder_uses": int(gas["cylinder_uses"] or 0),
        "below_reserve_finishes": int(gas["below_reserve"] or 0),
        "avg_gas_used_bar": round(float(avg_gas), 1) if avg_gas is not None else None,
        "by_purpose": by_purpose,
        "due": len(due_diveops(store, as_of=day)),
    }
