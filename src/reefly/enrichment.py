"""Enrichment programme: approvals, rotation plans and item care.

The welfare module owns enrichment items and scored sessions. This
module is the programme that runs them: which items are approved
for which species, a rotation plan per tank that guarantees
variety, scheduled slots that become scored sessions, and the
cleaning/repair loop an item passes through between uses.

Rules that make it more than a register:

* An item is approved per species by an active keeper, with
  conditions; approval can be suspended with a reason. A slot may
  only be scheduled when the item is approved for at least one
  species actually resident in the plan's tank -- approving a
  scent trail for seahorses does not put it in the shark tank.
* A rotation plan declares a variety window: the same item may not
  be scheduled again within that many days on the same plan, so
  novelty is enforced by the calendar, not by memory. Plans also
  carry a minimum distinct-kinds target the report measures the
  trailing window against.
* Completing a slot writes the scored welfare session (engagement
  and outcome must agree), links it to the slot, and sends the
  item to needs-cleaning: it cannot be scheduled again until a
  keeper cleans it. Damage flags it in-repair; a completed repair
  returns it to needs-cleaning, never straight back into a tank.
* The due list surfaces overdue slots, active plans with nothing
  scheduled in the coming week, items stuck in cleaning or repair,
  and plans whose trailing variety or mean engagement has fallen
  below their targets.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers, specimens, tanks, welfare
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

PLAN_STATUSES = ("active", "paused", "retired")
SLOT_STATUSES = ("scheduled", "done", "skipped", "cancelled")
ITEM_STATES = ("available", "needs-cleaning", "in-repair", "quarantined")
CARE_KINDS = ("cleaning", "repair-flag", "repair-done", "quarantine", "release")
# Outcome contribution to the response score, beside engagement 0-5.
OUTCOME_SCORE = {"engaged": 2, "ignored": 0, "avoided": -1, "aggressive": -2}
CLEANING_STALE_DAYS = 2
REPAIR_STALE_DAYS = 14
SCHEDULE_HORIZON_DAYS = 7


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _item_state(store: Store, item_code: str) -> Row:
    row = store.one(
        "SELECT * FROM enrichment_item_states WHERE item_code = ?",
        (item_code,),
    )
    if row is None:
        return {
            "item_code": item_code,
            "state": "available",
            "since_on": None,
            "reason": "",
            "updated_by": None,
        }
    return row


def _set_item_state(
    conn: sqlite3.Connection,
    item_code: str,
    state: str,
    on: str,
    reason: str,
    keeper_code: str,
) -> None:
    conn.execute(
        "INSERT INTO enrichment_item_states (item_code, state,"
        " since_on, reason, updated_by, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(item_code) DO UPDATE SET state = excluded.state,"
        " since_on = excluded.since_on, reason = excluded.reason,"
        " updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        (item_code, state, on, reason, keeper_code, now_iso(), now_iso()),
    )


# -- species approvals -------------------------------------------------------------


def approve_item(
    store: Store,
    actor: str,
    *,
    item_code: str,
    species_code: str,
    keeper_code: str,
    on: str | None = None,
    conditions: str = "",
) -> Row:
    item = welfare.get_item(store, item_code)
    if item["status"] != "active":
        raise ConflictError(
            f"enrichment item {item['code']} is {item['status']} and"
            " cannot be approved",
            code="item_not_active",
        )
    species_code = validate_code(species_code, "species code")
    if not store.one("SELECT code FROM species WHERE code = ?", (species_code,)):
        raise NotFoundError(
            f"species {species_code} does not exist", code="species_not_found"
        )
    keeper = _require_active_keeper(store, keeper_code, "approve enrichment")
    day = date_or_today(on, "on")
    conditions = optional_text(conditions, "conditions", max_len=300)
    existing = store.one(
        "SELECT status FROM enrichment_approvals"
        " WHERE item_code = ? AND species_code = ?",
        (item["code"], species_code),
    )
    if existing and existing["status"] == "approved":
        raise ConflictError(
            f"item {item['code']} is already approved for {species_code}",
            code="already_approved",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO enrichment_approvals (item_code, species_code,"
            " status, approved_by, approved_on, conditions,"
            " suspended_reason, created_at, updated_at)"
            " VALUES (?, ?, 'approved', ?, ?, ?, '', ?, ?)"
            " ON CONFLICT(item_code, species_code) DO UPDATE SET"
            " status = 'approved', approved_by = excluded.approved_by,"
            " approved_on = excluded.approved_on,"
            " conditions = excluded.conditions, suspended_reason = '',"
            " updated_at = excluded.updated_at",
            (
                item["code"],
                species_code,
                keeper["code"],
                day,
                conditions,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "enrichment.approve",
            "enrichment_item",
            str(item["code"]),
            f"approved for {species_code}",
        )
    return require_row(
        store.one(
            "SELECT * FROM enrichment_approvals"
            " WHERE item_code = ? AND species_code = ?",
            (item["code"], species_code),
        ),
        "approval",
    )


def suspend_approval(
    store: Store,
    actor: str,
    *,
    item_code: str,
    species_code: str,
    reason: str,
) -> Row:
    item_code = validate_code(item_code, "item code")
    species_code = validate_code(species_code, "species code")
    reason = validate_text(reason, "reason", max_len=300)
    row = store.one(
        "SELECT * FROM enrichment_approvals"
        " WHERE item_code = ? AND species_code = ?",
        (item_code, species_code),
    )
    if row is None:
        raise NotFoundError(
            f"item {item_code} has no approval for {species_code}",
            code="approval_not_found",
        )
    if row["status"] == "suspended":
        raise ConflictError(
            f"approval of {item_code} for {species_code} is already" " suspended",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE enrichment_approvals SET status = 'suspended',"
            " suspended_reason = ?, updated_at = ?"
            " WHERE item_code = ? AND species_code = ?",
            (reason, now_iso(), item_code, species_code),
        )
        store.audit(
            conn,
            actor,
            "enrichment.suspend",
            "enrichment_item",
            item_code,
            f"suspended for {species_code}: {reason}",
        )
    return require_row(
        store.one(
            "SELECT * FROM enrichment_approvals"
            " WHERE item_code = ? AND species_code = ?",
            (item_code, species_code),
        ),
        "approval",
    )


def list_approvals(
    store: Store,
    *,
    item_code: str | None = None,
    species_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if item_code is not None:
        clauses.append("a.item_code = ?")
        params.append(validate_code(item_code, "item code"))
    if species_code is not None:
        clauses.append("a.species_code = ?")
        params.append(validate_code(species_code, "species code"))
    if status is not None:
        clauses.append("a.status = ?")
        params.append(validate_choice(status, ("approved", "suspended"), "status"))
    sql = (
        "SELECT a.*, i.kind AS item_kind, i.name AS item_name"
        " FROM enrichment_approvals a"
        " JOIN enrichment_items i ON i.code = a.item_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY a.item_code, a.species_code"
    return store.all(sql, tuple(params))


def _approved_resident_species(
    store: Store, item_code: str, tank_code: str
) -> list[str]:
    rows = store.all(
        "SELECT DISTINCT a.species_code FROM enrichment_approvals a"
        " JOIN specimens sp ON sp.species_code = a.species_code"
        " WHERE a.item_code = ? AND a.status = 'approved'"
        " AND sp.tank_code = ? AND sp.status IN ('resident', 'quarantine')",
        (item_code, tank_code),
    )
    return [str(row["species_code"]) for row in rows]


# -- rotation plans ------------------------------------------------------------------


def _plan_row(store: Store, code: str) -> Row:
    code = validate_code(code, "plan code")
    row = store.one(
        "SELECT p.*, t.exhibit_code, t.status AS tank_status"
        " FROM enrichment_plans p JOIN tanks t ON t.code = p.tank_code"
        " WHERE p.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"enrichment plan {code} does not exist", code="plan_not_found"
        )
    return row


def _plan_variety(store: Store, plan: Row, as_of: str) -> Row:
    window = int(plan["variety_window_days"])
    start = add_days(as_of, -window + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(DISTINCT s.item_code) AS items,"
            " COUNT(DISTINCT i.kind) AS kinds, COUNT(*) AS sessions,"
            " AVG(es.engagement) AS avg_engagement"
            " FROM enrichment_slots s"
            " JOIN enrichment_items i ON i.code = s.item_code"
            " LEFT JOIN enrichment_sessions es ON es.id = s.session_id"
            " WHERE s.plan_code = ? AND s.status = 'done'"
            " AND s.scheduled_on BETWEEN ? AND ?",
            (plan["code"], start, as_of),
        ),
        "plan variety",
    )
    plan["window_items"] = int(totals["items"] or 0)
    plan["window_kinds"] = int(totals["kinds"] or 0)
    plan["window_sessions"] = int(totals["sessions"] or 0)
    avg = totals["avg_engagement"]
    plan["window_avg_engagement"] = round(float(avg), 2) if avg is not None else None
    plan["variety_met"] = plan["window_kinds"] >= int(plan["min_kinds"])
    plan["engagement_met"] = bool(
        avg is not None and float(avg) >= float(plan["min_avg_engagement"])
    )
    return plan


def _enrich_plan(store: Store, plan: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS slots,"
            " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END)"
            "   AS scheduled,"
            " SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done,"
            " SUM(CASE WHEN status = 'skipped' THEN 1 ELSE 0 END)"
            "   AS skipped,"
            " MIN(CASE WHEN status = 'scheduled' THEN scheduled_on END)"
            "   AS next_slot_on"
            " FROM enrichment_slots WHERE plan_code = ?",
            (plan["code"],),
        ),
        "plan totals",
    )
    plan["slots"] = int(totals["slots"] or 0)
    plan["scheduled"] = int(totals["scheduled"] or 0)
    plan["done"] = int(totals["done"] or 0)
    plan["skipped"] = int(totals["skipped"] or 0)
    plan["next_slot_on"] = totals["next_slot_on"]
    return _plan_variety(store, plan, as_of)


def create_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    name: str,
    variety_window_days: int = 7,
    min_kinds: int = 3,
    min_avg_engagement: float = 2.5,
    starts_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "plan code")
    name = validate_text(name, "name")
    variety_window_days = validate_int(
        variety_window_days, "variety_window_days", minimum=1, maximum=90
    )
    min_kinds = validate_int(min_kinds, "min_kinds", minimum=1, maximum=8)
    min_avg_engagement = validate_float(
        min_avg_engagement, "min_avg_engagement", minimum=0, maximum=5
    )
    starts = date_or_today(starts_on, "starts_on")
    notes = optional_text(notes, "notes")
    tank = tanks.get_tank(store, tank_code)
    if tank["status"] in ("maintenance", "decommissioned"):
        raise ConflictError(
            f"tank {tank['code']} is {tank['status']}; an enrichment"
            " plan needs animals in residence",
            code="tank_not_resident",
        )
    if store.one("SELECT code FROM enrichment_plans WHERE code = ?", (code,)):
        raise ConflictError(
            f"enrichment plan {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO enrichment_plans (code, tank_code, name,"
            " variety_window_days, min_kinds, min_avg_engagement,"
            " starts_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                name,
                variety_window_days,
                min_kinds,
                min_avg_engagement,
                starts,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "enrichment.plan_create",
            "enrichment_plan",
            code,
            f"{name} for {tank['code']}",
        )
    return get_plan(store, code, as_of=starts)


def get_plan(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_plan(store, _plan_row(store, code), day)


def list_plans(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("p.tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if status is not None:
        clauses.append("p.status = ?")
        params.append(validate_choice(status, PLAN_STATUSES, "status"))
    sql = (
        "SELECT p.*, t.exhibit_code, t.status AS tank_status"
        " FROM enrichment_plans p JOIN tanks t ON t.code = p.tank_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY p.tank_code, p.code"
    return [_enrich_plan(store, row, day) for row in store.all(sql, tuple(params))]


def set_plan_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    plan = _plan_row(store, code)
    status = validate_choice(status, PLAN_STATUSES, "status")
    if plan["status"] == "retired":
        raise ConflictError(
            f"enrichment plan {plan['code']} is retired",
            code="invalid_transition",
        )
    if plan["status"] == status:
        raise ConflictError(
            f"enrichment plan {plan['code']} is already {status}",
            code="no_change",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        if status in ("paused", "retired"):
            conn.execute(
                "UPDATE enrichment_slots SET status = 'cancelled',"
                " skip_reason = ?, updated_at = ?"
                " WHERE plan_code = ? AND status = 'scheduled'"
                " AND scheduled_on >= ?",
                (f"plan {status}: {reason}", now_iso(), plan["code"], day),
            )
        conn.execute(
            "UPDATE enrichment_plans SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), plan["code"]),
        )
        store.audit(
            conn,
            actor,
            "enrichment.plan_status",
            "enrichment_plan",
            str(plan["code"]),
            f"{plan['status']} -> {status}: {reason}",
        )
    return get_plan(store, str(plan["code"]), as_of=day)


# -- slots ----------------------------------------------------------------------------


def _slot_row(store: Store, slot_id: int) -> Row:
    slot_id = validate_int(slot_id, "slot id", minimum=1)
    row = store.one(
        "SELECT s.*, p.tank_code, p.variety_window_days, i.kind AS item_kind,"
        " i.name AS item_name"
        " FROM enrichment_slots s"
        " JOIN enrichment_plans p ON p.code = s.plan_code"
        " JOIN enrichment_items i ON i.code = s.item_code"
        " WHERE s.id = ?",
        (slot_id,),
    )
    if row is None:
        raise NotFoundError(
            f"enrichment slot {slot_id} does not exist", code="slot_not_found"
        )
    return row


def schedule_slot(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    item_code: str,
    keeper_code: str,
    scheduled_on: str,
    notes: str = "",
) -> Row:
    plan = _plan_row(store, plan_code)
    if plan["status"] != "active":
        raise ConflictError(
            f"enrichment plan {plan['code']} is {plan['status']};"
            " slots schedule only on an active plan",
            code="plan_not_active",
        )
    keeper = _require_active_keeper(store, keeper_code, "schedule enrichment")
    day = parse_date(scheduled_on, "scheduled_on")
    if day < str(plan["starts_on"]):
        raise ValidationError(
            f"slot {day} is before the plan start {plan['starts_on']}",
            code="date_order",
        )
    item = welfare.get_item(store, item_code)
    if item["status"] != "active":
        raise ConflictError(
            f"enrichment item {item['code']} is {item['status']}",
            code="item_not_active",
        )
    if item["tank_code"] not in (None, plan["tank_code"]):
        raise ConflictError(
            f"item {item['code']} belongs to tank {item['tank_code']},"
            f" not {plan['tank_code']}",
            code="item_tank_mismatch",
        )
    state = _item_state(store, str(item["code"]))
    if state["state"] != "available":
        raise ConflictError(
            f"item {item['code']} is {state['state']} since"
            f" {state['since_on']} and cannot be scheduled",
            code="item_not_available",
        )
    approved = _approved_resident_species(
        store, str(item["code"]), str(plan["tank_code"])
    )
    if not approved:
        raise ConflictError(
            f"item {item['code']} is not approved for any species"
            f" resident in {plan['tank_code']}",
            code="item_not_approved",
        )
    window = int(plan["variety_window_days"])
    clash = store.one(
        "SELECT scheduled_on FROM enrichment_slots"
        " WHERE plan_code = ? AND item_code = ?"
        " AND status IN ('scheduled', 'done')"
        " AND ABS(julianday(scheduled_on) - julianday(?)) < ?"
        " ORDER BY scheduled_on LIMIT 1",
        (plan["code"], item["code"], day, window),
    )
    if clash:
        raise ConflictError(
            f"item {item['code']} is already on plan {plan['code']}"
            f" on {clash['scheduled_on']}, inside the {window}-day"
            " variety window",
            code="variety_window",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO enrichment_slots (plan_code, item_code,"
            " keeper_code, scheduled_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                plan["code"],
                item["code"],
                keeper["code"],
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        slot_id = int(require_row(cursor.lastrowid, "slot id"))
        store.audit(
            conn,
            actor,
            "enrichment.schedule",
            "enrichment_plan",
            str(plan["code"]),
            f"{item['code']} on {day} for {', '.join(approved)}",
        )
    return get_slot(store, slot_id)


def get_slot(store: Store, slot_id: int) -> Row:
    slot = _slot_row(store, slot_id)
    if slot["session_id"] is not None:
        session = store.one(
            "SELECT * FROM enrichment_sessions WHERE id = ?",
            (slot["session_id"],),
        )
        slot["engagement"] = session["engagement"] if session else None
        slot["outcome"] = session["outcome"] if session else None
        slot["response_score"] = (
            int(session["engagement"]) + OUTCOME_SCORE[str(session["outcome"])]
            if session
            else None
        )
    else:
        slot["engagement"] = None
        slot["outcome"] = None
        slot["response_score"] = None
    return slot


def list_slots(
    store: Store,
    *,
    plan_code: str | None = None,
    item_code: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if plan_code is not None:
        clauses.append("s.plan_code = ?")
        params.append(validate_code(plan_code, "plan code"))
    if item_code is not None:
        clauses.append("s.item_code = ?")
        params.append(validate_code(item_code, "item code"))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SLOT_STATUSES, "status"))
    sql = (
        "SELECT s.*, p.tank_code, p.variety_window_days,"
        " i.kind AS item_kind, i.name AS item_name"
        " FROM enrichment_slots s"
        " JOIN enrichment_plans p ON p.code = s.plan_code"
        " JOIN enrichment_items i ON i.code = s.item_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.scheduled_on DESC, s.id DESC LIMIT ?"
    params.append(limit)
    return [get_slot(store, int(row["id"])) for row in store.all(sql, tuple(params))]


def complete_slot(
    store: Store,
    actor: str,
    slot_id: int,
    *,
    keeper_code: str,
    engagement: int,
    outcome: str = "engaged",
    duration_minutes: float = 30,
    specimen_code: str | None = None,
    on: str | None = None,
    notes: str = "",
) -> Row:
    slot = _slot_row(store, slot_id)
    if slot["status"] != "scheduled":
        raise ConflictError(
            f"enrichment slot {slot['id']} is {slot['status']}; only"
            " a scheduled slot can be completed",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "run enrichment")
    engagement = validate_int(engagement, "engagement", minimum=0, maximum=5)
    outcome = validate_choice(outcome, welfare.SESSION_OUTCOMES, "outcome")
    if engagement == 0 and outcome == "engaged":
        raise ValidationError(
            "engagement 0 cannot have outcome 'engaged'",
            code="engagement_outcome_mismatch",
        )
    if outcome == "aggressive" and engagement > 2:
        raise ValidationError(
            "an aggressive response cannot score engagement above 2",
            code="engagement_outcome_mismatch",
        )
    duration_minutes = validate_float(
        duration_minutes, "duration_minutes", minimum=1, maximum=1440
    )
    day = date_or_today(on, "on")
    if day < str(slot["scheduled_on"]):
        raise ValidationError(
            f"session {day} is before the scheduled slot" f" {slot['scheduled_on']}",
            code="date_order",
        )
    specimen = None
    if specimen_code:
        specimen = specimens.get_specimen(store, specimen_code)
        if specimen["tank_code"] != slot["tank_code"]:
            raise ConflictError(
                f"specimen {specimen['code']} lives in"
                f" {specimen['tank_code']}, not {slot['tank_code']}",
                code="specimen_tank_mismatch",
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO enrichment_sessions (item_code, specimen_code,"
            " tank_code, session_on, duration_minutes, engagement,"
            " outcome, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                slot["item_code"],
                specimen["code"] if specimen else None,
                slot["tank_code"],
                day,
                duration_minutes,
                engagement,
                outcome,
                keeper["code"],
                notes,
                now_iso(),
            ),
        )
        session_id = int(require_row(cursor.lastrowid, "session id"))
        conn.execute(
            "UPDATE enrichment_slots SET status = 'done',"
            " session_id = ?, completed_on = ?, updated_at = ?"
            " WHERE id = ?",
            (session_id, day, now_iso(), slot["id"]),
        )
        _set_item_state(
            conn,
            str(slot["item_code"]),
            "needs-cleaning",
            day,
            f"used in slot {slot['id']}",
            str(keeper["code"]),
        )
        conn.execute(
            "INSERT INTO enrichment_care (item_code, kind, keeper_code,"
            " care_on, notes, created_at) VALUES (?, 'use', ?, ?, ?, ?)",
            (slot["item_code"], keeper["code"], day, f"slot {slot['id']}", now_iso()),
        )
        store.audit(
            conn,
            actor,
            "enrichment.complete",
            "enrichment_plan",
            str(slot["plan_code"]),
            f"{slot['item_code']} engagement {engagement} {outcome}",
        )
    return get_slot(store, int(slot["id"]))


def skip_slot(
    store: Store, actor: str, slot_id: int, *, reason: str, on: str | None = None
) -> Row:
    slot = _slot_row(store, slot_id)
    if slot["status"] != "scheduled":
        raise ConflictError(
            f"enrichment slot {slot['id']} is {slot['status']} and"
            " cannot be skipped",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE enrichment_slots SET status = 'skipped',"
            " skip_reason = ?, completed_on = ?, updated_at = ?"
            " WHERE id = ?",
            (reason, day, now_iso(), slot["id"]),
        )
        store.audit(
            conn,
            actor,
            "enrichment.skip",
            "enrichment_plan",
            str(slot["plan_code"]),
            f"slot {slot['id']}: {reason}",
        )
    return get_slot(store, int(slot["id"]))


# -- item care -------------------------------------------------------------------------


def item_care(
    store: Store,
    actor: str,
    item_code: str,
    *,
    kind: str,
    keeper_code: str,
    on: str | None = None,
    reason: str = "",
) -> Row:
    """Move an item through cleaning/repair/quarantine states.

    cleaning: needs-cleaning -> available. repair-flag: available or
    needs-cleaning -> in-repair (reason required). repair-done:
    in-repair -> needs-cleaning. quarantine: any state but
    quarantined -> quarantined (reason required). release:
    quarantined -> needs-cleaning.
    """
    item = welfare.get_item(store, item_code)
    kind = validate_choice(kind, CARE_KINDS, "kind")
    keeper = _require_active_keeper(store, keeper_code, "care for enrichment items")
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    state = _item_state(store, str(item["code"]))
    current = str(state["state"])
    transitions = {
        "cleaning": (("needs-cleaning",), "available"),
        "repair-flag": (("available", "needs-cleaning"), "in-repair"),
        "repair-done": (("in-repair",), "needs-cleaning"),
        "quarantine": (("available", "needs-cleaning", "in-repair"), "quarantined"),
        "release": (("quarantined",), "needs-cleaning"),
    }
    allowed, target = transitions[kind]
    if current not in allowed:
        raise ConflictError(
            f"item {item['code']} is {current}; {kind} needs it to"
            f" be {' or '.join(allowed)}",
            code="invalid_transition",
        )
    if kind in ("repair-flag", "quarantine") and not reason:
        raise ValidationError(f"{kind} needs a reason", code="reason_required")
    if state["since_on"] and day < str(state["since_on"]):
        raise ValidationError(
            f"care {day} is before the item entered {current} on"
            f" {state['since_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        _set_item_state(
            conn, str(item["code"]), target, day, reason, str(keeper["code"])
        )
        conn.execute(
            "INSERT INTO enrichment_care (item_code, kind, keeper_code,"
            " care_on, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (item["code"], kind, keeper["code"], day, reason, now_iso()),
        )
        store.audit(
            conn,
            actor,
            f"enrichment.care.{kind}",
            "enrichment_item",
            str(item["code"]),
            f"{current} -> {target}" + (f": {reason}" if reason else ""),
        )
    return get_item_state(store, str(item["code"]), as_of=day)


def get_item_state(store: Store, item_code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    item = welfare.get_item(store, item_code)
    state = _item_state(store, str(item["code"]))
    state["item_kind"] = item["kind"]
    state["item_status"] = item["status"]
    state["tank_code"] = item["tank_code"]
    state["days_in_state"] = (
        days_between(str(state["since_on"]), day) if state["since_on"] else 0
    )
    state["care_history"] = store.all(
        "SELECT * FROM enrichment_care WHERE item_code = ?"
        " ORDER BY care_on DESC, id DESC LIMIT 20",
        (item["code"],),
    )
    return state


def list_item_states(
    store: Store, *, state: str | None = None, as_of: str | None = None
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    if state is not None:
        validate_choice(state, ITEM_STATES, "state")
    rows = store.all(
        "SELECT i.code AS item_code, i.kind AS item_kind,"
        " i.status AS item_status, i.tank_code,"
        " COALESCE(s.state, 'available') AS state, s.since_on,"
        " COALESCE(s.reason, '') AS reason, s.updated_by"
        " FROM enrichment_items i"
        " LEFT JOIN enrichment_item_states s ON s.item_code = i.code"
        " ORDER BY i.code"
    )
    result = []
    for row in rows:
        if state is not None and row["state"] != state:
            continue
        row["days_in_state"] = (
            days_between(str(row["since_on"]), day) if row["since_on"] else 0
        )
        result.append(row)
    return result


# -- due list and report ---------------------------------------------------------------


def due_enrichment(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for slot in list_slots(store, status="scheduled", limit=1000):
        if str(slot["scheduled_on"]) < day:
            due.append(
                {
                    "code": slot["plan_code"],
                    "kind": "slot-overdue",
                    "tank_code": slot["tank_code"],
                    "reason": (
                        f"{slot['item_code']} was scheduled"
                        f" {slot['scheduled_on']} and never ran"
                    ),
                    "overdue": True,
                }
            )
    horizon = add_days(day, SCHEDULE_HORIZON_DAYS)
    for plan in list_plans(store, status="active", as_of=day):
        upcoming = int(
            store.scalar(
                "SELECT COUNT(*) FROM enrichment_slots"
                " WHERE plan_code = ? AND status = 'scheduled'"
                " AND scheduled_on BETWEEN ? AND ?",
                (plan["code"], day, horizon),
            )
            or 0
        )
        if upcoming == 0:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "plan-unscheduled",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        "no slot scheduled in the next" f" {SCHEDULE_HORIZON_DAYS} days"
                    ),
                    "overdue": False,
                }
            )
        mature = days_between(str(plan["starts_on"]), day) >= int(
            plan["variety_window_days"]
        )
        if mature and not plan["variety_met"]:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "variety-below-target",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        f"{plan['window_kinds']} kind(s) in the last"
                        f" {plan['variety_window_days']} days, target"
                        f" {plan['min_kinds']}"
                    ),
                    "overdue": False,
                }
            )
        if mature and not plan["engagement_met"]:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "engagement-below-target",
                    "tank_code": plan["tank_code"],
                    "reason": (
                        "mean engagement "
                        + (
                            str(plan["window_avg_engagement"])
                            if plan["window_avg_engagement"] is not None
                            else "none (no sessions)"
                        )
                        + f" in the window, target"
                        f" {plan['min_avg_engagement']}"
                    ),
                    "overdue": False,
                }
            )
    for state in list_item_states(store, as_of=day):
        if (
            state["state"] == "needs-cleaning"
            and int(state["days_in_state"]) > CLEANING_STALE_DAYS
        ):
            due.append(
                {
                    "code": state["item_code"],
                    "kind": "cleaning-stale",
                    "tank_code": state["tank_code"],
                    "reason": (f"awaiting cleaning since {state['since_on']}"),
                    "overdue": True,
                }
            )
        elif (
            state["state"] == "in-repair"
            and int(state["days_in_state"]) > REPAIR_STALE_DAYS
        ):
            due.append(
                {
                    "code": state["item_code"],
                    "kind": "repair-stale",
                    "tank_code": state["tank_code"],
                    "reason": f"in repair since {state['since_on']}",
                    "overdue": True,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def enrichment_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS slots,"
            " SUM(CASE WHEN s.status = 'done' THEN 1 ELSE 0 END) AS done,"
            " SUM(CASE WHEN s.status = 'skipped' THEN 1 ELSE 0 END)"
            "   AS skipped,"
            " SUM(CASE WHEN s.status = 'scheduled' THEN 1 ELSE 0 END)"
            "   AS scheduled,"
            " AVG(es.engagement) AS avg_engagement,"
            " SUM(CASE WHEN es.outcome = 'aggressive' THEN 1 ELSE 0 END)"
            "   AS aggressive"
            " FROM enrichment_slots s"
            " LEFT JOIN enrichment_sessions es ON es.id = s.session_id"
            " WHERE s.scheduled_on BETWEEN ? AND ?",
            (start, day),
        ),
        "enrichment slot totals",
    )
    by_kind = store.all(
        "SELECT i.kind AS kind, COUNT(*) AS sessions,"
        " AVG(es.engagement) AS avg_engagement"
        " FROM enrichment_slots s"
        " JOIN enrichment_items i ON i.code = s.item_code"
        " JOIN enrichment_sessions es ON es.id = s.session_id"
        " WHERE s.status = 'done'"
        " AND s.scheduled_on BETWEEN ? AND ?"
        " GROUP BY i.kind ORDER BY sessions DESC, i.kind",
        (start, day),
    )
    for row in by_kind:
        avg = row["avg_engagement"]
        row["avg_engagement"] = round(float(avg), 2) if avg is not None else None
    plans = list_plans(store, status="active", as_of=day)
    below = [
        str(plan["code"])
        for plan in plans
        if (
            days_between(str(plan["starts_on"]), day)
            >= int(plan["variety_window_days"])
            and not plan["variety_met"]
        )
        or (
            days_between(str(plan["starts_on"]), day)
            >= int(plan["variety_window_days"])
            and not plan["engagement_met"]
        )
    ]
    states = list_item_states(store, as_of=day)
    slots = int(totals["slots"] or 0)
    avg_engagement = totals["avg_engagement"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "slots": slots,
        "done": int(totals["done"] or 0),
        "skipped": int(totals["skipped"] or 0),
        "scheduled": int(totals["scheduled"] or 0),
        "completion_percent": percent(float(totals["done"] or 0), float(slots)),
        "avg_engagement": (
            round(float(avg_engagement), 2) if avg_engagement is not None else None
        ),
        "aggressive_sessions": int(totals["aggressive"] or 0),
        "active_plans": len(plans),
        "plans_below_target": below,
        "items_needs_cleaning": sum(
            1 for s in states if s["state"] == "needs-cleaning"
        ),
        "items_in_repair": sum(1 for s in states if s["state"] == "in-repair"),
        "items_quarantined": sum(1 for s in states if s["state"] == "quarantined"),
        "by_kind": by_kind,
        "due": len(due_enrichment(store, as_of=day)),
    }
