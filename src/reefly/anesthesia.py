"""Anesthesia and sedation events for handling and procedures.

Sedating an animal is a procedure with a dose, a fast, a witness and
a recovery -- not a note on a health check. This module runs the
event as a state machine ``planned -> approved -> in-progress ->
recovering -> completed`` (``cancelled`` from the first two states)
with the gates that make it safe:

* **Dose is computed, and bounded by agent.** Immersion agents
  (MS-222, clove oil, benzocaine) are dosed as a bath concentration
  in mg/L times the bath volume; injectables (alfaxalone, ketamine)
  as mg/kg times body weight. Each agent carries a plausible band
  for its route, and a plan outside the band is refused rather than
  recorded -- a decimal-place error should fail here, not in the
  tank. Injection plans need a current weight: given explicitly or
  taken from a health check inside ninety days.
* **Fasting is a gate, not a hope.** A plan states the required fast
  and the hours actually fasted; induction refuses an under-fasted
  animal unless the event is an emergency with a written reason and
  a vet-role approver.
* **Approval is a second pair of eyes.** Only an active keeper with
  the vet-tech or manager role may approve, and never the planner
  themselves.
* **Vitals are a timeline.** Readings carry elapsed minutes that
  must increase, heart and opercular rates, and a reflex score.
  A heart rate fallen more than forty percent from the first
  (baseline) reading, or a reflex score of zero after induction,
  opens an adverse event that must be reviewed in writing before
  the event can complete.
* **Recovery is scored.** Completion needs at least two vitals
  readings, a final reflex score showing the animal is responsive
  again, and a recovery score; a poor score needs an extended
  observation note. A specimen may not be sedated again inside a
  week of a completed event unless it is an emergency.
"""

from __future__ import annotations

from reefly import keepers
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
    validate_float,
    validate_int,
    validate_text,
)

#: agent -> (route, low, high) where the band is mg/L for immersion
#: and mg/kg for injection.
AGENTS: dict[str, tuple[str, float, float]] = {
    "ms-222": ("immersion", 50.0, 200.0),
    "clove-oil": ("immersion", 20.0, 100.0),
    "benzocaine": ("immersion", 25.0, 100.0),
    "alfaxalone": ("injection", 1.0, 10.0),
    "ketamine": ("injection", 5.0, 30.0),
}
PURPOSES = (
    "health-check",
    "surgery",
    "transport",
    "tagging",
    "imaging",
    "emergency",
)
STATUSES = (
    "planned",
    "approved",
    "in-progress",
    "recovering",
    "completed",
    "cancelled",
)
APPROVER_ROLES = ("vet-tech", "manager")
#: A weight older than this cannot dose an injection.
WEIGHT_FRESH_DAYS = 90
#: Minimum gap between completed sedations of one animal.
COOLDOWN_DAYS = 7
#: Heart-rate fall from baseline that opens an adverse event.
ADVERSE_HR_DROP = 0.40


def _event_row(store: Store, event_id: int) -> Row:
    event_id = validate_int(event_id, "event_id", minimum=1)
    row = store.one(
        "SELECT e.*, sp.species_code, sp.status AS specimen_status"
        " FROM anesthesia_events e"
        " JOIN specimens sp ON sp.code = e.specimen_code"
        " WHERE e.id = ?",
        (event_id,),
    )
    if row is None:
        raise NotFoundError(
            f"anesthesia event {event_id} does not exist",
            code="anesthesia_not_found",
        )
    return row


def _decorate(row: Row) -> Row:
    row = dict(row)
    row["emergency"] = bool(row["emergency"])
    row["adverse_open"] = bool(row["adverse_open"])
    row["fasting_met"] = float(row["fasted_hours"]) >= float(row["required_fast_hours"])
    return row


def get_event(store: Store, event_id: int) -> Row:
    return _decorate(_event_row(store, event_id))


def _current_weight(
    store: Store, specimen_code: str, given: float | None, on: str
) -> float:
    if given is not None:
        return validate_float(given, "weight_kg", minimum=0.001, maximum=5000)
    row = store.one(
        "SELECT weight_kg, checked_on FROM health_checks"
        " WHERE specimen_code = ? AND weight_kg IS NOT NULL"
        " AND checked_on <= ? ORDER BY checked_on DESC, id DESC LIMIT 1",
        (specimen_code, on),
    )
    if row is None:
        raise ValidationError(
            "an injection dose needs a body weight: pass weight_kg or"
            " record a health check with a weight first",
            code="weight_required",
        )
    if days_between(str(row["checked_on"]), on) > WEIGHT_FRESH_DAYS:
        raise ValidationError(
            f"the latest weight for {specimen_code} is from"
            f" {row['checked_on']}, over {WEIGHT_FRESH_DAYS} days old;"
            " weigh the animal before dosing by weight",
            code="weight_stale",
        )
    return float(row["weight_kg"])


def plan_event(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    agent: str,
    dose_rate: float,
    purpose: str,
    planned_on: str | None = None,
    bath_litres: float | None = None,
    weight_kg: float | None = None,
    required_fast_hours: float = 24.0,
    fasted_hours: float = 0.0,
    emergency: bool = False,
    emergency_reason: str = "",
    health_check_id: int | None = None,
    notes: str = "",
) -> Row:
    agent = validate_choice(agent, tuple(AGENTS), "agent")
    purpose = validate_choice(purpose, PURPOSES, "purpose")
    route, low, high = AGENTS[agent]
    dose_rate = validate_float(dose_rate, "dose_rate", minimum=0.001)
    if not low <= dose_rate <= high:
        unit = "mg/L" if route == "immersion" else "mg/kg"
        raise ValidationError(
            f"{agent} is dosed {low:g}-{high:g} {unit} by {route};"
            f" {dose_rate:g} {unit} is outside the band -- check the"
            " decimal place",
            code="dose_out_of_band",
        )
    day = date_or_today(planned_on, "planned_on")
    required_fast_hours = validate_float(
        required_fast_hours, "required_fast_hours", minimum=0, maximum=168
    )
    fasted_hours = validate_float(fasted_hours, "fasted_hours", minimum=0, maximum=336)
    emergency_reason = optional_text(emergency_reason, "emergency_reason")
    if emergency and not emergency_reason:
        raise ValidationError(
            "an emergency sedation needs a written reason",
            code="emergency_reason_required",
        )
    if purpose == "emergency" and not emergency:
        raise ValidationError(
            "purpose 'emergency' must be flagged emergency so the"
            " fasting and cooldown gates know",
            code="emergency_flag_required",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " only animals in the building are sedated",
                code="specimen_not_present",
            )
        if int(specimen["quantity"]) != 1:
            raise ValidationError(
                f"{specimen['code']} is a group of"
                f" {specimen['quantity']}; sedation is planned per"
                " individual animal",
                code="anesthesia_needs_individual",
            )
        if health_check_id is not None:
            check = conn.execute(
                "SELECT specimen_code FROM health_checks WHERE id = ?",
                (validate_int(health_check_id, "health_check_id", minimum=1),),
            ).fetchone()
            if check is None:
                raise NotFoundError(
                    f"health check {health_check_id} does not exist",
                    code="health_check_not_found",
                )
            if check[0] != specimen["code"]:
                raise ValidationError(
                    f"health check {health_check_id} belongs to"
                    f" {check[0]}, not {specimen['code']}",
                    code="health_check_mismatch",
                )
        open_event = conn.execute(
            "SELECT id, status FROM anesthesia_events"
            " WHERE specimen_code = ? AND status IN"
            " ('planned', 'approved', 'in-progress', 'recovering')"
            " ORDER BY id LIMIT 1",
            (specimen["code"],),
        ).fetchone()
        if open_event:
            raise ConflictError(
                f"{specimen['code']} already has anesthesia event"
                f" {open_event[0]} ({open_event[1]}); finish or cancel"
                " it before planning another",
                code="anesthesia_already_open",
            )
        if not emergency:
            recent = conn.execute(
                "SELECT id, completed_on FROM anesthesia_events"
                " WHERE specimen_code = ? AND status = 'completed'"
                " ORDER BY completed_on DESC LIMIT 1",
                (specimen["code"],),
            ).fetchone()
            if recent and days_between(str(recent[1]), day) < COOLDOWN_DAYS:
                raise ConflictError(
                    f"{specimen['code']} was sedated on {recent[1]}"
                    f" (event {recent[0]}); the {COOLDOWN_DAYS}-day"
                    " cooldown runs to"
                    f" {add_days(str(recent[1]), COOLDOWN_DAYS)} unless"
                    " this is an emergency",
                    code="anesthesia_cooldown",
                )
        weight: float | None = None
        bath: float | None = None
        if route == "immersion":
            if bath_litres is None:
                raise ValidationError(
                    "an immersion dose needs the bath volume in litres",
                    code="bath_volume_required",
                )
            bath = validate_float(bath_litres, "bath_litres", minimum=0.1)
            total_dose_mg = round(dose_rate * bath, 3)
            if weight_kg is not None:
                weight = validate_float(weight_kg, "weight_kg", minimum=0.001)
        else:
            weight = _current_weight(store, str(specimen["code"]), weight_kg, day)
            total_dose_mg = round(dose_rate * weight, 3)
        cursor = conn.execute(
            "INSERT INTO anesthesia_events (specimen_code, agent, route,"
            " dose_rate, bath_litres, weight_kg, total_dose_mg, purpose,"
            " planned_on, required_fast_hours, fasted_hours, emergency,"
            " emergency_reason, health_check_id, status, planned_by,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'planned', ?, ?, ?, ?)",
            (
                specimen["code"],
                agent,
                route,
                dose_rate,
                bath,
                weight,
                total_dose_mg,
                purpose,
                day,
                required_fast_hours,
                fasted_hours,
                1 if emergency else 0,
                emergency_reason,
                health_check_id,
                actor,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "anesthesia_plan",
            "anesthesia_event",
            str(event_id),
            f"{agent} {total_dose_mg:g} mg for {specimen['code']}" f" ({purpose})",
        )
    return get_event(store, event_id)


def list_events(
    store: Store,
    *,
    specimen_code: str | None = None,
    status: str | None = None,
    agent: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if specimen_code is not None:
        clauses.append("e.specimen_code = ?")
        params.append(str(get_specimen(store, specimen_code)["code"]))
    if status is not None:
        clauses.append("e.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if agent is not None:
        clauses.append("e.agent = ?")
        params.append(validate_choice(agent, tuple(AGENTS), "agent"))
    sql = (
        "SELECT e.*, sp.species_code, sp.status AS specimen_status"
        " FROM anesthesia_events e"
        " JOIN specimens sp ON sp.code = e.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY e.planned_on, e.id"
    return [_decorate(row) for row in store.all(sql, tuple(params))]


def approve_event(store: Store, actor: str, event_id: int, *, approver: str) -> Row:
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] != "planned":
            raise ConflictError(
                f"event {event_id} is {event['status']}; only a planned"
                " event is approved",
                code="anesthesia_not_planned",
            )
        keeper = keepers.require_active_keeper(
            store, approver, "approve an anesthesia event"
        )
        if keeper["role"] not in APPROVER_ROLES:
            raise ConflictError(
                f"keeper {keeper['code']} is a {keeper['role']};"
                " anesthesia approval needs a vet-tech or manager",
                code="approver_not_vet",
            )
        if keeper["code"] == str(event["planned_by"]).upper():
            raise ConflictError(
                "the planner cannot approve their own sedation plan;"
                " a second pair of eyes is the point",
                code="approver_is_planner",
            )
        conn.execute(
            "UPDATE anesthesia_events SET status = 'approved',"
            " approved_by = ?, approved_on = ?, updated_at = ?"
            " WHERE id = ?",
            (keeper["code"], today_iso(), now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_approve",
            "anesthesia_event",
            str(event_id),
            f"approved by {keeper['code']} ({keeper['role']})",
        )
    return get_event(store, event_id)


def start_event(
    store: Store,
    actor: str,
    event_id: int,
    *,
    on: str | None = None,
    fasted_hours: float | None = None,
) -> Row:
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "induction cannot be dated in the future",
            code="started_in_future",
        )
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] != "approved":
            raise ConflictError(
                f"event {event_id} is {event['status']}; only an"
                " approved event is induced",
                code="anesthesia_not_approved",
            )
        fasted = float(event["fasted_hours"])
        if fasted_hours is not None:
            fasted = validate_float(fasted_hours, "fasted_hours", minimum=0)
        if fasted < float(event["required_fast_hours"]) and not event["emergency"]:
            raise ConflictError(
                f"{event['specimen_code']} has fasted {fasted:g}h of"
                f" the required {event['required_fast_hours']:g}h;"
                " induction waits for the fast or an emergency reason",
                code="fasting_not_met",
            )
        conn.execute(
            "UPDATE anesthesia_events SET status = 'in-progress',"
            " started_on = ?, fasted_hours = ?, updated_at = ?"
            " WHERE id = ?",
            (day, fasted, now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_start",
            "anesthesia_event",
            str(event_id),
            f"induced {event['specimen_code']} with {event['agent']}"
            f" after {fasted:g}h fast",
        )
    return get_event(store, event_id)


def record_vitals(
    store: Store,
    actor: str,
    event_id: int,
    *,
    elapsed_minutes: int,
    heart_rate_bpm: float | None = None,
    opercular_rate: float | None = None,
    reflex_score: int | None = None,
    notes: str = "",
) -> Row:
    elapsed = validate_int(elapsed_minutes, "elapsed_minutes", minimum=0)
    if heart_rate_bpm is not None:
        heart_rate_bpm = validate_float(
            heart_rate_bpm, "heart_rate_bpm", minimum=1, maximum=400
        )
    if opercular_rate is not None:
        opercular_rate = validate_float(
            opercular_rate, "opercular_rate", minimum=0, maximum=300
        )
    if reflex_score is not None:
        reflex_score = validate_int(reflex_score, "reflex_score", minimum=0, maximum=3)
    if heart_rate_bpm is None and opercular_rate is None and reflex_score is None:
        raise ValidationError(
            "a vitals reading must measure something",
            code="vitals_empty",
        )
    notes = optional_text(notes, "notes")
    adverse_reason = ""
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] not in ("in-progress", "recovering"):
            raise ConflictError(
                f"event {event_id} is {event['status']}; vitals belong"
                " to an induced animal",
                code="anesthesia_not_in_progress",
            )
        previous = conn.execute(
            "SELECT elapsed_minutes, heart_rate_bpm FROM"
            " anesthesia_vitals WHERE event_id = ?"
            " ORDER BY elapsed_minutes DESC, id DESC LIMIT 1",
            (event_id,),
        ).fetchone()
        if previous and elapsed <= int(previous[0]):
            raise ValidationError(
                f"elapsed {elapsed} min does not follow the previous"
                f" reading at {previous[0]} min; the timeline only"
                " moves forward",
                code="vitals_out_of_order",
            )
        baseline = conn.execute(
            "SELECT heart_rate_bpm FROM anesthesia_vitals"
            " WHERE event_id = ? AND heart_rate_bpm IS NOT NULL"
            " ORDER BY elapsed_minutes, id LIMIT 1",
            (event_id,),
        ).fetchone()
        if (
            baseline
            and heart_rate_bpm is not None
            and heart_rate_bpm < float(baseline[0]) * (1 - ADVERSE_HR_DROP)
        ):
            adverse_reason = (
                f"heart rate {heart_rate_bpm:g} bpm is over"
                f" {int(ADVERSE_HR_DROP * 100)}% below the baseline"
                f" {float(baseline[0]):g} bpm"
            )
        if reflex_score == 0 and elapsed > 0 and event["status"] == "recovering":
            adverse_reason = adverse_reason or (
                "reflex score 0 during recovery; the animal is not"
                " coming round as expected"
            )
        cursor = conn.execute(
            "INSERT INTO anesthesia_vitals (event_id, elapsed_minutes,"
            " heart_rate_bpm, opercular_rate, reflex_score, adverse,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                elapsed,
                heart_rate_bpm,
                opercular_rate,
                reflex_score,
                1 if adverse_reason else 0,
                actor,
                notes,
                now_iso(),
            ),
        )
        vital_id = int(cursor.lastrowid or 0)
        if adverse_reason and not event["adverse_open"]:
            conn.execute(
                "UPDATE anesthesia_events SET adverse_open = 1,"
                " adverse_reason = ?, updated_at = ? WHERE id = ?",
                (adverse_reason, now_iso(), event_id),
            )
            store.audit(
                conn,
                actor,
                "anesthesia_adverse",
                "anesthesia_event",
                str(event_id),
                adverse_reason,
            )
    row = store.one("SELECT * FROM anesthesia_vitals WHERE id = ?", (vital_id,)) or {}
    row["adverse"] = bool(row.get("adverse"))
    row["adverse_reason"] = adverse_reason
    return row


def list_vitals(store: Store, event_id: int) -> list[Row]:
    _event_row(store, event_id)
    rows = store.all(
        "SELECT * FROM anesthesia_vitals WHERE event_id = ?"
        " ORDER BY elapsed_minutes, id",
        (event_id,),
    )
    for row in rows:
        row["adverse"] = bool(row["adverse"])
    return rows


def begin_recovery(store: Store, actor: str, event_id: int) -> Row:
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] != "in-progress":
            raise ConflictError(
                f"event {event_id} is {event['status']}; only an"
                " in-progress event moves to recovery",
                code="anesthesia_not_in_progress",
            )
        readings = int(
            conn.execute(
                "SELECT COUNT(*) FROM anesthesia_vitals WHERE event_id = ?",
                (event_id,),
            ).fetchone()[0]
        )
        if readings == 0:
            raise ConflictError(
                "no vitals were recorded under anesthesia; recovery"
                " cannot start unmonitored",
                code="vitals_missing",
            )
        conn.execute(
            "UPDATE anesthesia_events SET status = 'recovering',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_recovery",
            "anesthesia_event",
            str(event_id),
            f"{event['specimen_code']} moved to recovery water",
        )
    return get_event(store, event_id)


def review_adverse(
    store: Store, actor: str, event_id: int, *, review: str, reviewer: str
) -> Row:
    review = validate_text(review, "review", max_len=500)
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if not event["adverse_open"]:
            raise ConflictError(
                f"event {event_id} has no open adverse event to review",
                code="no_adverse_open",
            )
        keeper = keepers.require_active_keeper(
            store, reviewer, "review an adverse anesthesia event"
        )
        if keeper["role"] not in APPROVER_ROLES:
            raise ConflictError(
                f"keeper {keeper['code']} is a {keeper['role']}; an"
                " adverse-event review needs a vet-tech or manager",
                code="reviewer_not_vet",
            )
        conn.execute(
            "UPDATE anesthesia_events SET adverse_open = 0,"
            " adverse_review = ?, adverse_reviewed_by = ?,"
            " updated_at = ? WHERE id = ?",
            (review, keeper["code"], now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_adverse_review",
            "anesthesia_event",
            str(event_id),
            f"reviewed by {keeper['code']}: {review}",
        )
    return get_event(store, event_id)


def complete_event(
    store: Store,
    actor: str,
    event_id: int,
    *,
    recovery_score: int,
    on: str | None = None,
    observation_note: str = "",
) -> Row:
    score = validate_int(recovery_score, "recovery_score", minimum=0, maximum=10)
    day = date_or_today(on, "on")
    observation_note = optional_text(observation_note, "observation_note")
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] != "recovering":
            raise ConflictError(
                f"event {event_id} is {event['status']}; only a"
                " recovering animal completes",
                code="anesthesia_not_recovering",
            )
        if event["adverse_open"]:
            raise ConflictError(
                f"event {event_id} has an unreviewed adverse event"
                f" ({event['adverse_reason']}); a vet review comes"
                " before completion",
                code="adverse_unreviewed",
            )
        readings = conn.execute(
            "SELECT reflex_score FROM anesthesia_vitals"
            " WHERE event_id = ? ORDER BY elapsed_minutes, id",
            (event_id,),
        ).fetchall()
        if len(readings) < 2:
            raise ConflictError(
                "completion needs at least two vitals readings across"
                " induction and recovery",
                code="vitals_missing",
            )
        final_reflex = readings[-1][0]
        if final_reflex is None or int(final_reflex) < 2:
            raise ConflictError(
                "the final reflex score does not show a responsive"
                " animal (needs 2 or 3); keep monitoring",
                code="not_recovered",
            )
        if score < 7 and not observation_note:
            raise ValidationError(
                f"a recovery score of {score}/10 needs an extended"
                " observation note saying who watches the animal next",
                code="observation_note_required",
            )
        if event["started_on"] and day < str(event["started_on"]):
            raise ValidationError(
                f"completed {day} before induction" f" {event['started_on']}",
                code="completed_before_started",
            )
        conn.execute(
            "UPDATE anesthesia_events SET status = 'completed',"
            " completed_on = ?, recovery_score = ?,"
            " observation_note = ?, updated_at = ? WHERE id = ?",
            (day, score, observation_note, now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_complete",
            "anesthesia_event",
            str(event_id),
            f"{event['specimen_code']} recovered, score {score}/10",
        )
    return get_event(store, event_id)


def cancel_event(store: Store, actor: str, event_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] not in ("planned", "approved"):
            raise ConflictError(
                f"event {event_id} is {event['status']}; an induced"
                " animal is recovered, not cancelled",
                code="anesthesia_not_cancellable",
            )
        conn.execute(
            "UPDATE anesthesia_events SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "anesthesia_cancel",
            "anesthesia_event",
            str(event_id),
            reason,
        )
    return get_event(store, event_id)


def anesthesia_due(store: Store, *, as_of: str | None = None) -> Row:
    """Stale plans, animals under anesthesia, open adverse events."""
    day = date_or_today(as_of, "as_of")
    awaiting = [
        e for e in list_events(store, status="planned") if str(e["planned_on"]) <= day
    ]
    under = list_events(store, status="in-progress") + list_events(
        store, status="recovering"
    )
    for event in under:
        event["stale"] = bool(event["started_on"] and str(event["started_on"]) < day)
    adverse = [e for e in list_events(store) if e["adverse_open"]]
    return {
        "as_of": day,
        "awaiting_approval": awaiting,
        "under_anesthesia": under,
        "open_adverse": adverse,
    }


def anesthesia_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    totals = (
        store.one(
            "SELECT COUNT(*) AS events,"
            " COALESCE(SUM(status = 'completed'), 0) AS completed,"
            " COALESCE(SUM(status = 'cancelled'), 0) AS cancelled,"
            " COALESCE(SUM(emergency), 0) AS emergencies,"
            " COALESCE(SUM(adverse_reason != ''), 0) AS adverse_events,"
            " AVG(recovery_score) AS avg_recovery"
            " FROM anesthesia_events"
        )
        or {}
    )
    by_agent = store.all(
        "SELECT agent, COUNT(*) AS events,"
        " COALESCE(SUM(status = 'completed'), 0) AS completed,"
        " COALESCE(SUM(adverse_reason != ''), 0) AS adverse"
        " FROM anesthesia_events GROUP BY agent ORDER BY agent"
    )
    completed = int(totals.get("completed") or 0)
    adverse = int(totals.get("adverse_events") or 0)
    avg = totals.get("avg_recovery")
    due = anesthesia_due(store, as_of=day)
    return {
        "as_of": day,
        "events": int(totals.get("events") or 0),
        "completed": completed,
        "cancelled": int(totals.get("cancelled") or 0),
        "emergencies": int(totals.get("emergencies") or 0),
        "adverse_events": adverse,
        "adverse_percent_of_completed": (
            percent(adverse, completed) if completed else None
        ),
        "avg_recovery_score": round(float(avg), 2) if avg is not None else None,
        "by_agent": by_agent,
        "awaiting_approval": len(due["awaiting_approval"]),
        "under_anesthesia": len(due["under_anesthesia"]),
        "open_adverse": len(due["open_adverse"]),
    }
