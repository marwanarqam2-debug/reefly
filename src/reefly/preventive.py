"""Preventive-health calendar: species protocols, generated tasks.

Health checks record what was found; treatments cure what is wrong.
Neither answers "which animals are due their annual bloodwork,
deworming or eye screen this month?" -- that lived in keeper
spreadsheets. This module makes it a protocol:

* A protocol targets one species (or every species) with a kind
  (vaccination, deworming, screening, bloodwork, dental, eye,
  weight-review), an interval, a grace period, an initial offset
  from acquisition for the first cycle, a priority, and whether a
  vet must perform it.
* ``generate`` materialises tasks for live specimens whose next due
  date -- last completion plus interval, or acquisition plus the
  initial offset for the first cycle -- falls inside the horizon.
  It is idempotent: one open task per protocol and specimen, ever.
* Tasks complete (a vet protocol refuses completion without a
  recorded condition, and completing with a condition writes the
  linked health check in the same transaction), defer with a reason
  (capped in length and count, so deferral cannot become quiet
  abandonment), or skip with a reason (the next cycle then runs
  from the skipped due date, not from today, so skipping does not
  buy a whole extra interval).
* Due lists escalate by grace: inside grace is merely due, past it
  overdue, and a critical protocol past grace -- or anything a full
  interval late -- is escalated. Pausing a protocol stops generation
  and hides its tasks from due lists; retiring it cancels its open
  tasks. Compliance reporting counts on-time versus late completions
  per protocol.
"""

from __future__ import annotations

from reefly import health
from reefly import species as species_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

KINDS = (
    "vaccination",
    "deworming",
    "screening",
    "bloodwork",
    "dental",
    "eye",
    "weight-review",
)
PRIORITIES = ("routine", "important", "critical")
PROTOCOL_STATUSES = ("active", "paused", "retired")
PROTOCOL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
TASK_STATUSES = ("scheduled", "deferred", "completed", "skipped", "cancelled")
OPEN_TASK_STATUSES = ("scheduled", "deferred")
MAX_DEFERS = 3
MAX_DEFER_DAYS = 90


def _protocol_row(store: Store, code: str) -> Row:
    code = validate_code(code, "protocol code")
    row = store.one("SELECT * FROM preventive_protocols WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"preventive protocol {code} does not exist",
            code="protocol_not_found",
        )
    return row


def _task_row(store: Store, task_id: int) -> Row:
    task_id = validate_int(task_id, "task_id", minimum=1)
    row = store.one(
        "SELECT t.*, p.code AS protocol_code, p.kind, p.priority,"
        " p.grace_days, p.interval_days, p.requires_vet,"
        " p.status AS protocol_status"
        " FROM preventive_tasks t"
        " JOIN preventive_protocols p ON p.id = t.protocol_id"
        " WHERE t.id = ?",
        (task_id,),
    )
    if row is None:
        raise NotFoundError(
            f"preventive task {task_id} does not exist", code="task_not_found"
        )
    return row


def create_protocol(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    interval_days: int,
    species_code: str | None = None,
    grace_days: int = 14,
    initial_offset_days: int = 30,
    priority: str = "routine",
    requires_vet: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "protocol code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, KINDS, "kind")
    interval_days = validate_int(
        interval_days, "interval_days", minimum=1, maximum=3650
    )
    grace_days = validate_int(grace_days, "grace_days", minimum=0, maximum=365)
    initial_offset_days = validate_int(
        initial_offset_days, "initial_offset_days", minimum=0, maximum=3650
    )
    priority = validate_choice(priority, PRIORITIES, "priority")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        species = species_mod.get_species(store, species_code) if species_code else None
        if conn.execute(
            "SELECT 1 FROM preventive_protocols WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"preventive protocol {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO preventive_protocols (code, species_code, name,"
            " kind, interval_days, grace_days, initial_offset_days,"
            " priority, requires_vet, status, created_by, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                code,
                species["code"] if species else None,
                name,
                kind,
                interval_days,
                grace_days,
                initial_offset_days,
                priority,
                1 if requires_vet else 0,
                actor,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "preventive_protocol",
            code,
            f"{kind} every {interval_days}d for"
            f" {species['code'] if species else 'all species'}",
        )
    return get_protocol(store, code)


def get_protocol(store: Store, code: str) -> Row:
    protocol = _protocol_row(store, code)
    counts = (
        store.one(
            "SELECT COUNT(*) AS tasks,"
            " COALESCE(SUM(status IN ('scheduled', 'deferred')), 0) AS open_tasks,"
            " COALESCE(SUM(status = 'completed'), 0) AS completed_tasks"
            " FROM preventive_tasks WHERE protocol_id = ?",
            (protocol["id"],),
        )
        or {}
    )
    protocol.update({k: int(v) for k, v in counts.items()})
    protocol["requires_vet"] = bool(protocol["requires_vet"])
    return protocol


def list_protocols(
    store: Store,
    *,
    species_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if species_code is not None:
        clauses.append("(p.species_code = ? OR p.species_code IS NULL)")
        params.append(str(species_mod.get_species(store, species_code)["code"]))
    if status is not None:
        clauses.append("p.status = ?")
        params.append(validate_choice(status, PROTOCOL_STATUSES, "status"))
    if kind is not None:
        clauses.append("p.kind = ?")
        params.append(validate_choice(kind, KINDS, "kind"))
    sql = (
        "SELECT p.*, COUNT(t.id) AS tasks,"
        " COALESCE(SUM(t.status IN ('scheduled', 'deferred')), 0)"
        "   AS open_tasks"
        " FROM preventive_protocols p"
        " LEFT JOIN preventive_tasks t ON t.protocol_id = p.id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY p.id ORDER BY p.code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["tasks"] = int(row["tasks"])
        row["open_tasks"] = int(row["open_tasks"])
        row["requires_vet"] = bool(row["requires_vet"])
    return rows


def set_protocol_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, PROTOCOL_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        protocol = _protocol_row(store, code)
        current = str(protocol["status"])
        if status == current:
            raise ConflictError(
                f"protocol {protocol['code']} is already {status}",
                code="no_change",
            )
        if status not in PROTOCOL_TRANSITIONS[current]:
            raise ConflictError(
                f"protocol cannot go from {current} to {status};" " retired is final",
                code="invalid_transition",
            )
        cancelled = 0
        if status == "retired":
            cursor = conn.execute(
                "UPDATE preventive_tasks SET status = 'cancelled',"
                " outcome = ?, updated_at = ?"
                " WHERE protocol_id = ?"
                " AND status IN ('scheduled', 'deferred')",
                (
                    f"protocol retired{': ' + reason if reason else ''}",
                    now_iso(),
                    protocol["id"],
                ),
            )
            cancelled = cursor.rowcount
        conn.execute(
            "UPDATE preventive_protocols SET status = ?, updated_at = ?"
            " WHERE id = ?",
            (status, now_iso(), protocol["id"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "preventive_protocol",
            str(protocol["code"]),
            f"{current} -> {status}"
            + (f"; cancelled {cancelled} open tasks" if cancelled else "")
            + (f": {reason}" if reason else ""),
        )
    return get_protocol(store, code)


def _next_due(store: Store, protocol: Row, specimen: Row) -> str:
    """Next due date from the last resolved cycle or acquisition."""
    last = store.one(
        "SELECT status, due_on, completed_on FROM preventive_tasks"
        " WHERE protocol_id = ? AND specimen_code = ?"
        " AND status IN ('completed', 'skipped')"
        " ORDER BY COALESCE(completed_on, due_on) DESC, id DESC LIMIT 1",
        (protocol["id"], specimen["code"]),
    )
    if last is None:
        return add_days(
            str(specimen["acquired_on"]), int(protocol["initial_offset_days"])
        )
    basis = (
        str(last["completed_on"])
        if last["status"] == "completed"
        else str(last["due_on"])
    )
    return add_days(basis, int(protocol["interval_days"]))


def generate_tasks(
    store: Store,
    actor: str,
    *,
    horizon_days: int = 30,
    on: str | None = None,
    protocol_code: str | None = None,
) -> Row:
    """Materialise due tasks inside the horizon; safe to re-run."""
    horizon_days = validate_int(horizon_days, "horizon_days", minimum=0, maximum=730)
    day = date_or_today(on, "on")
    horizon = add_days(day, horizon_days)
    created: list[Row] = []
    with store.mutate(actor) as conn:
        if protocol_code is not None:
            protocols = [_protocol_row(store, protocol_code)]
            if protocols[0]["status"] != "active":
                raise ConflictError(
                    f"protocol {protocols[0]['code']} is"
                    f" {protocols[0]['status']}; only active protocols"
                    " generate tasks",
                    code="protocol_not_active",
                )
        else:
            protocols = store.all(
                "SELECT * FROM preventive_protocols WHERE status = 'active'"
                " ORDER BY code"
            )
        for protocol in protocols:
            if protocol["species_code"]:
                specimens = store.all(
                    "SELECT * FROM specimens WHERE species_code = ?"
                    " AND status IN ('resident', 'quarantine') ORDER BY code",
                    (protocol["species_code"],),
                )
            else:
                specimens = store.all(
                    "SELECT * FROM specimens"
                    " WHERE status IN ('resident', 'quarantine') ORDER BY code"
                )
            for specimen in specimens:
                open_task = conn.execute(
                    "SELECT 1 FROM preventive_tasks WHERE protocol_id = ?"
                    " AND specimen_code = ?"
                    " AND status IN ('scheduled', 'deferred')",
                    (protocol["id"], specimen["code"]),
                ).fetchone()
                if open_task:
                    continue
                due = _next_due(store, protocol, specimen)
                if due > horizon:
                    continue
                stamp = now_iso()
                cursor = conn.execute(
                    "INSERT INTO preventive_tasks (protocol_id,"
                    " specimen_code, due_on, status, created_at,"
                    " updated_at) VALUES (?, ?, ?, 'scheduled', ?, ?)",
                    (protocol["id"], specimen["code"], due, stamp, stamp),
                )
                created.append(
                    {
                        "id": int(cursor.lastrowid or 0),
                        "protocol_code": protocol["code"],
                        "specimen_code": specimen["code"],
                        "due_on": due,
                    }
                )
        if created:
            store.audit(
                conn,
                actor,
                "preventive_generate",
                "preventive_protocol",
                protocol_code or "all",
                f"generated {len(created)} tasks to {horizon}",
            )
    return {
        "as_of": day,
        "horizon_on": horizon,
        "created": len(created),
        "tasks": created,
    }


def _decorate(row: Row, day: str) -> Row:
    effective = str(row["defer_until"] or row["due_on"])
    row["effective_due_on"] = effective
    overdue = days_between(effective, day)
    row["days_overdue"] = max(0, overdue)
    grace = int(row["grace_days"])
    if overdue <= 0:
        row["escalation"] = "upcoming"
    elif overdue <= grace:
        row["escalation"] = "due"
    elif row["priority"] == "critical" or overdue > grace + int(row["interval_days"]):
        row["escalation"] = "escalated"
    else:
        row["escalation"] = "overdue"
    row["requires_vet"] = bool(row["requires_vet"])
    return row


def due_tasks(
    store: Store,
    *,
    as_of: str | None = None,
    within_days: int = 0,
    protocol_code: str | None = None,
    specimen_code: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=730)
    clauses = [
        "t.status IN ('scheduled', 'deferred')",
        "p.status = 'active'",
        "COALESCE(t.defer_until, t.due_on) <= ?",
    ]
    params: list[object] = [add_days(day, within_days)]
    if protocol_code is not None:
        clauses.append("p.code = ?")
        params.append(str(_protocol_row(store, protocol_code)["code"]))
    if specimen_code is not None:
        clauses.append("t.specimen_code = ?")
        params.append(str(get_specimen(store, specimen_code)["code"]))
    rows = store.all(
        "SELECT t.*, p.code AS protocol_code, p.name AS protocol_name,"  # noqa: S608
        " p.kind, p.priority, p.grace_days, p.interval_days,"
        " p.requires_vet, sp.species_code, sp.tank_code"
        " FROM preventive_tasks t"
        " JOIN preventive_protocols p ON p.id = t.protocol_id"
        " JOIN specimens sp ON sp.code = t.specimen_code"
        " WHERE " + " AND ".join(clauses),
        tuple(params),
    )
    decorated = [_decorate(row, day) for row in rows]
    rank = {"escalated": 0, "overdue": 1, "due": 2, "upcoming": 3}
    decorated.sort(
        key=lambda r: (
            rank[str(r["escalation"])],
            -int(r["days_overdue"]),
            str(r["protocol_code"]),
            str(r["specimen_code"]),
        )
    )
    return decorated


def complete_task(
    store: Store,
    actor: str,
    task_id: int,
    *,
    on: str | None = None,
    condition: str | None = None,
    weight_kg: float | None = None,
    findings: str = "",
    outcome: str = "",
) -> Row:
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "a completion cannot be dated in the future",
            code="completed_in_future",
        )
    findings = optional_text(findings, "findings", max_len=1000)
    outcome = optional_text(outcome, "outcome", max_len=500)
    if condition is not None:
        condition = validate_choice(condition, health.CONDITIONS, "condition")
    if weight_kg is not None:
        weight_kg = validate_float(
            weight_kg, "weight_kg", minimum=0.0001, maximum=100_000
        )
        if condition is None:
            raise ValidationError(
                "a weight needs a condition so it lands on a health check",
                code="condition_required",
            )
    with store.mutate(actor) as conn:
        task = _task_row(store, task_id)
        if task["status"] not in OPEN_TASK_STATUSES:
            raise ConflictError(
                f"task {task_id} is {task['status']}; only an open task"
                " can be completed",
                code="task_not_open",
            )
        specimen = get_specimen(store, str(task["specimen_code"]))
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " its preventive tasks should be skipped or cancelled",
                code="specimen_not_resident",
            )
        if task["requires_vet"] and condition is None:
            raise ValidationError(
                f"protocol {task['protocol_code']} requires a vet;"
                " completing it needs a recorded --condition from"
                " the examination",
                code="condition_required",
            )
        health_check_id: int | None = None
        if condition is not None:
            last = store.scalar(
                "SELECT MAX(checked_on) FROM health_checks" " WHERE specimen_code = ?",
                (specimen["code"],),
            )
            if last and day < str(last):
                raise ValidationError(
                    f"completion {day} is before the last health check" f" {last}",
                    code="date_before_last",
                )
            cursor = conn.execute(
                "INSERT INTO health_checks (specimen_code, kind,"
                " condition, checked_on, checked_by, weight_kg,"
                " length_cm, findings, next_due_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    specimen["code"],
                    "vet" if task["requires_vet"] else "routine",
                    condition,
                    day,
                    actor,
                    weight_kg,
                    findings or f"preventive {task['kind']} ({task['protocol_code']})",
                    add_days(day, health.NEXT_CHECK_DAYS[condition]),
                    now_iso(),
                ),
            )
            health_check_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE preventive_tasks SET status = 'completed',"
            " completed_on = ?, completed_by = ?, health_check_id = ?,"
            " outcome = ?, updated_at = ? WHERE id = ?",
            (day, actor, health_check_id, outcome, now_iso(), task_id),
        )
        late = days_between(str(task["due_on"]), day)
        store.audit(
            conn,
            actor,
            "preventive_complete",
            "preventive_task",
            str(task_id),
            f"{task['protocol_code']} for {specimen['code']}"
            + (f" ({late}d late)" if late > 0 else " (on time)"),
        )
        protocol = _protocol_row(store, str(task["protocol_code"]))
        next_due = add_days(day, int(protocol["interval_days"]))
    row = _task_row(store, task_id)
    row["next_due_on"] = next_due
    row["days_late"] = max(0, days_between(str(row["due_on"]), day))
    row["requires_vet"] = bool(row["requires_vet"])
    return row


def defer_task(
    store: Store, actor: str, task_id: int, *, until: str, reason: str
) -> Row:
    until = date_or_today(until, "until")
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        task = _task_row(store, task_id)
        if task["status"] not in OPEN_TASK_STATUSES:
            raise ConflictError(
                f"task {task_id} is {task['status']}; only an open task"
                " can be deferred",
                code="task_not_open",
            )
        if int(task["defer_count"]) >= MAX_DEFERS:
            raise ConflictError(
                f"task {task_id} has already been deferred"
                f" {MAX_DEFERS} times; complete it or skip it with a"
                " reason instead of deferring again",
                code="defer_limit",
            )
        effective = str(task["defer_until"] or task["due_on"])
        if until <= effective:
            raise ValidationError(
                f"defer until {until} does not move the task past"
                f" its current due date {effective}",
                code="defer_not_later",
            )
        if days_between(str(task["due_on"]), until) > MAX_DEFER_DAYS:
            raise ValidationError(
                f"a task due {task['due_on']} cannot be deferred past"
                f" {add_days(str(task['due_on']), MAX_DEFER_DAYS)}"
                f" ({MAX_DEFER_DAYS} days); skip it with a reason"
                " if it will not happen this cycle",
                code="defer_too_far",
            )
        conn.execute(
            "UPDATE preventive_tasks SET status = 'deferred',"
            " defer_until = ?, defer_reason = ?,"
            " defer_count = defer_count + 1, updated_at = ? WHERE id = ?",
            (until, reason, now_iso(), task_id),
        )
        store.audit(
            conn,
            actor,
            "preventive_defer",
            "preventive_task",
            str(task_id),
            f"{task['protocol_code']} for {task['specimen_code']}"
            f" to {until}: {reason}",
        )
    return _task_row(store, task_id)


def skip_task(
    store: Store,
    actor: str,
    task_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        task = _task_row(store, task_id)
        if task["status"] not in OPEN_TASK_STATUSES:
            raise ConflictError(
                f"task {task_id} is {task['status']}; only an open task"
                " can be skipped",
                code="task_not_open",
            )
        conn.execute(
            "UPDATE preventive_tasks SET status = 'skipped',"
            " outcome = ?, completed_on = ?, completed_by = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, day, actor, now_iso(), task_id),
        )
        store.audit(
            conn,
            actor,
            "preventive_skip",
            "preventive_task",
            str(task_id),
            f"{task['protocol_code']} for {task['specimen_code']}: {reason}",
        )
        next_due = add_days(str(task["due_on"]), int(task["interval_days"]))
    row = _task_row(store, task_id)
    row["next_due_on"] = next_due
    return row


def specimen_schedule(store: Store, specimen_code: str) -> Row:
    specimen = get_specimen(store, specimen_code)
    protocols = store.all(
        "SELECT * FROM preventive_protocols WHERE status != 'retired'"
        " AND (species_code = ? OR species_code IS NULL) ORDER BY code",
        (specimen["species_code"],),
    )
    entries: list[Row] = []
    for protocol in protocols:
        open_task = store.one(
            "SELECT * FROM preventive_tasks WHERE protocol_id = ?"
            " AND specimen_code = ?"
            " AND status IN ('scheduled', 'deferred')",
            (protocol["id"], specimen["code"]),
        )
        last = store.one(
            "SELECT status, due_on, completed_on FROM preventive_tasks"
            " WHERE protocol_id = ? AND specimen_code = ?"
            " AND status IN ('completed', 'skipped')"
            " ORDER BY COALESCE(completed_on, due_on) DESC, id DESC"
            " LIMIT 1",
            (protocol["id"], specimen["code"]),
        )
        entries.append(
            {
                "protocol_code": protocol["code"],
                "kind": protocol["kind"],
                "priority": protocol["priority"],
                "protocol_status": protocol["status"],
                "last_status": last["status"] if last else None,
                "last_completed_on": last["completed_on"] if last else None,
                "open_task_id": open_task["id"] if open_task else None,
                "next_due_on": (
                    str(open_task["defer_until"] or open_task["due_on"])
                    if open_task
                    else _next_due(store, protocol, specimen)
                ),
            }
        )
    return {
        "specimen_code": specimen["code"],
        "species_code": specimen["species_code"],
        "status": specimen["status"],
        "protocols": entries,
    }


def calendar(store: Store, *, from_on: str | None = None, days: int = 30) -> list[Row]:
    start = date_or_today(from_on, "from_on")
    days = validate_int(days, "days", minimum=1, maximum=730)
    rows = store.all(
        "SELECT t.*, p.code AS protocol_code, p.kind, p.priority,"
        " p.grace_days, p.interval_days, p.requires_vet,"
        " sp.species_code, sp.tank_code"
        " FROM preventive_tasks t"
        " JOIN preventive_protocols p ON p.id = t.protocol_id"
        " JOIN specimens sp ON sp.code = t.specimen_code"
        " WHERE t.status IN ('scheduled', 'deferred')"
        " AND p.status = 'active'"
        " AND COALESCE(t.defer_until, t.due_on) BETWEEN ? AND ?"
        " ORDER BY COALESCE(t.defer_until, t.due_on), p.code,"
        " t.specimen_code",
        (start, add_days(start, days)),
    )
    return [_decorate(row, start) for row in rows]


def preventive_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    protocols = list_protocols(store)
    per_protocol: list[Row] = []
    total_completed = total_on_time = 0
    for protocol in protocols:
        stats = (
            store.one(
                "SELECT"
                " COALESCE(SUM(t.status = 'completed'), 0) AS completed,"
                " COALESCE(SUM(t.status = 'completed'"
                "   AND t.completed_on <= date(t.due_on,"
                "     '+' || p.grace_days || ' days')), 0) AS on_time,"
                " COALESCE(SUM(t.status = 'skipped'), 0) AS skipped,"
                " COALESCE(SUM(t.status IN ('scheduled', 'deferred')"
                "   AND COALESCE(t.defer_until, t.due_on) < ?), 0)"
                "   AS open_overdue"
                " FROM preventive_tasks t"
                " JOIN preventive_protocols p ON p.id = t.protocol_id"
                " WHERE t.protocol_id = ?",
                (day, protocol["id"]),
            )
            or {}
        )
        completed = int(stats.get("completed") or 0)
        on_time = int(stats.get("on_time") or 0)
        total_completed += completed
        total_on_time += on_time
        per_protocol.append(
            {
                "protocol_code": protocol["code"],
                "status": protocol["status"],
                "completed": completed,
                "on_time": on_time,
                "late": completed - on_time,
                "skipped": int(stats.get("skipped") or 0),
                "open_overdue": int(stats.get("open_overdue") or 0),
                "compliance_percent": (
                    percent(on_time, completed) if completed else None
                ),
            }
        )
    due = due_tasks(store, as_of=day)
    return {
        "as_of": day,
        "protocols": len(protocols),
        "active_protocols": sum(1 for p in protocols if p["status"] == "active"),
        "completed": total_completed,
        "compliance_percent": (
            percent(total_on_time, total_completed) if total_completed else None
        ),
        "due_now": len(due),
        "escalated": sum(1 for t in due if t["escalation"] == "escalated"),
        "per_protocol": per_protocol,
    }
