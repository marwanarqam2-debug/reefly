"""Life-support emergencies: playbooks, response and impact.

``safety.py`` tracks incidents after the fact; this module is for the
first hour, when a pump stops or a chiller fails and animals are on
the clock:

* A playbook is the rehearsed response to one trigger (power loss,
  pump/filter/chiller/heater failure, leak, oxygen drop, temperature
  excursion, chemical spill), scoped site-wide, to an exhibit or to a
  tank, with a response target and a review cadence. Its steps are
  ordered, owned by a role, due a number of minutes after declaration,
  and marked critical when skipping them endangers animals.
* Declaring an emergency snapshots how many animals are at risk in
  the tank, marks the failed equipment down in the same transaction,
  and can link the safety incident that will carry the paperwork.
  One live emergency per tank and trigger: a second declaration is
  the same emergency, escalate it instead.
* Response is earned: critical steps complete in order and cannot be
  skipped, stabilising requires every critical step done and is
  timed against the playbook target, and recovery is refused while
  critical water alerts are still open on the tank unless a named
  override says why. Escalation raises the level and severity with a
  reason, never silently.
* Closure needs a specimen-by-specimen impact assessment for the
  tank's residents -- unaffected, stressed, injured, moved (a real
  transfer with placement checks) or deceased (a mortality record) --
  plus a post-incident review summary. Review actions carry owners
  and due dates and surface overdue until done.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.specimens import check_placement, get_specimen
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

TRIGGER_KINDS = (
    "power-loss",
    "pump-failure",
    "filter-failure",
    "chiller-failure",
    "heater-failure",
    "leak",
    "oxygen-drop",
    "temperature-excursion",
    "chemical-spill",
    "other",
)
SEVERITIES = ("low", "medium", "high", "critical")
PLAYBOOK_STATUSES = ("active", "retired")
STEP_ROLES = (
    "keeper",
    "life-support",
    "vet",
    "duty-manager",
    "electrician",
    "plumber",
    "security",
)
EVENT_STATUSES = ("declared", "responding", "stabilised", "recovered", "closed")
LIVE_EVENT_STATUSES = ("declared", "responding", "stabilised", "recovered")
IMPACT_OUTCOMES = ("unaffected", "stressed", "injured", "moved", "deceased")
ACTION_STATUSES = ("open", "done", "cancelled")

_SEVERITY_RANK = {name: index for index, name in enumerate(SEVERITIES)}


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _time_or_blank(value: str | None, field: str) -> str:
    if not value:
        return ""
    minutes = parse_time_minutes(value, field)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _moment(day: str, time_text: str) -> int:
    """Absolute minutes for a date plus optional HH:MM (midnight default)."""
    base = date.fromisoformat(day).toordinal() * 1440
    return base + (parse_time_minutes(time_text) if time_text else 0)


# -- playbooks -------------------------------------------------------------------------


def create_playbook(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    trigger_kind: str,
    severity: str = "high",
    response_target_minutes: int = 60,
    review_interval_days: int = 180,
    tank_code: str | None = None,
    exhibit_code: str | None = None,
    last_reviewed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "playbook code")
    trigger_kind = validate_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    severity = validate_choice(severity, SEVERITIES, "severity")
    target = validate_int(
        response_target_minutes, "response_target_minutes", minimum=1, maximum=10080
    )
    interval = validate_int(
        review_interval_days, "review_interval_days", minimum=1, maximum=3650
    )
    if tank_code and exhibit_code:
        raise ValidationError(
            "a playbook is scoped to a tank, an exhibit, or the whole"
            " site -- not both",
            code="invalid_scope",
        )
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
    reviewed = _date_or_today(last_reviewed_on, "last_reviewed_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM emergency_playbooks WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"playbook {code} already exists", code="playbook_exists"
            )
        conn.execute(
            "INSERT INTO emergency_playbooks (code, name, trigger_kind,"
            " severity, response_target_minutes, review_interval_days,"
            " tank_code, exhibit_code, status, last_reviewed_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?,"
            " 'active', ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                trigger_kind,
                severity,
                target,
                interval,
                tank["code"] if tank else None,
                exhibit["code"] if exhibit else None,
                reviewed,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "emergency_playbook", code, trigger_kind)
    return get_playbook(store, code)


def _playbook_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    next_review = date.fromisoformat(str(row["last_reviewed_on"])) + timedelta(
        days=int(row["review_interval_days"])
    )
    row["next_review_on"] = next_review.isoformat()
    reference = as_of or today_iso()
    row["review_due"] = bool(
        row["status"] == "active" and reference >= row["next_review_on"]
    )
    steps = store.all(
        "SELECT * FROM playbook_steps WHERE playbook_code = ? ORDER BY seq",
        (row["code"],),
    )
    row["steps"] = steps
    row["step_count"] = len(steps)
    row["critical_step_count"] = sum(1 for s in steps if s["critical"])
    row["live_events"] = store.scalar(
        "SELECT COUNT(*) FROM emergency_events WHERE playbook_code = ?"
        " AND status IN ('declared', 'responding', 'stabilised',"
        " 'recovered')",
        (row["code"],),
    )
    return row


def get_playbook(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "playbook code")
    row = store.one("SELECT * FROM emergency_playbooks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"playbook {code} does not exist", code="playbook_not_found"
        )
    return _playbook_extras(store, row, as_of=as_of)


def list_playbooks(
    store: Store,
    *,
    trigger_kind: str | None = None,
    status: str | None = None,
    review_due: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM emergency_playbooks WHERE 1 = 1"
    params: list[object] = []
    if trigger_kind:
        sql += " AND trigger_kind = ?"
        params.append(validate_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind"))
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, PLAYBOOK_STATUSES, "status"))
    sql += " ORDER BY trigger_kind, code"
    playbooks = [
        _playbook_extras(store, row, as_of=as_of)
        for row in store.all(sql, tuple(params))
    ]
    if review_due:
        playbooks = [p for p in playbooks if p["review_due"]]
    return playbooks


def add_step(
    store: Store,
    actor: str,
    playbook_code: str,
    *,
    seq: int,
    title: str,
    role: str = "keeper",
    due_minutes: int = 30,
    critical: bool = False,
    notes: str = "",
) -> Row:
    playbook = get_playbook(store, playbook_code)
    if playbook["status"] != "active":
        raise ConflictError(
            f"playbook {playbook['code']} is {playbook['status']}",
            code="playbook_retired",
        )
    seq = validate_int(seq, "seq", minimum=1, maximum=1000)
    role = validate_choice(role, STEP_ROLES, "role")
    due = validate_int(due_minutes, "due_minutes", minimum=0, maximum=10080)
    now = now_iso()
    with store.mutate(actor) as conn:
        clash = conn.execute(
            "SELECT id FROM playbook_steps WHERE playbook_code = ? AND seq = ?",
            (playbook["code"], seq),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"playbook {playbook['code']} already has a step {seq}",
                code="step_exists",
            )
        cur = conn.execute(
            "INSERT INTO playbook_steps (playbook_code, seq, title, role,"
            " due_minutes, critical, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                playbook["code"],
                seq,
                validate_text(title, "title", max_len=300),
                role,
                due,
                1 if critical else 0,
                optional_text(notes, "notes"),
                now,
            ),
        )
        step_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "playbook-step",
            "emergency_playbook",
            str(playbook["code"]),
            f"step {seq}: {title}",
        )
    row = store.one("SELECT * FROM playbook_steps WHERE id = ?", (step_id,))
    return row or {}


def review_playbook(
    store: Store, actor: str, code: str, *, on: str | None = None, notes: str = ""
) -> Row:
    playbook = get_playbook(store, code)
    reviewed = _date_or_today(on, "on")
    if reviewed < str(playbook["last_reviewed_on"]):
        raise ValidationError(
            "review date predates the last review", code="invalid_range"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE emergency_playbooks SET last_reviewed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (reviewed, now_iso(), playbook["code"]),
        )
        store.audit(
            conn,
            actor,
            "playbook-review",
            "emergency_playbook",
            str(playbook["code"]),
            f"reviewed {reviewed} {notes}".strip(),
        )
    return get_playbook(store, str(playbook["code"]))


def retire_playbook(store: Store, actor: str, code: str, *, reason: str = "") -> Row:
    playbook = get_playbook(store, code)
    if playbook["live_events"]:
        raise ConflictError(
            f"playbook {playbook['code']} has {playbook['live_events']}"
            " live emergency event(s)",
            code="playbook_in_use",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE emergency_playbooks SET status = 'retired',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), playbook["code"]),
        )
        store.audit(
            conn,
            actor,
            "playbook-retire",
            "emergency_playbook",
            str(playbook["code"]),
            reason.strip(),
        )
    return get_playbook(store, str(playbook["code"]))


def matching_playbook(
    store: Store, *, trigger_kind: str, tank_code: str | None = None
) -> Row | None:
    """The most specific active playbook for a trigger and tank."""
    trigger_kind = validate_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    candidates = list_playbooks(store, trigger_kind=trigger_kind, status="active")
    scoped = [p for p in candidates if tank and p["tank_code"] == tank["code"]]
    if scoped:
        return scoped[0]
    exhibit_scoped = [
        p
        for p in candidates
        if tank and p["exhibit_code"] == tank["exhibit_code"] and not p["tank_code"]
    ]
    if exhibit_scoped:
        return exhibit_scoped[0]
    site_wide = [p for p in candidates if not p["tank_code"] and not p["exhibit_code"]]
    return site_wide[0] if site_wide else None


# -- declaring and responding ----------------------------------------------------------


def declare(
    store: Store,
    actor: str,
    *,
    code: str,
    trigger_kind: str,
    tank_code: str | None = None,
    equipment_code: str | None = None,
    playbook_code: str | None = None,
    incident_id: int | None = None,
    severity: str | None = None,
    declared_on: str | None = None,
    declared_time: str | None = None,
    summary: str = "",
    mark_equipment_down: bool = True,
) -> Row:
    code = validate_code(code, "emergency code")
    trigger_kind = validate_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    declared = _date_or_today(declared_on, "declared_on")
    declared_at = _time_or_blank(declared_time, "declared_time")
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    equipment = None
    if equipment_code:
        equipment = store.one(
            "SELECT * FROM equipment WHERE code = ?",
            (validate_code(equipment_code, "equipment code"),),
        )
        if equipment is None:
            raise NotFoundError(
                f"equipment {equipment_code} does not exist",
                code="equipment_not_found",
            )
        if equipment["status"] == "decommissioned":
            raise ConflictError(
                f"equipment {equipment['code']} is decommissioned",
                code="equipment_decommissioned",
            )
        if tank and equipment["tank_code"] not in (None, tank["code"]):
            raise ConflictError(
                f"equipment {equipment['code']} serves"
                f" {equipment['tank_code']}, not {tank['code']}",
                code="equipment_mismatch",
            )
        if tank is None and equipment["tank_code"]:
            tank = tanks_mod.get_tank(store, str(equipment["tank_code"]))
    playbook = None
    if playbook_code:
        playbook = get_playbook(store, playbook_code)
        if playbook["status"] != "active":
            raise ConflictError(
                f"playbook {playbook['code']} is {playbook['status']}",
                code="playbook_retired",
            )
        if playbook["trigger_kind"] != trigger_kind:
            raise ConflictError(
                f"playbook {playbook['code']} is for"
                f" {playbook['trigger_kind']}, not {trigger_kind}",
                code="playbook_mismatch",
            )
    else:
        playbook = matching_playbook(
            store,
            trigger_kind=trigger_kind,
            tank_code=str(tank["code"]) if tank else None,
        )
    incident = None
    if incident_id is not None:
        incident = store.one(
            "SELECT * FROM incidents WHERE id = ?",
            (validate_int(incident_id, "incident_id", minimum=1),),
        )
        if incident is None:
            raise NotFoundError(
                f"incident {incident_id} does not exist",
                code="incident_not_found",
            )
        if tank and incident["tank_code"] not in (None, tank["code"]):
            raise ConflictError(
                f"incident {incident['code']} is about tank"
                f" {incident['tank_code']}, not {tank['code']}",
                code="incident_mismatch",
            )
    severity_value = (
        validate_choice(severity, SEVERITIES, "severity")
        if severity
        else str(playbook["severity"])
        if playbook
        else "high"
    )
    animals_at_risk = 0
    if tank:
        animals_at_risk = int(
            store.scalar(
                "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
                " WHERE tank_code = ? AND status IN ('resident',"
                " 'quarantine')",
                (tank["code"],),
            )
            or 0
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM emergency_events WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"emergency {code} already exists", code="emergency_exists"
            )
        if tank:
            live = conn.execute(
                "SELECT code FROM emergency_events WHERE tank_code = ?"
                " AND trigger_kind = ? AND status IN ('declared',"
                " 'responding', 'stabilised', 'recovered')",
                (tank["code"], trigger_kind),
            ).fetchone()
            if live:
                raise ConflictError(
                    f"{trigger_kind} in {tank['code']} is already live"
                    f" as {live[0]}; escalate it instead",
                    code="emergency_duplicate",
                )
        conn.execute(
            "INSERT INTO emergency_events (code, playbook_code,"
            " trigger_kind, severity, status, escalation_level,"
            " tank_code, equipment_code, incident_id, declared_on,"
            " declared_time, animals_at_risk, summary, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, 'declared', 0, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?)",
            (
                code,
                playbook["code"] if playbook else None,
                trigger_kind,
                severity_value,
                tank["code"] if tank else None,
                equipment["code"] if equipment else None,
                incident["id"] if incident else None,
                declared,
                declared_at,
                animals_at_risk,
                optional_text(summary, "summary", max_len=1000),
                now,
                now,
            ),
        )
        if equipment and mark_equipment_down and equipment["status"] != "down":
            conn.execute(
                "UPDATE equipment SET status = 'down', updated_at = ?"
                " WHERE code = ?",
                (now, equipment["code"]),
            )
            store.audit(
                conn,
                actor,
                "equipment-down",
                "equipment",
                str(equipment["code"]),
                f"marked down by emergency {code}",
            )
        store.audit(
            conn,
            actor,
            "declare",
            "emergency_event",
            code,
            f"{trigger_kind} severity {severity_value}"
            f" tank {tank['code'] if tank else '-'}"
            f" animals at risk {animals_at_risk}",
        )
    return get_event(store, code)


def _event_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    steps_done = store.scalar(
        "SELECT COUNT(*) FROM emergency_step_completions"
        " WHERE event_code = ? AND outcome = 'done'",
        (row["code"],),
    )
    row["steps_done"] = steps_done
    if row["playbook_code"]:
        row["critical_steps_total"] = store.scalar(
            "SELECT COUNT(*) FROM playbook_steps WHERE playbook_code = ?"
            " AND critical = 1",
            (row["playbook_code"],),
        )
        row["critical_steps_done"] = store.scalar(
            "SELECT COUNT(*) FROM emergency_step_completions c"
            " JOIN playbook_steps s ON s.id = c.step_id"
            " WHERE c.event_code = ? AND c.outcome = 'done'"
            " AND s.critical = 1",
            (row["code"],),
        )
    else:
        row["critical_steps_total"] = 0
        row["critical_steps_done"] = 0
    if row["stabilised_on"]:
        row["stabilise_minutes"] = _moment(
            str(row["stabilised_on"]), str(row["stabilised_time"])
        ) - _moment(str(row["declared_on"]), str(row["declared_time"]))
        playbook = (
            store.one(
                "SELECT response_target_minutes FROM emergency_playbooks"
                " WHERE code = ?",
                (row["playbook_code"],),
            )
            if row["playbook_code"]
            else None
        )
        row["response_target_minutes"] = (
            int(playbook["response_target_minutes"]) if playbook else None
        )
        row["within_target"] = bool(
            playbook
            and row["stabilise_minutes"] <= int(playbook["response_target_minutes"])
        )
    row["open_critical_water_alerts"] = (
        store.scalar(
            "SELECT COUNT(*) FROM water_alerts WHERE tank_code = ?"
            " AND severity = 'critical' AND status != 'resolved'",
            (row["tank_code"],),
        )
        if row["tank_code"]
        else 0
    )
    row["impact_assessed"] = store.scalar(
        "SELECT COUNT(*) FROM emergency_impacts WHERE event_code = ?",
        (row["code"],),
    )
    row["open_review_actions"] = store.scalar(
        "SELECT COUNT(*) FROM emergency_review_actions"
        " WHERE event_code = ? AND status = 'open'",
        (row["code"],),
    )
    return row


def get_event(store: Store, code: str) -> Row:
    code = validate_code(code, "emergency code")
    row = store.one("SELECT * FROM emergency_events WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"emergency {code} does not exist", code="emergency_not_found"
        )
    return _event_extras(store, row)


def list_events(
    store: Store,
    *,
    status: str | None = None,
    tank_code: str | None = None,
    trigger_kind: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM emergency_events WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, EVENT_STATUSES, "status"))
    if tank_code:
        sql += " AND tank_code = ?"
        params.append(tanks_mod.get_tank(store, tank_code)["code"])
    if trigger_kind:
        sql += " AND trigger_kind = ?"
        params.append(validate_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind"))
    sql += " ORDER BY declared_on DESC, code"
    return [_event_extras(store, row) for row in store.all(sql, tuple(params))]


def _transition(
    store: Store,
    actor: str,
    event: Row,
    *,
    allowed: tuple[str, ...],
    target: str,
    detail: str,
    extra_sql: str = "",
    extra_params: tuple[object, ...] = (),
) -> None:
    if event["status"] not in allowed:
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};"
            f" it cannot become {target}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            # extra_sql is an internal constant fragment, never user input.
            "UPDATE emergency_events SET status = ?, updated_at = ?"  # noqa: S608
            + extra_sql
            + " WHERE code = ?",
            (target, now_iso(), *extra_params, event["code"]),
        )
        store.audit(
            conn,
            actor,
            "emergency-status",
            "emergency_event",
            str(event["code"]),
            f"{event['status']}->{target}: {detail}".strip(),
        )


def respond(store: Store, actor: str, code: str, *, notes: str = "") -> Row:
    event = get_event(store, code)
    _transition(
        store,
        actor,
        event,
        allowed=("declared",),
        target="responding",
        detail=notes or "response started",
    )
    return get_event(store, str(event["code"]))


def escalate(store: Store, actor: str, code: str, *, reason: str) -> Row:
    event = get_event(store, code)
    if event["status"] not in ("declared", "responding", "stabilised"):
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};" " escalation is over",
            code="invalid_transition",
        )
    if not reason.strip():
        raise ValidationError(
            "escalating an emergency needs a reason", code="reason_required"
        )
    level = int(event["escalation_level"])
    if level >= 3:
        raise ConflictError(
            f"emergency {event['code']} is already at escalation level 3",
            code="escalation_max",
        )
    rank = _SEVERITY_RANK[str(event["severity"])]
    severity = SEVERITIES[min(rank + 1, len(SEVERITIES) - 1)]
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE emergency_events SET escalation_level = ?,"
            " severity = ?, updated_at = ? WHERE code = ?",
            (level + 1, severity, now_iso(), event["code"]),
        )
        store.audit(
            conn,
            actor,
            "escalate",
            "emergency_event",
            str(event["code"]),
            f"level {level}->{level + 1} severity {severity}:" f" {reason.strip()}",
        )
    return get_event(store, str(event["code"]))


def complete_step(
    store: Store,
    actor: str,
    event_code: str,
    step_id: int,
    *,
    skip: bool = False,
    reason: str = "",
    on: str | None = None,
    at_time: str | None = None,
    notes: str = "",
) -> Row:
    event = get_event(store, event_code)
    if event["status"] not in ("responding", "stabilised"):
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};"
            " steps complete while responding",
            code="not_responding",
        )
    if not event["playbook_code"]:
        raise ConflictError(
            f"emergency {event['code']} has no playbook steps",
            code="no_playbook",
        )
    step = store.one(
        "SELECT * FROM playbook_steps WHERE id = ? AND playbook_code = ?",
        (validate_int(step_id, "step_id", minimum=1), event["playbook_code"]),
    )
    if step is None:
        raise NotFoundError(
            f"step {step_id} is not in playbook {event['playbook_code']}",
            code="step_not_found",
        )
    if skip and step["critical"]:
        raise ConflictError(
            f"step {step['seq']} ({step['title']}) is critical;"
            " it cannot be skipped",
            code="critical_step",
        )
    if skip and not reason.strip():
        raise ValidationError("skipping a step needs a reason", code="reason_required")
    if step["critical"] and not skip:
        earlier = store.all(
            "SELECT s.seq, s.title FROM playbook_steps s"
            " WHERE s.playbook_code = ? AND s.critical = 1 AND s.seq < ?"
            " AND NOT EXISTS (SELECT 1 FROM emergency_step_completions c"
            "                 WHERE c.event_code = ? AND c.step_id = s.id"
            "                 AND c.outcome = 'done')"
            " ORDER BY s.seq",
            (event["playbook_code"], step["seq"], event["code"]),
        )
        if earlier:
            raise ConflictError(
                "critical steps complete in order; step"
                f" {earlier[0]['seq']} ({earlier[0]['title']}) is"
                " still open",
                code="step_order",
            )
    completed = _date_or_today(on, "on")
    completed_at = _time_or_blank(at_time, "at_time")
    outcome = "skipped" if skip else "done"
    now = now_iso()
    with store.mutate(actor) as conn:
        existing = conn.execute(
            "SELECT outcome FROM emergency_step_completions"
            " WHERE event_code = ? AND step_id = ?",
            (event["code"], step["id"]),
        ).fetchone()
        if existing:
            raise ConflictError(
                f"step {step['seq']} is already {existing[0]}",
                code="step_already_done",
            )
        cur = conn.execute(
            "INSERT INTO emergency_step_completions (event_code, step_id,"
            " outcome, completed_by, completed_on, completed_time,"
            " reason, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                event["code"],
                step["id"],
                outcome,
                actor,
                completed,
                completed_at,
                optional_text(reason, "reason", max_len=300),
                optional_text(notes, "notes"),
                now,
            ),
        )
        completion_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "emergency-step",
            "emergency_event",
            str(event["code"]),
            f"step {step['seq']} {outcome}: {step['title']}",
        )
    row = (
        store.one(
            "SELECT * FROM emergency_step_completions WHERE id = ?",
            (completion_id,),
        )
        or {}
    )
    row["step_seq"] = step["seq"]
    row["step_title"] = step["title"]
    if completed_at and event["declared_time"]:
        row["minutes_after_declaration"] = _moment(completed, completed_at) - _moment(
            str(event["declared_on"]), str(event["declared_time"])
        )
        row["overdue"] = row["minutes_after_declaration"] > int(step["due_minutes"])
    return row


def list_step_completions(store: Store, event_code: str) -> list[Row]:
    event = get_event(store, event_code)
    return store.all(
        "SELECT c.*, s.seq AS step_seq, s.title AS step_title,"
        " s.critical AS step_critical FROM emergency_step_completions c"
        " JOIN playbook_steps s ON s.id = c.step_id"
        " WHERE c.event_code = ? ORDER BY s.seq",
        (event["code"],),
    )


def overdue_steps(
    store: Store, *, as_of: str | None = None, at_time: str | None = None
) -> list[Row]:
    """Open playbook steps on live events past their due minute."""
    day = _date_or_today(as_of, "as_of")
    moment = _moment(day, _time_or_blank(at_time, "at_time") or "23:59")
    rows = store.all(
        "SELECT e.code AS event_code, e.declared_on, e.declared_time,"
        " s.id AS step_id, s.seq, s.title, s.role, s.due_minutes,"
        " s.critical FROM emergency_events e"
        " JOIN playbook_steps s ON s.playbook_code = e.playbook_code"
        " WHERE e.status IN ('declared', 'responding')"
        " AND NOT EXISTS (SELECT 1 FROM emergency_step_completions c"
        "                 WHERE c.event_code = e.code"
        "                 AND c.step_id = s.id)"
        " ORDER BY e.declared_on, s.seq"
    )
    overdue: list[Row] = []
    for row in rows:
        declared = _moment(str(row["declared_on"]), str(row["declared_time"]))
        elapsed = moment - declared
        if elapsed > int(row["due_minutes"]):
            row = dict(row)
            row["minutes_overdue"] = elapsed - int(row["due_minutes"])
            overdue.append(row)
    return overdue


def stabilise(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    at_time: str | None = None,
    notes: str = "",
) -> Row:
    event = get_event(store, code)
    if event["critical_steps_done"] < event["critical_steps_total"]:
        raise ConflictError(
            f"emergency {event['code']} has"
            f" {event['critical_steps_done']} of"
            f" {event['critical_steps_total']} critical steps done;"
            " it is not stabilised",
            code="critical_steps_open",
        )
    stabilised = _date_or_today(on, "on")
    stabilised_at = _time_or_blank(at_time, "at_time")
    if _moment(stabilised, stabilised_at) < _moment(
        str(event["declared_on"]), str(event["declared_time"])
    ):
        raise ValidationError("stabilised before it was declared", code="invalid_range")
    _transition(
        store,
        actor,
        event,
        allowed=("responding",),
        target="stabilised",
        detail=notes or f"stabilised {stabilised} {stabilised_at}".strip(),
        extra_sql=", stabilised_on = ?, stabilised_time = ?",
        extra_params=(stabilised, stabilised_at),
    )
    return get_event(store, str(event["code"]))


def recover(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    at_time: str | None = None,
    restore_equipment: bool = False,
    override_reason: str = "",
    notes: str = "",
) -> Row:
    event = get_event(store, code)
    if event["status"] != "stabilised":
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};"
            " only a stabilised emergency recovers",
            code="invalid_transition",
        )
    if event["open_critical_water_alerts"] and not override_reason.strip():
        raise ConflictError(
            f"tank {event['tank_code']} still has"
            f" {event['open_critical_water_alerts']} open critical"
            " water alert(s); resolve them or pass an override reason",
            code="water_alerts_open",
        )
    recovered = _date_or_today(on, "on")
    recovered_at = _time_or_blank(at_time, "at_time")
    with store.mutate(actor) as conn:
        if restore_equipment and event["equipment_code"]:
            conn.execute(
                "UPDATE equipment SET status = 'running', updated_at = ?"
                " WHERE code = ? AND status = 'down'",
                (now_iso(), event["equipment_code"]),
            )
            store.audit(
                conn,
                actor,
                "equipment-restored",
                "equipment",
                str(event["equipment_code"]),
                f"restored after emergency {event['code']}",
            )
        conn.execute(
            "UPDATE emergency_events SET status = 'recovered',"
            " recovered_on = ?, recovered_time = ?, updated_at = ?"
            " WHERE code = ?",
            (recovered, recovered_at, now_iso(), event["code"]),
        )
        store.audit(
            conn,
            actor,
            "emergency-status",
            "emergency_event",
            str(event["code"]),
            f"stabilised->recovered {recovered}"
            + (f" override: {override_reason.strip()}" if override_reason else "")
            + (f" {notes}" if notes else ""),
        )
    return get_event(store, str(event["code"]))


# -- impact and review -----------------------------------------------------------------


def assess_impact(
    store: Store,
    actor: str,
    event_code: str,
    specimen_code: str,
    *,
    outcome: str,
    destination_tank_code: str | None = None,
    on: str | None = None,
    notes: str = "",
) -> Row:
    event = get_event(store, event_code)
    if event["status"] not in ("stabilised", "recovered"):
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};"
            " impact is assessed once stabilised",
            code="not_stabilised",
        )
    outcome = validate_choice(outcome, IMPACT_OUTCOMES, "outcome")
    specimen = get_specimen(store, specimen_code)
    if event["tank_code"] and specimen["tank_code"] not in (
        event["tank_code"],
        None,
    ):
        raise ConflictError(
            f"specimen {specimen['code']} is in {specimen['tank_code']},"
            f" not emergency tank {event['tank_code']}",
            code="specimen_not_in_tank",
        )
    destination = None
    if outcome == "moved":
        if not destination_tank_code:
            raise ValidationError(
                "a moved animal needs a destination tank",
                code="destination_required",
            )
        destination = tanks_mod.get_tank(store, destination_tank_code)
        if destination["code"] == specimen["tank_code"]:
            raise ValidationError(
                "destination is the tank it is already in",
                code="invalid_destination",
            )
        species = store.one(
            "SELECT * FROM species WHERE code = ?", (specimen["species_code"],)
        )
        if species is not None:
            check_placement(
                store,
                species,
                destination,
                int(specimen["quantity"]),
                exclude_specimen=str(specimen["code"]),
                quarantine=destination["status"] == "quarantine",
            )
    elif destination_tank_code:
        raise ValidationError(
            "only a moved animal has a destination tank",
            code="invalid_destination",
        )
    assessed = _date_or_today(on, "on")
    stamp = now_iso()
    with store.mutate(actor) as conn:
        existing = conn.execute(
            "SELECT outcome FROM emergency_impacts WHERE event_code = ?"
            " AND specimen_code = ?",
            (event["code"], specimen["code"]),
        ).fetchone()
        if existing:
            raise ConflictError(
                f"specimen {specimen['code']} already assessed as"
                f" {existing[0]} for {event['code']}",
                code="impact_already_assessed",
            )
        if outcome == "deceased":
            conn.execute(
                "INSERT INTO mortality_records (specimen_code, quantity,"
                " died_on, cause, necropsy, actor, at)"
                " VALUES (?, ?, ?, ?, '', ?, ?)",
                (
                    specimen["code"],
                    specimen["quantity"],
                    assessed,
                    f"emergency {event['code']} ({event['trigger_kind']})",
                    actor,
                    stamp,
                ),
            )
            conn.execute(
                "UPDATE specimens SET status = 'deceased',"
                " tank_code = NULL, updated_at = ? WHERE code = ?",
                (stamp, specimen["code"]),
            )
        elif outcome == "moved" and destination is not None:
            new_status = (
                "quarantine" if destination["status"] == "quarantine" else "resident"
            )
            conn.execute(
                "UPDATE specimens SET tank_code = ?, status = ?,"
                " updated_at = ? WHERE code = ?",
                (destination["code"], new_status, stamp, specimen["code"]),
            )
            conn.execute(
                "INSERT INTO transfers (specimen_code, from_tank_code,"
                " to_tank_code, reason, actor, at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    specimen["code"],
                    specimen["tank_code"],
                    destination["code"],
                    f"emergency evacuation {event['code']}",
                    actor,
                    stamp,
                ),
            )
        cur = conn.execute(
            "INSERT INTO emergency_impacts (event_code, specimen_code,"
            " outcome, destination_tank_code, assessed_by, assessed_on,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event["code"],
                specimen["code"],
                outcome,
                destination["code"] if destination else None,
                actor,
                assessed,
                optional_text(notes, "notes"),
                stamp,
            ),
        )
        impact_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "impact",
            "emergency_event",
            str(event["code"]),
            f"{specimen['code']} {outcome}",
        )
    row = store.one("SELECT * FROM emergency_impacts WHERE id = ?", (impact_id,))
    return row or {}


def list_impacts(store: Store, event_code: str) -> list[Row]:
    event = get_event(store, event_code)
    return store.all(
        "SELECT * FROM emergency_impacts WHERE event_code = ?"
        " ORDER BY specimen_code",
        (event["code"],),
    )


def add_review_action(
    store: Store,
    actor: str,
    event_code: str,
    *,
    title: str,
    due_on: str,
    owner_keeper_code: str | None = None,
    owner_name: str = "",
    notes: str = "",
) -> Row:
    event = get_event(store, event_code)
    due = parse_date(due_on, "due_on")
    if due < str(event["declared_on"]):
        raise ValidationError(
            "review action due before the emergency", code="invalid_range"
        )
    keeper = None
    if owner_keeper_code:
        keeper = store.one(
            "SELECT code FROM keepers WHERE code = ?",
            (validate_code(owner_keeper_code, "keeper code"),),
        )
        if keeper is None:
            raise NotFoundError(
                f"keeper {owner_keeper_code} does not exist",
                code="keeper_not_found",
            )
    if not keeper and not owner_name.strip():
        raise ValidationError(
            "a review action needs an owner (--owner-keeper or" " --owner-name)",
            code="owner_required",
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO emergency_review_actions (event_code, title,"
            " owner_keeper_code, owner_name, due_on, status, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'open',"
            " ?, ?, ?)",
            (
                event["code"],
                validate_text(title, "title", max_len=300),
                keeper["code"] if keeper else None,
                optional_text(owner_name, "owner_name", max_len=200),
                due,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        action_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "review-action",
            "emergency_event",
            str(event["code"]),
            f"{title} due {due}",
        )
    row = store.one("SELECT * FROM emergency_review_actions WHERE id = ?", (action_id,))
    return row or {}


def list_review_actions(
    store: Store,
    *,
    event_code: str | None = None,
    status: str | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM emergency_review_actions WHERE 1 = 1"
    params: list[object] = []
    if event_code:
        sql += " AND event_code = ?"
        params.append(get_event(store, event_code)["code"])
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, ACTION_STATUSES, "status"))
    if overdue_as_of:
        sql += " AND status = 'open' AND due_on < ?"
        params.append(parse_date(overdue_as_of, "overdue_as_of"))
    sql += " ORDER BY due_on, id"
    return store.all(sql, tuple(params))


def set_review_action_status(
    store: Store,
    actor: str,
    action_id: int,
    status: str,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    status = validate_choice(status, ACTION_STATUSES, "status")
    row = store.one(
        "SELECT * FROM emergency_review_actions WHERE id = ?",
        (validate_int(action_id, "action_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"review action {action_id} does not exist",
            code="action_not_found",
        )
    if row["status"] != "open":
        raise ConflictError(
            f"review action {action_id} is {row['status']}",
            code="invalid_transition",
        )
    if status == "open":
        raise ValidationError(
            "a review action is already open", code="invalid_transition"
        )
    completed = _date_or_today(on, "on") if status == "done" else None
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE emergency_review_actions SET status = ?,"
            " completed_on = ?, completed_by = ?, notes = ?,"
            " updated_at = ? WHERE id = ?",
            (
                status,
                completed,
                actor if status == "done" else "",
                optional_text(notes or str(row["notes"]), "notes"),
                now_iso(),
                action_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "review-action-status",
            "emergency_event",
            str(row["event_code"]),
            f"action {action_id} {status}: {row['title']}",
        )
    updated = store.one(
        "SELECT * FROM emergency_review_actions WHERE id = ?", (action_id,)
    )
    return updated or {}


def close(
    store: Store,
    actor: str,
    code: str,
    *,
    review_summary: str,
    on: str | None = None,
) -> Row:
    event = get_event(store, code)
    if event["status"] != "recovered":
        raise ConflictError(
            f"emergency {event['code']} is {event['status']};"
            " only a recovered emergency closes",
            code="invalid_transition",
        )
    if not review_summary.strip():
        raise ValidationError(
            "closing an emergency needs a post-incident review summary",
            code="review_required",
        )
    if event["tank_code"]:
        unassessed = store.all(
            "SELECT sp.code FROM specimens sp WHERE sp.tank_code = ?"
            " AND sp.status IN ('resident', 'quarantine')"
            " AND NOT EXISTS (SELECT 1 FROM emergency_impacts i"
            "                 WHERE i.event_code = ?"
            "                 AND i.specimen_code = sp.code)"
            " ORDER BY sp.code",
            (event["tank_code"], event["code"]),
        )
        if unassessed:
            codes = ", ".join(str(r["code"]) for r in unassessed)
            raise ConflictError(
                f"impact not assessed for {codes} in"
                f" {event['tank_code']}; assess every resident before"
                " closing",
                code="impact_incomplete",
            )
    closed = _date_or_today(on, "on")
    _transition(
        store,
        actor,
        event,
        allowed=("recovered",),
        target="closed",
        detail=f"closed {closed}",
        extra_sql=", closed_on = ?, review_summary = ?",
        extra_params=(
            closed,
            optional_text(review_summary, "review_summary", max_len=2000),
        ),
    )
    return get_event(store, str(event["code"]))


# -- report ----------------------------------------------------------------------------


def emergency_report(store: Store, *, as_of: str | None = None) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    events = list_events(store)
    live = [e for e in events if e["status"] in LIVE_EVENT_STATUSES]
    stabilised = [e for e in events if e.get("stabilise_minutes") is not None]
    within = [e for e in stabilised if e.get("within_target")]
    outcomes: dict[str, int] = {}
    for row in store.all(
        "SELECT outcome, COUNT(*) AS n FROM emergency_impacts" " GROUP BY outcome"
    ):
        outcomes[str(row["outcome"])] = int(row["n"])
    return {
        "as_of": as_of,
        "events_by_status": {
            status: sum(1 for e in events if e["status"] == status)
            for status in EVENT_STATUSES
            if any(e["status"] == status for e in events)
        },
        "live_events": live,
        "escalated_live": [e["code"] for e in live if int(e["escalation_level"]) > 0],
        "animals_at_risk_live": sum(int(e["animals_at_risk"]) for e in live),
        "overdue_steps": overdue_steps(store, as_of=as_of),
        "overdue_review_actions": list_review_actions(store, overdue_as_of=as_of),
        "playbooks_review_due": [
            p["code"] for p in list_playbooks(store, review_due=True, as_of=as_of)
        ],
        "impact_outcomes": outcomes,
        "mean_stabilise_minutes": (
            round(
                sum(int(e["stabilise_minutes"]) for e in stabilised) / len(stabilised),
                1,
            )
            if stabilised
            else None
        ),
        "within_target_percent": percent(len(within), len(stabilised)),
    }
