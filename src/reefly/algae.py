"""Algal bloom and nuisance-organism response.

Green water, hair algae, cyanobacteria and dinoflagellates are not
housekeeping embarrassments; they are water-quality signals with a
livestock risk attached, and the response has to be sequenced so the
cure does not kill what the bloom was merely shading. An outbreak is
detected on a tank, classified, treated in steps, monitored, and
only then resolved:

* **Severity is computed, not asserted.** Each nuisance kind carries
  a risk weight (dinoflagellates and cyanobacteria can be toxic;
  diatoms are mostly cosmetic), and severity follows from coverage
  times that weight. The keeper reports what they see; the module
  says how bad it is.
* **One open outbreak per tank and kind.** A second report of the
  same nuisance on the same tank is a reassessment of the open
  outbreak, not a new incident that resets the clock.
* **Treatment steps have livestock-safety gates.** Manual removal,
  water changes, blackouts, nutrient reduction, grazers, UV and
  phosphate media are keeper work. A chemical treatment must name
  the chemical, be approved by a senior keeper or manager, and is
  refused while quarantine animals are resident in the tank.
  Blackouts are capped: photosynthetic residents set the limit, so
  a blackout over three days needs the same senior approval.
* **Coverage is re-measured, and growth escalates.** Reassessments
  update current coverage; coverage that grows past its detection
  level while treating flags the outbreak escalated.
* **Resolution is earned.** An outbreak moves to monitoring when
  coverage falls to ten percent or less, and resolves only after a
  week of monitoring with a final coverage of five percent or less
  and at least one completed treatment step. A recurrence of the
  same kind on the same tank inside sixty days links to the
  resolved outbreak, so repeat offenders are visible in the report.
"""

from __future__ import annotations

from reefly import keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_float,
    validate_int,
    validate_text,
)

#: nuisance kind -> risk weight applied to coverage for severity.
KINDS: dict[str, float] = {
    "green-water": 1.0,
    "hair-algae": 1.2,
    "cyanobacteria": 1.8,
    "dinoflagellates": 2.0,
    "diatoms": 0.6,
    "bubble-algae": 0.8,
}
STATUSES = ("open", "treating", "monitoring", "resolved")
SEVERITIES = ("low", "moderate", "high", "critical")
ACTION_KINDS = (
    "manual-removal",
    "water-change",
    "blackout",
    "nutrient-reduction",
    "grazer-introduction",
    "uv",
    "phosphate-media",
    "chemical",
)
ACTION_STATUSES = ("planned", "done", "skipped")
APPROVER_ROLES = ("senior-keeper", "manager", "vet-tech")
#: Coverage at or below which an outbreak may enter monitoring.
MONITORING_COVERAGE = 10.0
#: Coverage at or below which a monitored outbreak may resolve.
RESOLVED_COVERAGE = 5.0
#: Days of monitoring before resolution.
MONITORING_DAYS = 7
#: Window in which a repeat counts as a recurrence.
RECURRENCE_DAYS = 60
#: Blackout length a keeper may order without senior approval.
BLACKOUT_FREE_DAYS = 3


def severity_for(kind: str, coverage_percent: float) -> str:
    score = coverage_percent * KINDS[kind]
    if score >= 80:
        return "critical"
    if score >= 45:
        return "high"
    if score >= 20:
        return "moderate"
    return "low"


def _outbreak_row(store: Store, outbreak_id: int) -> Row:
    outbreak_id = validate_int(outbreak_id, "outbreak_id", minimum=1)
    row = store.one(
        "SELECT o.*, t.salinity_class, t.status AS tank_status"
        " FROM algae_outbreaks o JOIN tanks t ON t.code = o.tank_code"
        " WHERE o.id = ?",
        (outbreak_id,),
    )
    if row is None:
        raise NotFoundError(
            f"algae outbreak {outbreak_id} does not exist",
            code="outbreak_not_found",
        )
    return row


def _decorate(row: Row) -> Row:
    row = dict(row)
    row["escalated"] = bool(row["escalated"])
    row["severity"] = severity_for(
        str(row["kind"]), float(row["current_coverage_percent"])
    )
    row["is_recurrence"] = row["previous_id"] is not None
    return row


def get_outbreak(store: Store, outbreak_id: int) -> Row:
    return _decorate(_outbreak_row(store, outbreak_id))


def detect_outbreak(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    kind: str,
    coverage_percent: float,
    detected_on: str | None = None,
    suspected_cause: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, tuple(KINDS), "kind")
    coverage = validate_float(
        coverage_percent, "coverage_percent", minimum=0.1, maximum=100
    )
    day = date_or_today(detected_on, "detected_on")
    if day > today_iso():
        raise ValidationError(
            "an outbreak cannot be detected in the future",
            code="detected_in_future",
        )
    suspected_cause = optional_text(suspected_cause, "suspected_cause")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned; there is no"
                " water left to bloom",
                code="tank_decommissioned",
            )
        open_row = conn.execute(
            "SELECT id, status FROM algae_outbreaks WHERE tank_code = ?"
            " AND kind = ? AND status != 'resolved' ORDER BY id LIMIT 1",
            (tank["code"], kind),
        ).fetchone()
        if open_row:
            raise ConflictError(
                f"{tank['code']} already has open {kind} outbreak"
                f" {open_row[0]} ({open_row[1]}); reassess it instead"
                " of opening a second incident",
                code="outbreak_already_open",
            )
        previous = conn.execute(
            "SELECT id, resolved_on FROM algae_outbreaks"
            " WHERE tank_code = ? AND kind = ? AND status = 'resolved'"
            " ORDER BY resolved_on DESC LIMIT 1",
            (tank["code"], kind),
        ).fetchone()
        previous_id = None
        if previous and days_between(str(previous[1]), day) <= RECURRENCE_DAYS:
            previous_id = int(previous[0])
        cursor = conn.execute(
            "INSERT INTO algae_outbreaks (tank_code, kind,"
            " detected_on, detected_by, initial_coverage_percent,"
            " current_coverage_percent, initial_severity, status,"
            " suspected_cause, previous_id, last_assessed_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                kind,
                day,
                actor,
                coverage,
                coverage,
                severity_for(kind, coverage),
                suspected_cause,
                previous_id,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        outbreak_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "algae_detect",
            "algae_outbreak",
            str(outbreak_id),
            f"{kind} on {tank['code']} at {coverage:g}% coverage"
            f" ({severity_for(kind, coverage)})"
            + (f", recurrence of {previous_id}" if previous_id else ""),
        )
    return get_outbreak(store, outbreak_id)


def list_outbreaks(
    store: Store,
    *,
    tank_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("o.tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if kind is not None:
        clauses.append("o.kind = ?")
        params.append(validate_choice(kind, tuple(KINDS), "kind"))
    if status is not None:
        clauses.append("o.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    sql = (
        "SELECT o.*, t.salinity_class, t.status AS tank_status"
        " FROM algae_outbreaks o JOIN tanks t ON t.code = o.tank_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY o.detected_on, o.id"
    return [_decorate(row) for row in store.all(sql, tuple(params))]


def _require_approver(store: Store, approver: str | None, what: str) -> str:
    if not approver:
        raise ValidationError(
            f"{what} needs a named approver (senior-keeper, manager" " or vet-tech)",
            code="approver_required",
        )
    keeper = keepers.require_active_keeper(store, approver, what)
    if keeper["role"] not in APPROVER_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; {what}"
            " needs a senior-keeper, manager or vet-tech",
            code="approver_not_senior",
        )
    return str(keeper["code"])


def plan_action(
    store: Store,
    actor: str,
    outbreak_id: int,
    *,
    kind: str,
    planned_on: str | None = None,
    chemical: str = "",
    blackout_days: int | None = None,
    approver: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, ACTION_KINDS, "kind")
    day = date_or_today(planned_on, "planned_on")
    chemical = optional_text(chemical, "chemical", max_len=120)
    notes = optional_text(notes, "notes")
    if kind == "chemical" and not chemical:
        raise ValidationError(
            "a chemical treatment must name the chemical",
            code="chemical_required",
        )
    if kind != "chemical" and chemical:
        raise ValidationError(
            f"a {kind} step does not dose a chemical; record it as a"
            " chemical step so the safety gates apply",
            code="chemical_not_allowed",
        )
    if kind == "blackout":
        if blackout_days is None:
            raise ValidationError(
                "a blackout step states its length in days",
                code="blackout_days_required",
            )
        blackout_days = validate_int(
            blackout_days, "blackout_days", minimum=1, maximum=14
        )
    elif blackout_days is not None:
        raise ValidationError(
            "blackout_days belongs to a blackout step",
            code="blackout_days_not_allowed",
        )
    with store.mutate(actor) as conn:
        outbreak = _outbreak_row(store, outbreak_id)
        if outbreak["status"] == "resolved":
            raise ConflictError(
                f"outbreak {outbreak_id} is resolved; a new bloom is"
                " a new detection",
                code="outbreak_resolved",
            )
        approved_by = ""
        if kind == "chemical":
            approved_by = _require_approver(
                store, approver, "approve a chemical algae treatment"
            )
            quarantine = conn.execute(
                "SELECT COUNT(*) FROM specimens WHERE tank_code = ?"
                " AND status = 'quarantine'",
                (outbreak["tank_code"],),
            ).fetchone()[0]
            if quarantine:
                raise ConflictError(
                    f"{outbreak['tank_code']} holds {quarantine}"
                    " quarantine specimen(s); chemical algae treatment"
                    " waits until they clear",
                    code="quarantine_residents",
                )
        if kind == "blackout" and int(blackout_days or 0) > BLACKOUT_FREE_DAYS:
            approved_by = _require_approver(store, approver, "approve a long blackout")
        cursor = conn.execute(
            "INSERT INTO algae_actions (outbreak_id, kind, status,"
            " planned_on, chemical, blackout_days, approved_by,"
            " planned_by, notes, created_at, updated_at)"
            " VALUES (?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                outbreak_id,
                kind,
                day,
                chemical,
                blackout_days,
                approved_by,
                actor,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        if outbreak["status"] == "open":
            conn.execute(
                "UPDATE algae_outbreaks SET status = 'treating',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), outbreak_id),
            )
        store.audit(
            conn,
            actor,
            "algae_action_plan",
            "algae_outbreak",
            str(outbreak_id),
            f"{kind} planned for {outbreak['kind']} on" f" {outbreak['tank_code']}",
        )
    return _action_row(store, action_id)


def _action_row(store: Store, action_id: int) -> Row:
    action_id = validate_int(action_id, "action_id", minimum=1)
    row = store.one(
        "SELECT a.*, o.tank_code, o.kind AS outbreak_kind"
        " FROM algae_actions a"
        " JOIN algae_outbreaks o ON o.id = a.outbreak_id"
        " WHERE a.id = ?",
        (action_id,),
    )
    if row is None:
        raise NotFoundError(
            f"algae action {action_id} does not exist",
            code="action_not_found",
        )
    return row


def list_actions(store: Store, outbreak_id: int) -> list[Row]:
    _outbreak_row(store, outbreak_id)
    return store.all(
        "SELECT * FROM algae_actions WHERE outbreak_id = ?" " ORDER BY planned_on, id",
        (outbreak_id,),
    )


def complete_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        action = _action_row(store, action_id)
        if action["status"] != "planned":
            raise ConflictError(
                f"action {action_id} is {action['status']}; only a"
                " planned step completes",
                code="action_not_planned",
            )
        if day < str(action["planned_on"]):
            raise ValidationError(
                f"completed {day} before it was planned" f" {action['planned_on']}",
                code="completed_before_planned",
            )
        conn.execute(
            "UPDATE algae_actions SET status = 'done', done_on = ?,"
            " done_by = ?, notes = CASE WHEN ? != '' THEN ?"
            " ELSE notes END, updated_at = ? WHERE id = ?",
            (day, actor, notes, notes, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "algae_action_done",
            "algae_outbreak",
            str(action["outbreak_id"]),
            f"{action['kind']} done on {action['tank_code']}",
        )
    return _action_row(store, action_id)


def skip_action(store: Store, actor: str, action_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        action = _action_row(store, action_id)
        if action["status"] != "planned":
            raise ConflictError(
                f"action {action_id} is {action['status']}; only a"
                " planned step is skipped",
                code="action_not_planned",
            )
        conn.execute(
            "UPDATE algae_actions SET status = 'skipped',"
            " skip_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "algae_action_skip",
            "algae_outbreak",
            str(action["outbreak_id"]),
            f"{action['kind']} skipped: {reason}",
        )
    return _action_row(store, action_id)


def reassess(
    store: Store,
    actor: str,
    outbreak_id: int,
    *,
    coverage_percent: float,
    on: str | None = None,
    notes: str = "",
) -> Row:
    coverage = validate_float(
        coverage_percent, "coverage_percent", minimum=0, maximum=100
    )
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "a reassessment cannot be dated in the future",
            code="assessed_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        outbreak = _outbreak_row(store, outbreak_id)
        if outbreak["status"] == "resolved":
            raise ConflictError(
                f"outbreak {outbreak_id} is resolved",
                code="outbreak_resolved",
            )
        if day < str(outbreak["last_assessed_on"]):
            raise ValidationError(
                f"assessed {day} before the last assessment"
                f" {outbreak['last_assessed_on']}",
                code="assessed_out_of_order",
            )
        escalated = bool(outbreak["escalated"]) or (
            coverage > float(outbreak["initial_coverage_percent"])
            and outbreak["status"] in ("treating", "monitoring")
        )
        status = str(outbreak["status"])
        monitoring_since = outbreak["monitoring_since"]
        if coverage <= MONITORING_COVERAGE and status in ("open", "treating"):
            status = "monitoring"
            monitoring_since = day
        elif coverage > MONITORING_COVERAGE and status == "monitoring":
            # The bloom came back during monitoring; treat again and
            # restart the monitoring clock from the next clear read.
            status = "treating"
            monitoring_since = None
            escalated = True
        conn.execute(
            "UPDATE algae_outbreaks SET current_coverage_percent = ?,"
            " last_assessed_on = ?, status = ?, monitoring_since = ?,"
            " escalated = ?, updated_at = ? WHERE id = ?",
            (
                coverage,
                day,
                status,
                monitoring_since,
                1 if escalated else 0,
                now_iso(),
                outbreak_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "algae_reassess",
            "algae_outbreak",
            str(outbreak_id),
            f"{outbreak['kind']} on {outbreak['tank_code']} now"
            f" {coverage:g}% ({status})" + (f"; {notes}" if notes else ""),
        )
    return get_outbreak(store, outbreak_id)


def resolve_outbreak(
    store: Store,
    actor: str,
    outbreak_id: int,
    *,
    on: str | None = None,
    resolution: str = "",
) -> Row:
    day = date_or_today(on, "on")
    resolution = optional_text(resolution, "resolution")
    with store.mutate(actor) as conn:
        outbreak = _outbreak_row(store, outbreak_id)
        if outbreak["status"] != "monitoring":
            raise ConflictError(
                f"outbreak {outbreak_id} is {outbreak['status']};"
                " resolution follows a monitoring period at low"
                " coverage",
                code="outbreak_not_monitoring",
            )
        if float(outbreak["current_coverage_percent"]) > RESOLVED_COVERAGE:
            raise ConflictError(
                f"coverage is"
                f" {outbreak['current_coverage_percent']:g}%, above"
                f" the {RESOLVED_COVERAGE:g}% resolution line",
                code="coverage_too_high",
            )
        since = str(outbreak["monitoring_since"])
        if days_between(since, day) < MONITORING_DAYS:
            raise ConflictError(
                f"monitoring began {since}; resolution waits"
                f" {MONITORING_DAYS} clear days, until"
                f" {add_days(since, MONITORING_DAYS)}",
                code="monitoring_too_short",
            )
        done = int(
            conn.execute(
                "SELECT COUNT(*) FROM algae_actions"
                " WHERE outbreak_id = ? AND status = 'done'",
                (outbreak_id,),
            ).fetchone()[0]
        )
        if done == 0:
            raise ConflictError(
                "no treatment step was completed; a bloom that faded"
                " untreated is recorded by completing the step that"
                " actually happened",
                code="no_treatment_done",
            )
        conn.execute(
            "UPDATE algae_outbreaks SET status = 'resolved',"
            " resolved_on = ?, resolution = ?, updated_at = ?"
            " WHERE id = ?",
            (day, resolution, now_iso(), outbreak_id),
        )
        store.audit(
            conn,
            actor,
            "algae_resolve",
            "algae_outbreak",
            str(outbreak_id),
            f"{outbreak['kind']} on {outbreak['tank_code']} resolved"
            f" after {days_between(str(outbreak['detected_on']), day)}"
            " days",
        )
    return get_outbreak(store, outbreak_id)


def algae_due(store: Store, *, as_of: str | None = None) -> Row:
    """Untreated severe outbreaks, stale reads, ready resolutions."""
    day = date_or_today(as_of, "as_of")
    active = [o for o in list_outbreaks(store) if o["status"] != "resolved"]
    untreated = []
    stale = []
    ready = []
    for outbreak in active:
        actions = list_actions(store, int(outbreak["id"]))
        if (
            outbreak["status"] == "open"
            and outbreak["severity"] in ("high", "critical")
            and days_between(str(outbreak["detected_on"]), day) >= 2
        ):
            untreated.append(outbreak)
        if days_between(str(outbreak["last_assessed_on"]), day) > 7:
            stale.append(outbreak)
        if (
            outbreak["status"] == "monitoring"
            and outbreak["monitoring_since"]
            and days_between(str(outbreak["monitoring_since"]), day) >= MONITORING_DAYS
            and float(outbreak["current_coverage_percent"]) <= RESOLVED_COVERAGE
            and any(a["status"] == "done" for a in actions)
        ):
            ready.append(outbreak)
    return {
        "as_of": day,
        "untreated_severe": untreated,
        "stale_assessments": stale,
        "ready_to_resolve": ready,
        "escalated": [o for o in active if o["escalated"]],
    }


def algae_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    totals = (
        store.one(
            "SELECT COUNT(*) AS outbreaks,"
            " COALESCE(SUM(status = 'resolved'), 0) AS resolved,"
            " COALESCE(SUM(status != 'resolved'), 0) AS active,"
            " COALESCE(SUM(previous_id IS NOT NULL), 0) AS recurrences,"
            " COALESCE(SUM(escalated), 0) AS escalated"
            " FROM algae_outbreaks"
        )
        or {}
    )
    by_kind = store.all(
        "SELECT kind, COUNT(*) AS outbreaks,"
        " COALESCE(SUM(status != 'resolved'), 0) AS active,"
        " COALESCE(SUM(previous_id IS NOT NULL), 0) AS recurrences"
        " FROM algae_outbreaks GROUP BY kind ORDER BY kind"
    )
    durations = [
        days_between(str(r["detected_on"]), str(r["resolved_on"]))
        for r in store.all(
            "SELECT detected_on, resolved_on FROM algae_outbreaks"
            " WHERE status = 'resolved'"
        )
    ]
    outbreaks = int(totals.get("outbreaks") or 0)
    recurrences = int(totals.get("recurrences") or 0)
    due = algae_due(store, as_of=day)
    return {
        "as_of": day,
        "outbreaks": outbreaks,
        "active": int(totals.get("active") or 0),
        "resolved": int(totals.get("resolved") or 0),
        "recurrences": recurrences,
        "recurrence_percent": (percent(recurrences, outbreaks) if outbreaks else None),
        "escalated": int(totals.get("escalated") or 0),
        "avg_days_to_resolve": (
            round(sum(durations) / len(durations), 1) if durations else None
        ),
        "by_kind": by_kind,
        "untreated_severe": len(due["untreated_severe"]),
        "stale_assessments": len(due["stale_assessments"]),
        "ready_to_resolve": len(due["ready_to_resolve"]),
    }
