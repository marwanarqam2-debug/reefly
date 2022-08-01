"""Safety: incidents, corrective actions, drills and the hazard register.

An aquarium combines large volumes of water, electricity, chemicals,
wild animals and the public, so safety work is modelled as tracked
state rather than notes:

* Incidents move reported -> contained -> investigating -> resolved ->
  closed. Containment and resolution each demand a written record,
  closing demands a root cause, no open corrective actions, and --
  where the incident is reportable -- evidence the regulator was told.
* Reportability is derived, not remembered: animal escapes, chemical
  spills and high/critical injuries to staff or visitors always need
  a regulatory report, whatever the reporter ticked.
* Every severity has a containment target (critical: same day, high:
  one day, medium: three, low: seven) and breaches surface in the
  overdue report alongside overdue corrective actions.
* Drills run on a per-kind cadence; a failed drill shortens the next
  due date to thirty days and cannot be recorded without findings.
* Hazards carry a 5x5 likelihood/severity score with a risk band;
  extreme risks need documented controls and a review inside thirty
  days, and reviews record the residual score after controls.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly import equipment as equipment_mod
from reefly import exhibits as exhibits_mod
from reefly import keepers as keepers_mod
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    format_money,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

INCIDENT_KINDS = (
    "animal-escape",
    "animal-injury",
    "staff-injury",
    "visitor-injury",
    "water-leak",
    "equipment-failure",
    "power-outage",
    "chemical-spill",
    "security",
    "weather",
    "near-miss",
    "other",
)
SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("reported", "contained", "investigating", "resolved", "closed")
ACTION_STATUSES = ("open", "in-progress", "done", "cancelled")
DRILL_KINDS = (
    "fire",
    "evacuation",
    "animal-escape",
    "power-loss",
    "first-aid",
    "flood",
    "chemical-spill",
)
DRILL_RESULTS = ("pass", "conditional", "fail")
HAZARD_CATEGORIES = (
    "animal",
    "water",
    "electrical",
    "chemical",
    "slip-trip",
    "height",
    "machinery",
    "public",
    "other",
)
HAZARD_STATUSES = ("open", "mitigated", "closed")

# Days from occurrence to containment before the incident is overdue.
CONTAINMENT_TARGET_DAYS = {"critical": 0, "high": 1, "medium": 3, "low": 7}
# Days from occurrence to resolution before escalation.
RESOLUTION_TARGET_DAYS = {"critical": 7, "high": 14, "medium": 30, "low": 60}
# Routine drill cadence per kind, in days.
DRILL_CADENCE_DAYS = {
    "fire": 180,
    "evacuation": 180,
    "animal-escape": 90,
    "power-loss": 90,
    "first-aid": 365,
    "flood": 365,
    "chemical-spill": 180,
}
FAILED_DRILL_RETRY_DAYS = 30
CONDITIONAL_DRILL_RETRY_DAYS = 60


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _add_days(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _days_between(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _require_not_before(day: str, floor: str, field: str, floor_name: str) -> None:
    if day < floor:
        raise ValidationError(
            f"{field} {day} is before {floor_name} {floor}", code="date_order"
        )


def regulatory_required(kind: str, severity: str) -> bool:
    """Whether this incident must be reported to the regulator."""
    if kind in ("animal-escape", "chemical-spill"):
        return True
    if kind in ("staff-injury", "visitor-injury") and severity in (
        "high",
        "critical",
    ):
        return True
    return kind == "animal-injury" and severity == "critical"


# -- incidents ----------------------------------------------------------


def _enrich_incident(row: Row, *, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    row["estimated_cost"] = format_money(int(row["estimated_cost_cents"]))
    row["regulatory_required"] = bool(row["regulatory_required"])
    contain_by = _add_days(
        str(row["occurred_on"]), CONTAINMENT_TARGET_DAYS[str(row["severity"])]
    )
    resolve_by = _add_days(
        str(row["occurred_on"]), RESOLUTION_TARGET_DAYS[str(row["severity"])]
    )
    row["contain_by"] = contain_by
    row["resolve_by"] = resolve_by
    row["containment_overdue"] = row["status"] == "reported" and day > contain_by
    row["resolution_overdue"] = (
        row["status"] not in ("resolved", "closed") and day > resolve_by
    )
    row["days_open"] = _days_between(
        str(row["occurred_on"]), str(row["closed_on"] or day)
    )
    if row["contained_on"]:
        row["days_to_contain"] = _days_between(
            str(row["occurred_on"]), str(row["contained_on"])
        )
    if row["resolved_on"]:
        row["days_to_resolve"] = _days_between(
            str(row["occurred_on"]), str(row["resolved_on"])
        )
    return row


def _incident_row(store: Store, incident_id: int) -> Row:
    row = store.one("SELECT * FROM incidents WHERE id = ?", (incident_id,))
    if row is None:
        raise NotFoundError(
            f"incident {incident_id} does not exist", code="incident_not_found"
        )
    return _enrich_incident(row)


def get_incident(store: Store, incident_id: int) -> Row:
    incident_id = validate_int(incident_id, "incident id", minimum=1)
    row = _incident_row(store, incident_id)
    row["events"] = store.all(
        "SELECT * FROM incident_events WHERE incident_id = ? ORDER BY id",
        (incident_id,),
    )
    row["actions"] = list_actions(store, incident_id=incident_id)
    return row


def report_incident(
    store: Store,
    actor: str,
    *,
    kind: str,
    severity: str,
    title: str,
    description: str = "",
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    specimen_code: str | None = None,
    equipment_code: str | None = None,
    occurred_on: str | None = None,
    occurred_time: str = "",
    animals_affected: int = 0,
    people_affected: int = 0,
    estimated_cost: str | int | None = None,
    regulatory: bool = False,
    follow_up_due_on: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, INCIDENT_KINDS, "kind")
    severity = validate_choice(severity, SEVERITIES, "severity")
    title = validate_text(title, "title", max_len=200)
    description = optional_text(description, "description", max_len=2000)
    occurred = _date_or_today(occurred_on, "occurred_on")
    if occurred > today_iso():
        raise ValidationError(
            f"occurred_on {occurred} is in the future", code="date_in_future"
        )
    if occurred_time:
        parse_time_minutes(occurred_time, "occurred_time")
        occurred_time = occurred_time.strip()
    animals_affected = validate_int(animals_affected, "animals_affected", minimum=0)
    people_affected = validate_int(people_affected, "people_affected", minimum=0)
    if kind in ("staff-injury", "visitor-injury") and people_affected == 0:
        raise ValidationError(
            f"a {kind} incident must record how many people were affected",
            code="people_affected_required",
        )
    if kind == "animal-escape" and animals_affected == 0:
        raise ValidationError(
            "an animal-escape incident must record how many animals escaped",
            code="animals_affected_required",
        )
    cost_cents = 0
    if estimated_cost is not None:
        cost_cents = (
            parse_money_cents(estimated_cost, "estimated_cost")
            if isinstance(estimated_cost, str)
            else estimated_cost
        )
        if cost_cents < 0:
            raise ValidationError(
                "estimated_cost must not be negative", code="invalid_money"
            )
    follow_up = (
        parse_date(follow_up_due_on, "follow_up_due_on") if follow_up_due_on else None
    )
    if follow_up:
        _require_not_before(follow_up, occurred, "follow_up_due_on", "occurred_on")
    notes = optional_text(notes, "notes")
    required = regulatory or regulatory_required(kind, severity)
    with store.mutate(actor) as conn:
        exhibit = (
            exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
        )
        tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
        if tank is not None and exhibit is not None:
            if tank["exhibit_code"] != exhibit["code"]:
                raise ConflictError(
                    f"tank {tank['code']} is in exhibit "
                    f"{tank['exhibit_code']}, not {exhibit['code']}",
                    code="exhibit_mismatch",
                )
        specimen = (
            specimens_mod.get_specimen(store, specimen_code) if specimen_code else None
        )
        equipment = (
            equipment_mod.get_equipment(store, equipment_code)
            if equipment_code
            else None
        )
        if equipment is not None and tank is not None:
            if equipment["tank_code"] not in (None, tank["code"]):
                raise ConflictError(
                    f"equipment {equipment['code']} serves tank "
                    f"{equipment['tank_code']}, not {tank['code']}",
                    code="equipment_mismatch",
                )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO incidents (code, kind, severity, status, title,"
            " description, exhibit_code, tank_code, specimen_code,"
            " equipment_code, reported_by, occurred_on, occurred_time,"
            " animals_affected, people_affected, estimated_cost_cents,"
            " regulatory_required, follow_up_due_on, notes, created_at,"
            " updated_at) VALUES ('PENDING', ?, ?, 'reported', ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                kind,
                severity,
                title,
                description,
                exhibit["code"]
                if exhibit
                else (tank["exhibit_code"] if tank else None),
                tank["code"] if tank else None,
                specimen["code"] if specimen else None,
                equipment["code"] if equipment else None,
                actor,
                occurred,
                occurred_time,
                animals_affected,
                people_affected,
                cost_cents,
                1 if required else 0,
                follow_up,
                notes,
                stamp,
                stamp,
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        code = f"INC-{incident_id:04d}"
        conn.execute("UPDATE incidents SET code = ? WHERE id = ?", (code, incident_id))
        _incident_event(conn, incident_id, "", "reported", actor, title, occurred)
        store.audit(
            conn,
            actor,
            "report",
            "incident",
            code,
            f"{severity} {kind}: {title}"
            + (" (regulatory report required)" if required else ""),
        )
    return _incident_row(store, incident_id)


def _incident_event(
    conn: sqlite3.Connection,
    incident_id: int,
    from_status: str,
    to_status: str,
    actor: str,
    note: str,
    on_date: str,
) -> None:
    conn.execute(
        "INSERT INTO incident_events (incident_id, from_status, to_status,"
        " actor, note, on_date, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (incident_id, from_status, to_status, actor, note, on_date, now_iso()),
    )


def _transition_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    allowed: tuple[str, ...],
    target: str,
    on: str | None,
    note: str = "",
    extra: dict[str, object] | None = None,
    check: object = None,
) -> Row:
    day = _date_or_today(on, "on")
    note = optional_text(note, "note", max_len=1000)
    with store.mutate(actor) as conn:
        row = _incident_row(store, incident_id)
        if row["status"] not in allowed:
            raise ConflictError(
                f"incident {row['code']} is {row['status']}; it cannot "
                f"become {target} (allowed from {', '.join(allowed)})",
                code="invalid_transition",
            )
        _require_not_before(day, str(row["occurred_on"]), "date", "occurred_on")
        if callable(check):
            check(conn, row, day)
        assignments = ["status = ?", "updated_at = ?"]
        params: list[object] = [target, now_iso()]
        for column, value in (extra or {}).items():
            assignments.append(f"{column} = ?")
            params.append(value)
        params.append(incident_id)
        conn.execute(
            f"UPDATE incidents SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
            tuple(params),
        )
        _incident_event(conn, incident_id, str(row["status"]), target, actor, note, day)
        store.audit(
            conn,
            actor,
            target,
            "incident",
            str(row["code"]),
            f"{row['status']} -> {target}" + (f": {note}" if note else ""),
        )
    return _incident_row(store, incident_id)


def contain_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    containment: str,
    on: str | None = None,
) -> Row:
    containment = validate_text(containment, "containment", max_len=1000)
    return _transition_incident(
        store,
        actor,
        incident_id,
        allowed=("reported",),
        target="contained",
        on=on,
        note=containment,
        extra={
            "containment": containment,
            "contained_on": _date_or_today(on, "on"),
        },
    )


def investigate_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    note: str = "",
    on: str | None = None,
) -> Row:
    return _transition_incident(
        store,
        actor,
        incident_id,
        allowed=("contained", "reported"),
        target="investigating",
        on=on,
        note=note,
    )


def resolve_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    root_cause: str,
    resolution: str,
    on: str | None = None,
    estimated_cost: str | int | None = None,
) -> Row:
    root_cause = validate_text(root_cause, "root_cause", max_len=1000)
    resolution = validate_text(resolution, "resolution", max_len=1000)
    extra: dict[str, object] = {
        "root_cause": root_cause,
        "resolution": resolution,
        "resolved_on": _date_or_today(on, "on"),
    }
    if estimated_cost is not None:
        cents = (
            parse_money_cents(estimated_cost, "estimated_cost")
            if isinstance(estimated_cost, str)
            else estimated_cost
        )
        if cents < 0:
            raise ValidationError(
                "estimated_cost must not be negative", code="invalid_money"
            )
        extra["estimated_cost_cents"] = cents

    def check(conn: sqlite3.Connection, row: Row, day: str) -> None:
        if row["contained_on"] is None and row["severity"] in ("high", "critical"):
            raise ConflictError(
                f"{row['severity']} incident {row['code']} must be "
                "contained before it can be resolved",
                code="not_contained",
            )

    return _transition_incident(
        store,
        actor,
        incident_id,
        allowed=("contained", "investigating"),
        target="resolved",
        on=on,
        note=resolution,
        extra=extra,
        check=check,
    )


def record_regulatory_report(
    store: Store, actor: str, incident_id: int, *, on: str | None = None
) -> Row:
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = _incident_row(store, incident_id)
        if row["status"] == "closed":
            raise ConflictError(
                f"incident {row['code']} is closed", code="invalid_transition"
            )
        if row["regulatory_reported_on"]:
            raise ConflictError(
                f"incident {row['code']} was already reported to the "
                f"regulator on {row['regulatory_reported_on']}",
                code="already_reported",
            )
        _require_not_before(day, str(row["occurred_on"]), "date", "occurred_on")
        conn.execute(
            "UPDATE incidents SET regulatory_required = 1,"
            " regulatory_reported_on = ?, updated_at = ? WHERE id = ?",
            (day, now_iso(), incident_id),
        )
        store.audit(conn, actor, "regulatory-report", "incident", str(row["code"]), day)
    return _incident_row(store, incident_id)


def close_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    note: str = "",
    on: str | None = None,
) -> Row:
    def check(conn: sqlite3.Connection, row: Row, day: str) -> None:
        open_actions = int(
            store.scalar(
                "SELECT COUNT(*) FROM incident_actions WHERE incident_id = ?"
                " AND status IN ('open', 'in-progress')",
                (incident_id,),
            )
            or 0
        )
        if open_actions:
            raise ConflictError(
                f"incident {row['code']} still has {open_actions} open "
                "corrective action(s); finish or cancel them first",
                code="open_actions",
            )
        if row["regulatory_required"] and not row["regulatory_reported_on"]:
            raise ConflictError(
                f"incident {row['code']} needs a regulatory report before "
                "it can close",
                code="regulatory_report_missing",
            )
        if not row["root_cause"]:
            raise ConflictError(
                f"incident {row['code']} has no root cause recorded",
                code="root_cause_missing",
            )

    return _transition_incident(
        store,
        actor,
        incident_id,
        allowed=("resolved",),
        target="closed",
        on=on,
        note=note,
        extra={"closed_on": _date_or_today(on, "on")},
        check=check,
    )


def list_incidents(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    severity: str | None = None,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    open_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, INCIDENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, INCIDENT_KINDS, "kind"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, SEVERITIES, "severity"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if open_only:
        clauses.append("status != 'closed'")
    sql = "SELECT * FROM incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY occurred_on DESC, id DESC"
    return [_enrich_incident(r, as_of=as_of) for r in store.all(sql, tuple(params))]


# -- corrective actions -------------------------------------------------


def add_action(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    title: str,
    due_on: str,
    owner_keeper_code: str | None = None,
    owner_name: str = "",
) -> Row:
    title = validate_text(title, "title", max_len=300)
    due = parse_date(due_on, "due_on")
    owner_name = optional_text(owner_name, "owner_name", max_len=120)
    if not owner_keeper_code and not owner_name:
        raise ValidationError(
            "a corrective action needs an owner (keeper or name)",
            code="owner_required",
        )
    with store.mutate(actor) as conn:
        incident = _incident_row(store, incident_id)
        if incident["status"] == "closed":
            raise ConflictError(
                f"incident {incident['code']} is closed; actions cannot " "be added",
                code="incident_closed",
            )
        _require_not_before(due, str(incident["occurred_on"]), "due_on", "occurred_on")
        owner = None
        if owner_keeper_code:
            owner = keepers_mod.get_keeper(store, owner_keeper_code)
            if owner["status"] == "inactive":
                raise ConflictError(
                    f"keeper {owner['code']} is inactive and cannot own "
                    "a corrective action",
                    code="keeper_inactive",
                )
            owner_name = owner_name or str(owner["name"])
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO incident_actions (incident_id, title,"
            " owner_keeper_code, owner_name, due_on, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                incident_id,
                title,
                owner["code"] if owner else None,
                owner_name,
                due,
                stamp,
                stamp,
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "action-add",
            "incident",
            str(incident["code"]),
            f"action {action_id}: {title} due {due}",
        )
    return _action_row(store, action_id)


def _action_row(store: Store, action_id: int, *, as_of: str | None = None) -> Row:
    row = store.one(
        "SELECT a.*, i.code AS incident_code, i.severity AS incident_severity"
        " FROM incident_actions a JOIN incidents i ON i.id = a.incident_id"
        " WHERE a.id = ?",
        (action_id,),
    )
    if row is None:
        raise NotFoundError(
            f"incident action {action_id} does not exist", code="action_not_found"
        )
    return _enrich_action(row, as_of=as_of)


def _enrich_action(row: Row, *, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    row["overdue"] = row["status"] in ("open", "in-progress") and day > row["due_on"]
    row["days_overdue"] = (
        _days_between(str(row["due_on"]), day) if row["overdue"] else 0
    )
    return row


def list_actions(
    store: Store,
    *,
    incident_id: int | None = None,
    status: str | None = None,
    owner_keeper_code: str | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if incident_id is not None:
        clauses.append("a.incident_id = ?")
        params.append(validate_int(incident_id, "incident id", minimum=1))
    if status is not None:
        clauses.append("a.status = ?")
        params.append(validate_choice(status, ACTION_STATUSES, "status"))
    if owner_keeper_code is not None:
        clauses.append("a.owner_keeper_code = ?")
        params.append(validate_code(owner_keeper_code, "keeper code"))
    if overdue_as_of is not None:
        clauses.append("a.status IN ('open', 'in-progress') AND a.due_on < ?")
        params.append(parse_date(overdue_as_of, "overdue_as_of"))
    sql = (
        "SELECT a.*, i.code AS incident_code, i.severity AS incident_severity"
        " FROM incident_actions a JOIN incidents i ON i.id = a.incident_id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY a.due_on, a.id"
    return [
        _enrich_action(r, as_of=overdue_as_of) for r in store.all(sql, tuple(params))
    ]


def set_action_status(
    store: Store,
    actor: str,
    action_id: int,
    status: str,
    *,
    note: str = "",
    on: str | None = None,
) -> Row:
    status = validate_choice(status, ACTION_STATUSES, "status")
    note = optional_text(note, "note", max_len=500)
    day = _date_or_today(on, "on")
    if status in ("done", "cancelled") and not note:
        raise ValidationError(
            f"marking an action {status} needs a note", code="note_required"
        )
    with store.mutate(actor) as conn:
        action = _action_row(store, action_id)
        if action["status"] in ("done", "cancelled"):
            raise ConflictError(
                f"action {action_id} is already {action['status']}",
                code="invalid_transition",
            )
        if action["status"] == status:
            raise ConflictError(
                f"action {action_id} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE incident_actions SET status = ?, completed_on = ?,"
            " completed_by = ?, completion_note = ?, updated_at = ?"
            " WHERE id = ?",
            (
                status,
                day if status in ("done", "cancelled") else None,
                actor if status in ("done", "cancelled") else "",
                note,
                now_iso(),
                action_id,
            ),
        )
        store.audit(
            conn,
            actor,
            f"action-{status}",
            "incident",
            str(action["incident_code"]),
            f"action {action_id} {action['status']} -> {status}",
        )
    return _action_row(store, action_id)


def overdue_safety(store: Store, *, as_of: str | None = None) -> Row:
    """Everything safety-wise that is past its target date."""
    day = _date_or_today(as_of, "as_of")
    incidents = list_incidents(store, open_only=True, as_of=day)
    containment = [i for i in incidents if i["containment_overdue"]]
    resolution = [i for i in incidents if i["resolution_overdue"]]
    actions = list_actions(store, overdue_as_of=day)
    follow_ups = [
        i
        for i in incidents
        if i["follow_up_due_on"] and str(i["follow_up_due_on"]) < day
    ]
    regulatory = [
        i
        for i in incidents
        if i["regulatory_required"] and not i["regulatory_reported_on"]
    ]
    return {
        "as_of": day,
        "containment_overdue": containment,
        "resolution_overdue": resolution,
        "actions_overdue": actions,
        "follow_ups_overdue": follow_ups,
        "regulatory_reports_outstanding": regulatory,
        "total_overdue": len(containment) + len(actions) + len(follow_ups),
    }


# -- drills -------------------------------------------------------------


def schedule_drill(
    store: Store,
    actor: str,
    *,
    kind: str,
    scheduled_on: str,
    exhibit_code: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, DRILL_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = (
            exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
        )
        clash = store.one(
            "SELECT id FROM safety_drills WHERE kind = ? AND status ="
            " 'scheduled' AND scheduled_on = ? AND exhibit_code IS ?",
            (kind, scheduled, exhibit["code"] if exhibit else None),
        )
        if clash:
            raise ConflictError(
                f"a {kind} drill is already scheduled on {scheduled} " "for that scope",
                code="drill_clash",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO safety_drills (kind, exhibit_code, scheduled_on,"
            " status, notes, created_at, updated_at) VALUES (?, ?, ?,"
            " 'scheduled', ?, ?, ?)",
            (
                kind,
                exhibit["code"] if exhibit else None,
                scheduled,
                notes,
                stamp,
                stamp,
            ),
        )
        drill_id = int(cursor.lastrowid or 0)
        store.audit(
            conn, actor, "schedule", "drill", str(drill_id), f"{kind} on {scheduled}"
        )
    return get_drill(store, drill_id)


def get_drill(store: Store, drill_id: int) -> Row:
    drill_id = validate_int(drill_id, "drill id", minimum=1)
    row = store.one("SELECT * FROM safety_drills WHERE id = ?", (drill_id,))
    if row is None:
        raise NotFoundError(f"drill {drill_id} does not exist", code="drill_not_found")
    row["cadence_days"] = DRILL_CADENCE_DAYS[str(row["kind"])]
    return row


def complete_drill(
    store: Store,
    actor: str,
    drill_id: int,
    *,
    result: str,
    participants: int = 0,
    duration_minutes: int | None = None,
    findings: str = "",
    on: str | None = None,
) -> Row:
    result = validate_choice(result, DRILL_RESULTS, "result")
    participants = validate_int(participants, "participants", minimum=0)
    if duration_minutes is not None:
        duration_minutes = validate_int(
            duration_minutes, "duration_minutes", minimum=1, maximum=24 * 60
        )
    findings = optional_text(findings, "findings", max_len=2000)
    if result in ("fail", "conditional") and not findings:
        raise ValidationError(
            f"a {result} drill must record its findings", code="findings_required"
        )
    completed = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        drill = get_drill(store, drill_id)
        if drill["status"] != "scheduled":
            raise ConflictError(
                f"drill {drill_id} is {drill['status']}; only a scheduled "
                "drill can be completed",
                code="invalid_transition",
            )
        if result == "fail":
            retry = FAILED_DRILL_RETRY_DAYS
        elif result == "conditional":
            retry = CONDITIONAL_DRILL_RETRY_DAYS
        else:
            retry = DRILL_CADENCE_DAYS[str(drill["kind"])]
        next_due = _add_days(completed, retry)
        conn.execute(
            "UPDATE safety_drills SET status = 'completed', completed_on = ?,"
            " participants = ?, duration_minutes = ?, result = ?,"
            " findings = ?, conducted_by = ?, next_due_on = ?,"
            " updated_at = ? WHERE id = ?",
            (
                completed,
                participants,
                duration_minutes,
                result,
                findings,
                actor,
                next_due,
                now_iso(),
                drill_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "complete",
            "drill",
            str(drill_id),
            f"{drill['kind']} drill {result}; next due {next_due}",
        )
    return get_drill(store, drill_id)


def cancel_drill(store: Store, actor: str, drill_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        drill = get_drill(store, drill_id)
        if drill["status"] != "scheduled":
            raise ConflictError(
                f"drill {drill_id} is {drill['status']} and cannot be " "cancelled",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE safety_drills SET status = 'cancelled', notes = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), drill_id),
        )
        store.audit(conn, actor, "cancel", "drill", str(drill_id), reason)
    return get_drill(store, drill_id)


def list_drills(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, DRILL_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(
            validate_choice(status, ("scheduled", "completed", "cancelled"), "status")
        )
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    sql = "SELECT * FROM safety_drills"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY scheduled_on, id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["cadence_days"] = DRILL_CADENCE_DAYS[str(row["kind"])]
    return rows


def drill_compliance(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Per-kind drill currency: last run, next due, overdue flag."""
    day = _date_or_today(as_of, "as_of")
    report: list[Row] = []
    for kind in DRILL_KINDS:
        last = store.one(
            "SELECT * FROM safety_drills WHERE kind = ? AND status ="
            " 'completed' ORDER BY completed_on DESC, id DESC LIMIT 1",
            (kind,),
        )
        scheduled = store.one(
            "SELECT * FROM safety_drills WHERE kind = ? AND status ="
            " 'scheduled' ORDER BY scheduled_on LIMIT 1",
            (kind,),
        )
        next_due = str(last["next_due_on"]) if last and last["next_due_on"] else None
        report.append(
            {
                "kind": kind,
                "cadence_days": DRILL_CADENCE_DAYS[kind],
                "last_completed_on": last["completed_on"] if last else None,
                "last_result": last["result"] if last else None,
                "next_due_on": next_due,
                "next_scheduled_on": scheduled["scheduled_on"] if scheduled else None,
                "overdue": bool(next_due and day > next_due) or last is None,
                "days_overdue": (
                    _days_between(next_due, day) if next_due and day > next_due else 0
                ),
            }
        )
    return report


# -- hazards ------------------------------------------------------------


def risk_band(score: int) -> str:
    if score >= 15:
        return "extreme"
    if score >= 10:
        return "high"
    if score >= 5:
        return "moderate"
    return "low"


def _enrich_hazard(row: Row, *, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    score = int(row["likelihood"]) * int(row["severity"])
    row["risk_score"] = score
    row["risk_band"] = risk_band(score)
    if row["residual_likelihood"] and row["residual_severity"]:
        residual = int(row["residual_likelihood"]) * int(row["residual_severity"])
        row["residual_score"] = residual
        row["residual_band"] = risk_band(residual)
    else:
        row["residual_score"] = None
        row["residual_band"] = None
    row["review_overdue"] = row["status"] != "closed" and day > str(
        row["review_due_on"]
    )
    return row


def get_hazard(store: Store, code: str) -> Row:
    code = validate_code(code, "hazard code")
    row = store.one("SELECT * FROM hazards WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"hazard {code} does not exist", code="hazard_not_found")
    return _enrich_hazard(row)


def create_hazard(
    store: Store,
    actor: str,
    *,
    code: str,
    category: str,
    description: str,
    likelihood: int,
    severity: int,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    controls: str = "",
    owner_keeper_code: str | None = None,
    identified_on: str | None = None,
    review_due_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "hazard code")
    category = validate_choice(category, HAZARD_CATEGORIES, "category")
    description = validate_text(description, "description", max_len=1000)
    likelihood = validate_int(likelihood, "likelihood", minimum=1, maximum=5)
    severity = validate_int(severity, "severity", minimum=1, maximum=5)
    controls = optional_text(controls, "controls", max_len=1000)
    identified = _date_or_today(identified_on, "identified_on")
    score = likelihood * severity
    band = risk_band(score)
    if band == "extreme" and not controls:
        raise ValidationError(
            f"an extreme hazard (score {score}) needs documented controls "
            "before it can be registered",
            code="controls_required",
        )
    default_review_days = {"extreme": 30, "high": 90, "moderate": 180, "low": 365}[band]
    review_due = (
        parse_date(review_due_on, "review_due_on")
        if review_due_on
        else _add_days(identified, default_review_days)
    )
    _require_not_before(review_due, identified, "review_due_on", "identified_on")
    if band == "extreme" and _days_between(identified, review_due) > 30:
        raise ValidationError(
            "an extreme hazard must be reviewed within 30 days",
            code="review_too_far",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM hazards WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"hazard {code} already exists", code="duplicate")
        exhibit = (
            exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
        )
        tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
        owner = (
            keepers_mod.get_keeper(store, owner_keeper_code)
            if owner_keeper_code
            else None
        )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO hazards (code, exhibit_code, tank_code, category,"
            " description, likelihood, severity, controls,"
            " owner_keeper_code, status, identified_on, review_due_on,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, 'open', ?, ?, ?, ?, ?)",
            (
                code,
                exhibit["code"]
                if exhibit
                else (tank["exhibit_code"] if tank else None),
                tank["code"] if tank else None,
                category,
                description,
                likelihood,
                severity,
                controls,
                owner["code"] if owner else None,
                identified,
                review_due,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "hazard",
            code,
            f"{category} {band} risk {score}: {description}",
        )
    return get_hazard(store, code)


def review_hazard(
    store: Store,
    actor: str,
    code: str,
    *,
    residual_likelihood: int,
    residual_severity: int,
    controls: str = "",
    on: str | None = None,
    review_due_on: str | None = None,
) -> Row:
    residual_likelihood = validate_int(
        residual_likelihood, "residual_likelihood", minimum=1, maximum=5
    )
    residual_severity = validate_int(
        residual_severity, "residual_severity", minimum=1, maximum=5
    )
    controls = optional_text(controls, "controls", max_len=1000)
    reviewed = _date_or_today(on, "on")
    residual = residual_likelihood * residual_severity
    band = risk_band(residual)
    default_days = {"extreme": 30, "high": 90, "moderate": 180, "low": 365}[band]
    next_review = (
        parse_date(review_due_on, "review_due_on")
        if review_due_on
        else _add_days(reviewed, default_days)
    )
    _require_not_before(next_review, reviewed, "review_due_on", "review date")
    with store.mutate(actor) as conn:
        hazard = get_hazard(store, code)
        if hazard["status"] == "closed":
            raise ConflictError(
                f"hazard {code} is closed and cannot be reviewed",
                code="hazard_closed",
            )
        _require_not_before(
            reviewed, str(hazard["identified_on"]), "review date", "identified_on"
        )
        status = "mitigated" if residual < int(hazard["risk_score"]) else "open"
        conn.execute(
            "UPDATE hazards SET residual_likelihood = ?,"
            " residual_severity = ?, controls = CASE WHEN ? != '' THEN ?"
            " ELSE controls END, status = ?, last_reviewed_on = ?,"
            " review_due_on = ?, updated_at = ? WHERE code = ?",
            (
                residual_likelihood,
                residual_severity,
                controls,
                controls,
                status,
                reviewed,
                next_review,
                now_iso(),
                hazard["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "review",
            "hazard",
            str(hazard["code"]),
            f"residual risk {residual} ({band}); next review {next_review}",
        )
    return get_hazard(store, code)


def close_hazard(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=500)
    closed = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        hazard = get_hazard(store, code)
        if hazard["status"] == "closed":
            raise ConflictError(f"hazard {code} is already closed", code="no_change")
        effective = hazard["residual_score"] or hazard["risk_score"]
        if effective >= 15:
            raise ConflictError(
                f"hazard {code} still carries extreme residual risk "
                f"({effective}); mitigate it before closing",
                code="risk_too_high",
            )
        conn.execute(
            "UPDATE hazards SET status = 'closed', closed_on = ?,"
            " close_reason = ?, updated_at = ? WHERE code = ?",
            (closed, reason, now_iso(), hazard["code"]),
        )
        store.audit(conn, actor, "close", "hazard", str(hazard["code"]), reason)
    return get_hazard(store, code)


def list_hazards(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    exhibit_code: str | None = None,
    band: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, HAZARD_STATUSES, "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, HAZARD_CATEGORIES, "category"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    sql = "SELECT * FROM hazards"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY likelihood * severity DESC, code"
    rows = [_enrich_hazard(r, as_of=as_of) for r in store.all(sql, tuple(params))]
    if band is not None:
        wanted = validate_choice(band, ("low", "moderate", "high", "extreme"), "band")
        rows = [r for r in rows if r["risk_band"] == wanted]
    return rows


# -- report -------------------------------------------------------------


def safety_report(
    store: Store,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    as_of: str | None = None,
) -> Row:
    day = _date_or_today(as_of, "as_of")
    start = parse_date(date_from, "from") if date_from else "0001-01-01"
    end = parse_date(date_to, "to") if date_to else "9999-12-31"
    if start > end:
        raise ValidationError("from is after to", code="date_order")

    def count(sql: str, params: tuple[object, ...] = ()) -> int:
        return int(store.scalar(sql, params) or 0)

    window = (start, end)
    by_kind = {
        kind: count(
            "SELECT COUNT(*) FROM incidents WHERE kind = ?"
            " AND occurred_on BETWEEN ? AND ?",
            (kind, *window),
        )
        for kind in INCIDENT_KINDS
    }
    by_severity = {
        severity: count(
            "SELECT COUNT(*) FROM incidents WHERE severity = ?"
            " AND occurred_on BETWEEN ? AND ?",
            (severity, *window),
        )
        for severity in SEVERITIES
    }
    contained = store.all(
        "SELECT occurred_on, contained_on FROM incidents"
        " WHERE contained_on IS NOT NULL AND occurred_on BETWEEN ? AND ?",
        window,
    )
    resolved = store.all(
        "SELECT occurred_on, resolved_on FROM incidents"
        " WHERE resolved_on IS NOT NULL AND occurred_on BETWEEN ? AND ?",
        window,
    )

    def mean_days(rows: list[Row], column: str) -> float | None:
        if not rows:
            return None
        total = sum(_days_between(str(r["occurred_on"]), str(r[column])) for r in rows)
        return round(total / len(rows), 1)

    overdue = overdue_safety(store, as_of=day)
    drills = drill_compliance(store, as_of=day)
    hazards = list_hazards(store, as_of=day)
    open_hazards = [h for h in hazards if h["status"] != "closed"]
    total_incidents = sum(by_kind.values())
    near_misses = by_kind["near-miss"]
    return {
        "as_of": day,
        "from": None if date_from is None else start,
        "to": None if date_to is None else end,
        "incidents_in_window": total_incidents,
        "incidents_by_kind": by_kind,
        "incidents_by_severity": by_severity,
        "near_miss_share_percent": percent(near_misses, total_incidents),
        "open_incidents": count(
            "SELECT COUNT(*) FROM incidents WHERE status != 'closed'"
        ),
        "open_critical_incidents": count(
            "SELECT COUNT(*) FROM incidents WHERE status != 'closed'"
            " AND severity = 'critical'"
        ),
        "mean_days_to_contain": mean_days(contained, "contained_on"),
        "mean_days_to_resolve": mean_days(resolved, "resolved_on"),
        "estimated_cost_cents": count(
            "SELECT COALESCE(SUM(estimated_cost_cents), 0) FROM incidents"
            " WHERE occurred_on BETWEEN ? AND ?",
            window,
        ),
        "animals_affected": count(
            "SELECT COALESCE(SUM(animals_affected), 0) FROM incidents"
            " WHERE occurred_on BETWEEN ? AND ?",
            window,
        ),
        "people_affected": count(
            "SELECT COALESCE(SUM(people_affected), 0) FROM incidents"
            " WHERE occurred_on BETWEEN ? AND ?",
            window,
        ),
        "containment_overdue": len(overdue["containment_overdue"]),
        "actions_overdue": len(overdue["actions_overdue"]),
        "regulatory_reports_outstanding": len(
            overdue["regulatory_reports_outstanding"]
        ),
        "drills_overdue": sum(1 for d in drills if d["overdue"]),
        "drill_compliance": drills,
        "open_hazards": len(open_hazards),
        "extreme_hazards": sum(1 for h in open_hazards if h["risk_band"] == "extreme"),
        "hazard_reviews_overdue": sum(1 for h in hazards if h["review_overdue"]),
        "actions_open": count(
            "SELECT COUNT(*) FROM incident_actions"
            " WHERE status IN ('open', 'in-progress')"
        ),
        "actions_done": count(
            "SELECT COUNT(*) FROM incident_actions WHERE status = 'done'"
        ),
    }
