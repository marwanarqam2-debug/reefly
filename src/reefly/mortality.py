"""Mortality review: every death gets looked at, some get investigated.

``mortality_records`` say an animal died; they do not say anyone asked
why. This module opens a review case over one mortality record and
walks it ``open -> triaged -> investigating -> concluded`` (with an
``escalated`` detour that returns to investigating). The point is the
rules around the case, not the register:

* **Classification has a floor.** The facts at opening -- a threatened
  species, a same-species death cluster inside fourteen days, a death
  with neither cause nor necropsy recorded -- set the lowest
  classification the case may carry (``expected`` < ``unexpected`` <
  ``suspicious`` < ``infectious-suspected``). A keeper may classify
  higher, never lower, at opening or at triage.
* **Context is snapshotted.** Species, conservation status, tank,
  last health condition, active treatments, open water alerts in the
  tank and the fourteen-day cluster size are frozen onto the case, so
  later moves and resolutions never rewrite what the reviewer saw.
* **Necropsy is not optional where it matters.** A suspicious or
  infectious-suspected case, a threatened species, or a cluster death
  cannot conclude without recorded necropsy findings by an active
  vet-tech, senior keeper or manager; recording findings also fills
  the legacy ``necropsy`` field on the mortality record itself.
* **Four eyes where it matters.** The same cases must be concluded by
  a keeper other than the assigned reviewer.
* **Prevention becomes work.** A preventive action named at
  conclusion can spawn a keeper task for an owner with a due date, in
  the same transaction, so the lesson is tracked like any other job.
* **The backlog is visible.** ``unreviewed`` lists mortality records
  with no case yet, flagging threatened species and clusters, and
  ``due`` lists live cases by deadline; the report rolls up
  classification, cause, necropsy rate and time to conclude.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import require_active_keeper
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    require_not_before,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

CLASSIFICATIONS = (
    "expected",
    "unexpected",
    "suspicious",
    "infectious-suspected",
)
_CLASSIFICATION_RANK = {name: rank for rank, name in enumerate(CLASSIFICATIONS)}
CAUSE_CATEGORIES = (
    "disease",
    "water-quality",
    "trauma",
    "aggression",
    "senescence",
    "nutrition",
    "husbandry",
    "unknown",
    "other",
)
STATUSES = ("open", "triaged", "investigating", "escalated", "concluded")
LIVE_STATUSES = ("open", "triaged", "investigating", "escalated")
THREATENED = (
    "vulnerable",
    "endangered",
    "critically-endangered",
    "extinct-in-wild",
)
# Days from opening to the conclusion deadline, by classification:
# the worse the suspicion, the faster the answer is owed.
DUE_DAYS = {
    "expected": 30,
    "unexpected": 14,
    "suspicious": 7,
    "infectious-suspected": 3,
}
CLUSTER_WINDOW_DAYS = 14
CLUSTER_THRESHOLD = 3
# Who may perform/record a necropsy: clinical or senior roles only.
NECROPSY_ROLES = ("vet-tech", "senior-keeper", "manager")
_TASK_PRIORITY = {
    "expected": "normal",
    "unexpected": "normal",
    "suspicious": "high",
    "infectious-suspected": "urgent",
}


def _cluster_deaths(store: Store, species_code: str, died_on: str) -> int:
    """Animals of this species recorded dead in the window to died_on."""
    start = add_days(died_on, -(CLUSTER_WINDOW_DAYS - 1))
    total = store.scalar(
        "SELECT COALESCE(SUM(m.quantity), 0) FROM mortality_records m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
        " WHERE sp.species_code = ? AND m.died_on BETWEEN ? AND ?",
        (species_code, start, died_on),
    )
    return int(total or 0)


def classification_floor(
    *,
    conservation_status: str,
    cluster_deaths: int,
    cause: str,
    necropsy: str,
) -> str:
    """Lowest classification the opening facts allow."""
    if cluster_deaths >= CLUSTER_THRESHOLD:
        return "suspicious"
    if conservation_status in THREATENED:
        return "unexpected"
    if not cause and not necropsy:
        return "unexpected"
    return "expected"


def _require_at_least_floor(classification: str, floor: str) -> None:
    if _CLASSIFICATION_RANK[classification] < _CLASSIFICATION_RANK[floor]:
        raise ValidationError(
            f"classification {classification} is below the floor {floor}"
            " set by the facts of this death (threatened species,"
            " death cluster, or no cause/necropsy recorded)",
            code="classification_below_floor",
        )


def get_review(store: Store, code: str) -> Row:
    code = validate_code(code, "review code")
    row = store.one("SELECT * FROM mortality_reviews WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"mortality review {code} does not exist",
            code="mortality_review_not_found",
        )
    return row


def open_review(
    store: Store,
    actor: str,
    *,
    code: str,
    mortality_id: int,
    reviewer_code: str,
    classification: str | None = None,
    opened_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "review code")
    mortality_id = validate_int(mortality_id, "mortality_id", minimum=1)
    opened = date_or_today(opened_on, "opened_on")
    notes = optional_text(notes, "notes")
    chosen = (
        validate_choice(classification, CLASSIFICATIONS, "classification")
        if classification is not None
        else None
    )
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM mortality_reviews WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"mortality review {code} already exists", code="duplicate"
            )
        mortality = store.one(
            "SELECT m.*, sp.species_code, sp.tank_code,"
            " s.conservation_status FROM mortality_records m"
            " JOIN specimens sp ON sp.code = m.specimen_code"
            " JOIN species s ON s.code = sp.species_code"
            " WHERE m.id = ?",
            (mortality_id,),
        )
        if mortality is None:
            raise NotFoundError(
                f"mortality record {mortality_id} does not exist",
                code="mortality_not_found",
            )
        existing = store.one(
            "SELECT code FROM mortality_reviews WHERE mortality_id = ?",
            (mortality_id,),
        )
        if existing is not None:
            raise ConflictError(
                f"mortality record {mortality_id} already has review"
                f" {existing['code']}; one case per death",
                code="mortality_already_reviewed",
            )
        require_not_before(opened, str(mortality["died_on"]), "opened_on", "died_on")
        reviewer = require_active_keeper(
            store, reviewer_code, "review a mortality case"
        )
        cluster = _cluster_deaths(
            store, str(mortality["species_code"]), str(mortality["died_on"])
        )
        floor = classification_floor(
            conservation_status=str(mortality["conservation_status"]),
            cluster_deaths=cluster,
            cause=str(mortality["cause"]),
            necropsy=str(mortality["necropsy"]),
        )
        final = chosen or floor
        _require_at_least_floor(final, floor)
        last_health = store.scalar(
            "SELECT condition FROM health_checks WHERE specimen_code = ?"
            " AND checked_on <= ? ORDER BY checked_on DESC, id DESC"
            " LIMIT 1",
            (mortality["specimen_code"], mortality["died_on"]),
        )
        active_treatments = int(
            store.scalar(
                "SELECT COUNT(*) FROM treatment_courses"
                " WHERE specimen_code = ? AND status = 'active'",
                (mortality["specimen_code"],),
            )
            or 0
        )
        tank_code = mortality["tank_code"]
        open_alerts = (
            int(
                store.scalar(
                    "SELECT COUNT(*) FROM water_alerts WHERE tank_code = ?"
                    " AND status IN ('open', 'acknowledged')",
                    (tank_code,),
                )
                or 0
            )
            if tank_code
            else 0
        )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO mortality_reviews (code, mortality_id,"
            " specimen_code, species_code, tank_code, reviewer_code,"
            " classification, status, opened_on, due_on,"
            " conservation_status, quantity, cluster_deaths_14d,"
            " last_health_condition, active_treatments,"
            " open_water_alerts, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                code,
                mortality_id,
                mortality["specimen_code"],
                mortality["species_code"],
                tank_code,
                reviewer["code"],
                final,
                opened,
                add_days(opened, DUE_DAYS[final]),
                mortality["conservation_status"],
                mortality["quantity"],
                cluster,
                str(last_health or ""),
                active_treatments,
                open_alerts,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "mortality_review_open",
            "mortality_review",
            code,
            f"{final} review of mortality #{mortality_id}"
            f" ({mortality['specimen_code']},"
            f" {mortality['species_code']}) for {reviewer['code']},"
            f" due {add_days(opened, DUE_DAYS[final])}",
        )
    return get_review(store, code)


def list_reviews(
    store: Store,
    *,
    status: str | None = None,
    classification: str | None = None,
    species_code: str | None = None,
    reviewer_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if classification is not None:
        clauses.append("classification = ?")
        params.append(
            validate_choice(classification, CLASSIFICATIONS, "classification")
        )
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(validate_code(species_code, "species code"))
    if reviewer_code is not None:
        clauses.append("reviewer_code = ?")
        params.append(validate_code(reviewer_code, "reviewer code"))
    sql = "SELECT * FROM mortality_reviews"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY due_on, code"
    return store.all(sql, tuple(params))


def _transition(
    store: Store,
    actor: str,
    code: str,
    *,
    allowed: tuple[str, ...],
    action: str,
    updates: dict[str, object],
    detail: str,
) -> Row:
    with store.mutate(actor) as conn:
        review = get_review(store, code)
        if review["status"] not in allowed:
            raise ConflictError(
                f"mortality review {review['code']} is {review['status']};"
                f" cannot {action} from there",
                code="invalid_transition",
            )
        assignments = ", ".join(f"{column} = ?" for column in updates)
        # Column names come only from the fixed dicts built in this
        # module, never from caller input.
        conn.execute(
            f"UPDATE mortality_reviews SET {assignments},"  # noqa: S608
            " updated_at = ? WHERE code = ?",
            (*updates.values(), now_iso(), review["code"]),
        )
        store.audit(
            conn,
            actor,
            f"mortality_review_{action}",
            "mortality_review",
            str(review["code"]),
            detail,
        )
    return get_review(store, code)


def triage(
    store: Store,
    actor: str,
    code: str,
    *,
    classification: str | None = None,
    notes: str = "",
) -> Row:
    """Open -> triaged, optionally raising the classification.

    Raising pulls the deadline in to the new classification's window
    from the opening date; lowering below the current classification
    is refused, so triage can never quietly downgrade a case.
    """
    review = get_review(store, code)
    current = str(review["classification"])
    final = current
    if classification is not None:
        final = validate_choice(classification, CLASSIFICATIONS, "classification")
        if _CLASSIFICATION_RANK[final] < _CLASSIFICATION_RANK[current]:
            raise ValidationError(
                f"classification cannot be lowered from {current} to"
                f" {final} at triage",
                code="classification_below_floor",
            )
    notes = optional_text(notes, "notes")
    due = min(
        str(review["due_on"]),
        add_days(str(review["opened_on"]), DUE_DAYS[final]),
    )
    updates: dict[str, object] = {
        "status": "triaged",
        "classification": final,
        "due_on": due,
    }
    if notes:
        updates["notes"] = notes
    return _transition(
        store,
        actor,
        code,
        allowed=("open",),
        action="triage",
        updates=updates,
        detail=f"triaged as {final}, due {due}",
    )


def investigate(store: Store, actor: str, code: str) -> Row:
    return _transition(
        store,
        actor,
        code,
        allowed=("triaged", "escalated"),
        action="investigate",
        updates={"status": "investigating"},
        detail="investigation started",
    )


def escalate(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    escalated_on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    review = get_review(store, code)
    on = date_or_today(escalated_on, "escalated_on")
    require_not_before(on, str(review["opened_on"]), "escalated_on", "opened_on")
    due = min(str(review["due_on"]), add_days(on, 2))
    return _transition(
        store,
        actor,
        code,
        allowed=("open", "triaged", "investigating"),
        action="escalate",
        updates={
            "status": "escalated",
            "escalation_count": int(review["escalation_count"]) + 1,
            "escalation_reason": reason,
            "due_on": due,
        },
        detail=f"escalated: {reason}; due {due}",
    )


def record_necropsy(
    store: Store,
    actor: str,
    code: str,
    *,
    findings: str,
    performed_by: str,
    performed_on: str | None = None,
) -> Row:
    findings = validate_text(findings, "findings", max_len=2000)
    on = date_or_today(performed_on, "performed_on")
    with store.mutate(actor) as conn:
        review = get_review(store, code)
        if review["status"] == "concluded":
            raise ConflictError(
                f"mortality review {review['code']} is concluded;"
                " necropsy findings belong before the conclusion",
                code="invalid_transition",
            )
        keeper = require_active_keeper(store, performed_by, "record a necropsy")
        if keeper["role"] not in NECROPSY_ROLES:
            raise ConflictError(
                f"keeper {keeper['code']} is a {keeper['role']}; necropsy"
                f" findings need one of {', '.join(NECROPSY_ROLES)}",
                code="necropsy_role_required",
            )
        mortality = store.one(
            "SELECT died_on FROM mortality_records WHERE id = ?",
            (review["mortality_id"],),
        )
        died_on = str(mortality["died_on"]) if mortality else str(review["opened_on"])
        require_not_before(on, died_on, "performed_on", "died_on")
        conn.execute(
            "UPDATE mortality_reviews SET necropsy_findings = ?,"
            " necropsy_on = ?, necropsy_by = ?, updated_at = ?"
            " WHERE code = ?",
            (findings, on, keeper["code"], now_iso(), review["code"]),
        )
        # Keep the legacy field on the death record itself in sync.
        conn.execute(
            "UPDATE mortality_records SET necropsy = ? WHERE id = ?",
            (findings, review["mortality_id"]),
        )
        store.audit(
            conn,
            actor,
            "mortality_review_necropsy",
            "mortality_review",
            str(review["code"]),
            f"necropsy by {keeper['code']} on {on}",
        )
    return get_review(store, code)


def _needs_necropsy_and_four_eyes(review: Row) -> bool:
    return (
        review["classification"] in ("suspicious", "infectious-suspected")
        or review["conservation_status"] in THREATENED
        or int(review["cluster_deaths_14d"]) >= CLUSTER_THRESHOLD
    )


def conclude(
    store: Store,
    actor: str,
    code: str,
    *,
    cause_category: str,
    findings: str,
    concluded_by: str,
    preventive_action: str = "",
    action_owner: str | None = None,
    action_due_on: str | None = None,
    concluded_on: str | None = None,
) -> Row:
    cause_category = validate_choice(cause_category, CAUSE_CATEGORIES, "cause_category")
    findings = validate_text(findings, "findings", max_len=2000)
    preventive_action = optional_text(
        preventive_action, "preventive_action", max_len=500
    )
    on = date_or_today(concluded_on, "concluded_on")
    action_due = parse_date(action_due_on, "action_due_on") if action_due_on else None
    if (action_owner is None) != (action_due is None):
        raise ValidationError(
            "a preventive-action task needs both --action-owner and" " --action-due-on",
            code="action_task_incomplete",
        )
    if action_owner is not None and not preventive_action:
        raise ValidationError(
            "an action owner/due date needs a preventive action to track",
            code="action_task_incomplete",
        )
    with store.mutate(actor) as conn:
        review = get_review(store, code)
        classification = str(review["classification"])
        allowed = (
            ("triaged", "investigating", "escalated")
            if classification == "expected"
            else ("investigating", "escalated")
        )
        if review["status"] not in allowed:
            raise ConflictError(
                f"mortality review {review['code']} is {review['status']};"
                f" a {classification} case concludes from"
                f" {', '.join(allowed)}",
                code="invalid_transition",
            )
        require_not_before(on, str(review["opened_on"]), "concluded_on", "opened_on")
        keeper = require_active_keeper(
            store, concluded_by, "conclude a mortality review"
        )
        if _needs_necropsy_and_four_eyes(review):
            if not review["necropsy_findings"]:
                raise ConflictError(
                    f"mortality review {review['code']} is {classification}"
                    f" ({review['conservation_status']}, cluster"
                    f" {review['cluster_deaths_14d']}); it cannot conclude"
                    " without necropsy findings",
                    code="necropsy_required",
                )
            if keeper["code"] == review["reviewer_code"]:
                raise ConflictError(
                    f"mortality review {review['code']} must be concluded"
                    f" by someone other than its reviewer"
                    f" {review['reviewer_code']} (four eyes)",
                    code="four_eyes_required",
                )
        if (
            cause_category == "unknown"
            and classification in ("suspicious", "infectious-suspected")
            and not preventive_action
        ):
            raise ValidationError(
                "a suspicious case concluded as cause unknown needs a"
                " preventive action saying what changes anyway",
                code="preventive_action_required",
            )
        task_id: int | None = None
        if action_owner is not None and action_due is not None:
            require_not_before(action_due, on, "action_due_on", "concluded_on")
            owner = require_active_keeper(
                store, action_owner, "own a preventive action"
            )
            stamp = now_iso()
            cursor = conn.execute(
                "INSERT INTO keeper_tasks (title, kind, priority, status,"
                " keeper_code, tank_code, exhibit_code, due_on,"
                " due_minute, recurrence_days, notes, created_at,"
                " updated_at) VALUES (?, 'health-check', ?, 'open', ?,"
                " ?, NULL, ?, NULL, NULL, ?, ?, ?)",
                (
                    f"Mortality review {review['code']}:" f" {preventive_action}"[:160],
                    _TASK_PRIORITY[classification],
                    owner["code"],
                    review["tank_code"],
                    action_due,
                    f"Preventive action from mortality review"
                    f" {review['code']} ({classification},"
                    f" {cause_category})",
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
                f"preventive action for mortality review"
                f" {review['code']} due {action_due}",
            )
        conn.execute(
            "UPDATE mortality_reviews SET status = 'concluded',"
            " cause_category = ?, findings = ?,"
            " preventive_action = ?, preventive_task_id = ?,"
            " concluded_on = ?, concluded_by = ?, updated_at = ?"
            " WHERE code = ?",
            (
                cause_category,
                findings,
                preventive_action,
                task_id,
                on,
                keeper["code"],
                now_iso(),
                review["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "mortality_review_conclude",
            "mortality_review",
            str(review["code"]),
            f"concluded {cause_category} by {keeper['code']} on {on}"
            + (f"; preventive task #{task_id}" if task_id else ""),
        )
    return get_review(store, code)


def due(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Live cases at or past deadline, worst first."""
    reference = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT * FROM mortality_reviews WHERE status IN"
        " ('open', 'triaged', 'investigating', 'escalated')"
        " AND due_on <= ? ORDER BY due_on, code",
        (reference,),
    )
    for row in rows:
        row["days_overdue"] = days_between(str(row["due_on"]), reference)
    return rows


def unreviewed(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Mortality records with no review case yet, oldest first."""
    reference = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT m.id AS mortality_id, m.specimen_code, sp.species_code,"
        " s.conservation_status, m.quantity, m.died_on, m.cause,"
        " m.necropsy FROM mortality_records m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " LEFT JOIN mortality_reviews r ON r.mortality_id = m.id"
        " WHERE r.code IS NULL ORDER BY m.died_on, m.id"
    )
    for row in rows:
        cluster = _cluster_deaths(store, str(row["species_code"]), str(row["died_on"]))
        row["cluster_deaths_14d"] = cluster
        row["classification_floor"] = classification_floor(
            conservation_status=str(row["conservation_status"]),
            cluster_deaths=cluster,
            cause=str(row["cause"]),
            necropsy=str(row["necropsy"]),
        )
        row["age_days"] = days_between(str(row["died_on"]), reference)
    return rows


def clusters(
    store: Store,
    *,
    as_of: str | None = None,
    window_days: int = CLUSTER_WINDOW_DAYS,
    threshold: int = CLUSTER_THRESHOLD,
) -> list[Row]:
    """Species losing at least ``threshold`` animals in the window."""
    reference = date_or_today(as_of, "as_of")
    window_days = validate_int(window_days, "window_days", minimum=1, maximum=365)
    threshold = validate_int(threshold, "threshold", minimum=2, maximum=10_000)
    start = add_days(reference, -(window_days - 1))
    return store.all(
        "SELECT sp.species_code, s.conservation_status,"
        " SUM(m.quantity) AS deaths, COUNT(*) AS records,"
        " MIN(m.died_on) AS first_died_on, MAX(m.died_on) AS last_died_on"
        " FROM mortality_records m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE m.died_on BETWEEN ? AND ?"
        " GROUP BY sp.species_code, s.conservation_status"
        " HAVING SUM(m.quantity) >= ?"
        " ORDER BY deaths DESC, sp.species_code",
        (start, reference, threshold),
    )


def report(store: Store, *, as_of: str | None = None) -> Row:
    reference = date_or_today(as_of, "as_of")
    reviews = store.all("SELECT * FROM mortality_reviews ORDER BY code")
    by_status = {status: 0 for status in STATUSES}
    by_classification = {name: 0 for name in CLASSIFICATIONS}
    by_cause: dict[str, int] = {}
    conclude_days: list[int] = []
    necropsies = 0
    overdue = 0
    for review in reviews:
        by_status[str(review["status"])] += 1
        by_classification[str(review["classification"])] += 1
        if review["necropsy_findings"]:
            necropsies += 1
        if review["status"] == "concluded":
            cause = str(review["cause_category"])
            by_cause[cause] = by_cause.get(cause, 0) + 1
            conclude_days.append(
                days_between(str(review["opened_on"]), str(review["concluded_on"]))
            )
        elif str(review["due_on"]) < reference:
            overdue += 1
    total_deaths = int(
        store.scalar("SELECT COALESCE(SUM(quantity), 0) FROM mortality_records") or 0
    )
    reviewed_deaths = sum(int(r["quantity"]) for r in reviews)
    backlog = unreviewed(store, as_of=reference)
    return {
        "as_of": reference,
        "reviews": len(reviews),
        "by_status": by_status,
        "by_classification": by_classification,
        "by_cause_category": by_cause,
        "deaths_recorded": total_deaths,
        "deaths_reviewed": reviewed_deaths,
        "unreviewed_records": len(backlog),
        "unreviewed_threatened": sum(
            1 for r in backlog if r["conservation_status"] in THREATENED
        ),
        "necropsy_rate_percent": (
            round(100.0 * necropsies / len(reviews), 1) if reviews else 0.0
        ),
        "average_days_to_conclude": (
            round(sum(conclude_days) / len(conclude_days), 1) if conclude_days else None
        ),
        "overdue_live": overdue,
        "clusters": clusters(store, as_of=reference),
    }
