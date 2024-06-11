"""Animal welfare: behaviour, enrichment and five-domain assessments.

Welfare is measured here, not asserted:

* Behaviour observations use a fixed ethogram. A specimen summary
  computes the share of stereotypy and aggression, and a Shannon
  diversity index over observed behaviours -- a narrow, repetitive
  repertoire is a welfare signal even when no single observation is
  alarming.
* Enrichment items rotate on a schedule (novelty decays), sessions
  score engagement, and items nobody engages with are visible so
  they can be retired instead of decorating the tank.
* Welfare assessments score the five domains (nutrition,
  environment, health, behaviour, mental state) 1-5, combine them
  with published weights into a grade, and set the next assessment
  date from the grade -- poor welfare is re-checked sooner. Any
  domain at 2 or below spawns a tracked action with an owner and a
  due date, and overdue actions and assessments are listable.
* Indicator profiles (migration 55) schedule the programme per
  species or species group: five weighted indicators (body
  condition, behaviour, appetite, social interaction, environment
  use) scored 1-5 for a specimen or a species cohort in a tank,
  banded good/watch/concern/critical. Assessments are immutable
  (corrections supersede), and a concern/critical band opens the
  subject's single live action plan -- later poor assessments
  extend or escalate it rather than duplicating it. ``welfare
  due`` surfaces overdue plans and subjects past their profile
  interval; the report rolls bands up by tank and exhibit with
  assessment coverage.
"""

from __future__ import annotations

import math

from reefly import keepers
from reefly import species as species_mod
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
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

BEHAVIORS = (
    "feeding",
    "swimming",
    "resting",
    "hiding",
    "social",
    "aggression",
    "stereotypy",
    "exploration",
    "reproduction",
    "other",
)
ENRICHMENT_KINDS = (
    "food-puzzle",
    "structure",
    "toy",
    "scent",
    "sound",
    "visual",
    "social",
    "habitat-change",
)
ITEM_STATUSES = ("active", "damaged", "retired")
SESSION_OUTCOMES = ("engaged", "ignored", "avoided", "aggressive")
DOMAINS = ("nutrition", "environment", "health", "behavior", "mental_state")
DOMAIN_WEIGHTS = {
    "nutrition": 0.20,
    "environment": 0.20,
    "health": 0.25,
    "behavior": 0.20,
    "mental_state": 0.15,
}
# Days until the next assessment, by grade: worse welfare, sooner check.
REASSESS_DAYS = {"A": 90, "B": 60, "C": 30, "D": 14, "E": 7}
# A domain at or below this spawns a tracked action.
ACTION_DOMAIN_THRESHOLD = 2
ACTION_DUE_DAYS = 14
# Stereotypy share of observations that raises a flag.
STEREOTYPY_FLAG_PERCENT = 20.0
LIVE_STATUSES = ("resident", "quarantine")


def _live_specimen(store: Store, code: str) -> Row:
    specimen = specimens_mod.get_specimen(store, code)
    if specimen["status"] not in LIVE_STATUSES:
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['status']}; "
            "welfare work needs a live resident",
            code="specimen_not_live",
        )
    return specimen


# -- pure calculations --------------------------------------------------------


def shannon_diversity(counts: dict[str, int]) -> float:
    """Shannon index over behaviour counts; 0 for a single behaviour."""
    total = sum(counts.values())
    if total <= 0:
        return 0.0
    return round(
        -sum((n / total) * math.log(n / total) for n in counts.values() if n > 0),
        3,
    )


def welfare_overall(scores: dict[str, int]) -> float:
    """Weighted five-domain score, 1.0-5.0."""
    return round(sum(scores[d] * DOMAIN_WEIGHTS[d] for d in DOMAINS), 2)


def welfare_grade(overall: float, scores: dict[str, int]) -> str:
    """Letter grade; any domain at 1 caps the grade at D."""
    if overall >= 4.5:
        grade = "A"
    elif overall >= 3.8:
        grade = "B"
    elif overall >= 3.0:
        grade = "C"
    elif overall >= 2.2:
        grade = "D"
    else:
        grade = "E"
    if min(scores.values()) <= 1 and grade in ("A", "B", "C"):
        grade = "D"
    return grade


# -- behaviour observations -----------------------------------------------------


def record_observation(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    behavior: str,
    duration_minutes: float = 0.0,
    intensity: int = 3,
    context: str = "",
    on: str | None = None,
    notes: str = "",
) -> Row:
    specimen = _live_specimen(store, specimen_code)
    behavior = validate_choice(behavior, BEHAVIORS, "behavior")
    duration_minutes = validate_float(
        duration_minutes, "duration_minutes", minimum=0.0, maximum=1440.0
    )
    intensity = validate_int(intensity, "intensity", minimum=1, maximum=5)
    observed_on = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO behavior_observations (specimen_code, observed_on,"
            " observed_by, behavior, duration_minutes, intensity, context,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                observed_on,
                actor,
                behavior,
                duration_minutes,
                intensity,
                optional_text(context, "context", max_len=200),
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        obs_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "observe",
            "behavior_observation",
            str(obs_id),
            specimen["code"],
        )
    row = store.one("SELECT * FROM behavior_observations WHERE id = ?", (obs_id,))
    row = require_row(row)
    return row


def list_observations(
    store: Store,
    *,
    specimen_code: str | None = None,
    behavior: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if behavior is not None:
        clauses.append("behavior = ?")
        params.append(validate_choice(behavior, BEHAVIORS, "behavior"))
    if date_from is not None:
        clauses.append("observed_on >= ?")
        params.append(parse_date(date_from, "date_from"))
    if date_to is not None:
        clauses.append("observed_on <= ?")
        params.append(parse_date(date_to, "date_to"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return store.all(
        f"SELECT * FROM behavior_observations {where}"  # noqa: S608
        " ORDER BY observed_on DESC, id DESC LIMIT ?",
        tuple(params),
    )


def behavior_summary(
    store: Store, specimen_code: str, *, days: int = 30, as_of: str | None = None
) -> Row:
    specimen = specimens_mod.get_specimen(store, specimen_code)
    days = validate_int(days, "days", minimum=1, maximum=3650)
    end = date_or_today(as_of, "as_of")
    start = add_days(end, -(days - 1))
    rows = store.all(
        "SELECT behavior, COUNT(*) AS n, COALESCE(SUM(duration_minutes), 0)"
        " AS minutes, COALESCE(AVG(intensity), 0) AS avg_intensity"
        " FROM behavior_observations WHERE specimen_code = ?"
        " AND observed_on BETWEEN ? AND ? GROUP BY behavior",
        (specimen["code"], start, end),
    )
    counts = {r["behavior"]: r["n"] for r in rows}
    total = sum(counts.values())
    stereotypy_pct = percent(counts.get("stereotypy", 0), total)
    aggression = counts.get("aggression", 0)
    flags: list[str] = []
    if total == 0:
        flags.append(f"no observations in the last {days} days")
    if stereotypy_pct >= STEREOTYPY_FLAG_PERCENT:
        flags.append(
            f"stereotypy is {stereotypy_pct:g}% of observations"
            f" (flag at {STEREOTYPY_FLAG_PERCENT:g}%)"
        )
    if aggression >= 3:
        flags.append(f"{aggression} aggression observations in window")
    if total >= 5 and shannon_diversity(counts) < 1.0:
        flags.append("behaviour repertoire is narrow (diversity < 1.0)")
    return {
        "specimen_code": specimen["code"],
        "common_name": specimen["common_name"],
        "window_days": days,
        "window_start": start,
        "window_end": end,
        "observations": total,
        "by_behavior": counts,
        "minutes_by_behavior": {r["behavior"]: round(r["minutes"], 1) for r in rows},
        "stereotypy_percent": stereotypy_pct,
        "aggression_count": aggression,
        "diversity_index": shannon_diversity(counts),
        "flags": flags,
        "status": "flagged" if flags else "ok",
    }


# -- enrichment -----------------------------------------------------------------


def _enrich_item(store: Store, row: Row, *, as_of: str) -> Row:
    row = dict(row)
    row["next_rotation_on"] = add_days(row["last_rotated_on"], row["rotation_days"])
    row["rotation_due"] = row["status"] == "active" and row["next_rotation_on"] <= as_of
    stats = store.one(
        "SELECT COUNT(*) AS sessions, COALESCE(AVG(engagement), 0) AS avg_eng"
        " FROM enrichment_sessions WHERE item_code = ?",
        (row["code"],),
    )
    stats = require_row(stats)
    row["sessions"] = stats["sessions"]
    row["avg_engagement"] = round(stats["avg_eng"], 2)
    return row


def get_item(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "item code")
    row = store.one("SELECT * FROM enrichment_items WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"enrichment item {code} does not exist", code="item_not_found"
        )
    return _enrich_item(store, row, as_of=date_or_today(as_of, "as_of"))


def create_item(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    tank_code: str | None = None,
    rotation_days: int = 14,
    introduced_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "item code")
    kind = validate_choice(kind, ENRICHMENT_KINDS, "kind")
    rotation_days = validate_int(rotation_days, "rotation_days", minimum=1, maximum=365)
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    introduced = date_or_today(introduced_on, "introduced_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM enrichment_items WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"enrichment item {code} already exists", code="item_exists"
            )
        conn.execute(
            "INSERT INTO enrichment_items (code, name, kind, tank_code,"
            " introduced_on, rotation_days, last_rotated_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                tank["code"] if tank else None,
                introduced,
                rotation_days,
                introduced,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "enrichment_item", code, kind)
    return get_item(store, code)


def list_items(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    rotation_due: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    as_of = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ITEM_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM enrichment_items {where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    items = [_enrich_item(store, r, as_of=as_of) for r in rows]
    if rotation_due:
        items = [i for i in items if i["rotation_due"]]
    return items


def rotate_item(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    tank_code: str | None = None,
) -> Row:
    """Rotate (and optionally move) an item; novelty clock restarts."""
    item = get_item(store, code)
    if item["status"] != "active":
        raise ConflictError(
            f"enrichment item {item['code']} is {item['status']}",
            code="item_not_active",
        )
    rotated_on = date_or_today(on, "on")
    if rotated_on < item["last_rotated_on"]:
        raise ValidationError("rotation cannot predate the last rotation")
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    with store.mutate(actor) as conn:
        if tank is not None:
            conn.execute(
                "UPDATE enrichment_items SET last_rotated_on = ?,"
                " tank_code = ?, updated_at = ? WHERE code = ?",
                (rotated_on, tank["code"], now_iso(), item["code"]),
            )
        else:
            conn.execute(
                "UPDATE enrichment_items SET last_rotated_on = ?,"
                " updated_at = ? WHERE code = ?",
                (rotated_on, now_iso(), item["code"]),
            )
        store.audit(conn, actor, "rotate", "enrichment_item", item["code"])
    return get_item(store, item["code"], as_of=rotated_on)


def set_item_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    item = get_item(store, code)
    status = validate_choice(status, ITEM_STATUSES, "status")
    if status == item["status"]:
        raise ConflictError(
            f"item {item['code']} is already {status}", code="invalid_transition"
        )
    if item["status"] == "retired":
        raise ConflictError(
            "a retired item cannot return to service", code="invalid_transition"
        )
    if status == "retired" and not reason.strip():
        raise ValidationError("retiring an item needs a reason")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE enrichment_items SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), item["code"]),
        )
        store.audit(
            conn, actor, f"status:{status}", "enrichment_item", item["code"], reason
        )
    return get_item(store, item["code"])


def record_session(
    store: Store,
    actor: str,
    *,
    item_code: str,
    engagement: int,
    specimen_code: str | None = None,
    tank_code: str | None = None,
    duration_minutes: float = 0.0,
    outcome: str = "engaged",
    on: str | None = None,
    notes: str = "",
) -> Row:
    item = get_item(store, item_code)
    if item["status"] != "active":
        raise ConflictError(
            f"enrichment item {item['code']} is {item['status']}",
            code="item_not_active",
        )
    engagement = validate_int(engagement, "engagement", minimum=0, maximum=5)
    outcome = validate_choice(outcome, SESSION_OUTCOMES, "outcome")
    if engagement == 0 and outcome == "engaged":
        raise ValidationError("engagement 0 cannot have outcome 'engaged'")
    duration_minutes = validate_float(
        duration_minutes, "duration_minutes", minimum=0.0, maximum=1440.0
    )
    specimen = _live_specimen(store, specimen_code) if specimen_code else None
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    session_tank = tank["code"] if tank else item["tank_code"]
    if (
        specimen is not None
        and session_tank is not None
        and specimen["tank_code"] not in (None, session_tank)
    ):
        raise ConflictError(
            f"specimen {specimen['code']} lives in {specimen['tank_code']},"
            f" not {session_tank}",
            code="specimen_tank_mismatch",
        )
    session_on = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO enrichment_sessions (item_code, specimen_code,"
            " tank_code, session_on, duration_minutes, engagement, outcome,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["code"],
                specimen["code"] if specimen else None,
                session_tank,
                session_on,
                duration_minutes,
                engagement,
                outcome,
                actor,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        session_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "session",
            "enrichment_session",
            str(session_id),
            item["code"],
        )
    row = store.one("SELECT * FROM enrichment_sessions WHERE id = ?", (session_id,))
    row = require_row(row)
    return row


def list_sessions(
    store: Store,
    *,
    item_code: str | None = None,
    specimen_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if item_code is not None:
        clauses.append("item_code = ?")
        params.append(validate_code(item_code, "item code"))
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return store.all(
        f"SELECT * FROM enrichment_sessions {where}"  # noqa: S608
        " ORDER BY session_on DESC, id DESC LIMIT ?",
        tuple(params),
    )


# -- assessments and actions ------------------------------------------------------


def assess_welfare(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    nutrition: int,
    environment: int,
    health: int,
    behavior: int,
    mental_state: int,
    on: str | None = None,
    notes: str = "",
    action_owner: str = "",
) -> Row:
    """Score the five domains; low domains spawn tracked actions."""
    specimen = _live_specimen(store, specimen_code)
    scores = {
        "nutrition": validate_int(nutrition, "nutrition", minimum=1, maximum=5),
        "environment": validate_int(environment, "environment", minimum=1, maximum=5),
        "health": validate_int(health, "health", minimum=1, maximum=5),
        "behavior": validate_int(behavior, "behavior", minimum=1, maximum=5),
        "mental_state": validate_int(
            mental_state, "mental_state", minimum=1, maximum=5
        ),
    }
    assessed_on = date_or_today(on, "on")
    overall = welfare_overall(scores)
    grade = welfare_grade(overall, scores)
    next_due = add_days(assessed_on, REASSESS_DAYS[grade])
    low_domains = [d for d in DOMAINS if scores[d] <= ACTION_DOMAIN_THRESHOLD]
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO welfare_assessments (specimen_code, assessed_on,"
            " assessed_by, nutrition, environment, health, behavior,"
            " mental_state, overall, grade, next_due_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                assessed_on,
                actor,
                scores["nutrition"],
                scores["environment"],
                scores["health"],
                scores["behavior"],
                scores["mental_state"],
                overall,
                grade,
                next_due,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        assessment_id = int(cur.lastrowid or 0)
        action_ids: list[int] = []
        for domain in low_domains:
            cur = conn.execute(
                "INSERT INTO welfare_actions (assessment_id, specimen_code,"
                " title, owner, due_on, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    assessment_id,
                    specimen["code"],
                    f"Improve {domain.replace('_', ' ')}"
                    f" (scored {scores[domain]}/5)",
                    action_owner.strip(),
                    add_days(assessed_on, ACTION_DUE_DAYS),
                    now_iso(),
                    now_iso(),
                ),
            )
            action_ids.append(int(cur.lastrowid or 0))
        store.audit(
            conn,
            actor,
            "assess",
            "welfare_assessment",
            str(assessment_id),
            f"{specimen['code']} grade {grade}",
        )
    row = store.one("SELECT * FROM welfare_assessments WHERE id = ?", (assessment_id,))
    row = require_row(row)
    row["low_domains"] = low_domains
    row["action_ids"] = action_ids
    return row


def list_assessments(
    store: Store,
    *,
    specimen_code: str | None = None,
    grade: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if grade is not None:
        clauses.append("grade = ?")
        params.append(
            validate_choice(grade, ("a", "b", "c", "d", "e"), "grade").upper()
        )
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return store.all(
        f"SELECT * FROM welfare_assessments {where}"  # noqa: S608
        " ORDER BY assessed_on DESC, id DESC LIMIT ?",
        tuple(params),
    )


def overdue_assessments(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Live specimens whose latest assessment is past its next-due date,
    plus live specimens never assessed."""
    as_of = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT sp.code AS specimen_code, sp.species_code,"
        " (SELECT MAX(a.assessed_on) FROM welfare_assessments a"
        "   WHERE a.specimen_code = sp.code) AS last_assessed_on,"
        " (SELECT a.next_due_on FROM welfare_assessments a"
        "   WHERE a.specimen_code = sp.code"
        "   ORDER BY a.assessed_on DESC, a.id DESC LIMIT 1) AS next_due_on,"
        " (SELECT a.grade FROM welfare_assessments a"
        "   WHERE a.specimen_code = sp.code"
        "   ORDER BY a.assessed_on DESC, a.id DESC LIMIT 1) AS last_grade"
        " FROM specimens sp WHERE sp.status IN ('resident', 'quarantine')"
        " ORDER BY sp.code"
    )
    overdue: list[Row] = []
    for row in rows:
        if row["next_due_on"] is None:
            row["reason"] = "never assessed"
            overdue.append(row)
        elif row["next_due_on"] < as_of:
            row["reason"] = "reassessment overdue"
            overdue.append(row)
    return overdue


def add_action(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    title: str,
    due_on: str,
    owner: str = "",
    notes: str = "",
) -> Row:
    specimen = _live_specimen(store, specimen_code)
    due = parse_date(due_on, "due_on")
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO welfare_actions (specimen_code, title, owner, due_on,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                validate_text(title, "title"),
                owner.strip(),
                due,
                optional_text(notes, "notes"),
                now_iso(),
                now_iso(),
            ),
        )
        action_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "welfare_action",
            str(action_id),
            specimen["code"],
        )
    return get_action(store, action_id)


def get_action(store: Store, action_id: int, *, as_of: str | None = None) -> Row:
    row = store.one("SELECT * FROM welfare_actions WHERE id = ?", (action_id,))
    if row is None:
        raise NotFoundError(
            f"welfare action {action_id} does not exist", code="action_not_found"
        )
    row = dict(row)
    row["overdue"] = row["status"] == "open" and row["due_on"] < date_or_today(
        as_of, "as_of"
    )
    return row


def list_actions(
    store: Store,
    *,
    specimen_code: str | None = None,
    status: str | None = None,
    overdue_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    as_of = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "done", "cancelled"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM welfare_actions {where} ORDER BY due_on, id",  # noqa: S608
        tuple(params),
    )
    actions = []
    for row in rows:
        row = dict(row)
        row["overdue"] = row["status"] == "open" and row["due_on"] < as_of
        actions.append(row)
    if overdue_only:
        actions = [a for a in actions if a["overdue"]]
    return actions


def set_action_status(
    store: Store,
    actor: str,
    action_id: int,
    *,
    status: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    action = get_action(store, action_id)
    status = validate_choice(status, ("done", "cancelled"), "status")
    if action["status"] != "open":
        raise ConflictError(
            f"action {action_id} is already {action['status']}",
            code="invalid_transition",
        )
    completed = date_or_today(on, "on") if status == "done" else None
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE welfare_actions SET status = ?, completed_on = ?,"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (
                status,
                completed,
                notes,
                optional_text(notes, "notes"),
                now_iso(),
                action_id,
            ),
        )
        store.audit(conn, actor, f"status:{status}", "welfare_action", str(action_id))
    return get_action(store, action_id)


# -- report -----------------------------------------------------------------------


def welfare_report(store: Store, *, as_of: str | None = None, days: int = 30) -> Row:
    as_of = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(as_of, -(days - 1))
    grades = store.all(
        "SELECT grade, COUNT(*) AS n FROM welfare_assessments"
        " WHERE assessed_on BETWEEN ? AND ? GROUP BY grade",
        (start, as_of),
    )
    averages = store.one(
        "SELECT COALESCE(AVG(nutrition), 0) AS nutrition,"
        " COALESCE(AVG(environment), 0) AS environment,"
        " COALESCE(AVG(health), 0) AS health,"
        " COALESCE(AVG(behavior), 0) AS behavior,"
        " COALESCE(AVG(mental_state), 0) AS mental_state,"
        " COALESCE(AVG(overall), 0) AS overall, COUNT(*) AS n"
        " FROM welfare_assessments WHERE assessed_on BETWEEN ? AND ?",
        (start, as_of),
    )
    averages = require_row(averages)
    stereotypy = store.all(
        "SELECT specimen_code, COUNT(*) AS n FROM behavior_observations"
        " WHERE behavior = 'stereotypy' AND observed_on BETWEEN ? AND ?"
        " GROUP BY specimen_code ORDER BY n DESC",
        (start, as_of),
    )
    items = list_items(store, status="active", as_of=as_of)
    low_engagement = [
        i["code"] for i in items if i["sessions"] >= 3 and i["avg_engagement"] < 2.0
    ]
    return {
        "as_of": as_of,
        "window_days": days,
        "assessments": averages["n"],
        "grades": {r["grade"]: r["n"] for r in grades},
        "domain_averages": {d: round(averages[d], 2) for d in (*DOMAINS, "overall")},
        "overdue_assessments": len(overdue_assessments(store, as_of=as_of)),
        "open_actions": len(list_actions(store, status="open", as_of=as_of)),
        "overdue_actions": len(list_actions(store, overdue_only=True, as_of=as_of)),
        "stereotypy_specimens": [
            {"specimen_code": r["specimen_code"], "observations": r["n"]}
            for r in stereotypy
        ],
        "enrichment_items_active": len(items),
        "enrichment_rotation_due": [i["code"] for i in items if i["rotation_due"]],
        "enrichment_low_engagement": low_engagement,
        "observations_in_window": store.scalar(
            "SELECT COUNT(*) FROM behavior_observations"
            " WHERE observed_on BETWEEN ? AND ?",
            (start, as_of),
        ),
        "indicator": indicator_report(store, as_of=as_of),
    }


# -- indicator profiles, assessments and action plans ---------------------------
#
# The five-domain assessment above is a specimen snapshot. Indicator
# profiles are the scheduled programme around it: a profile fixes how
# five observable indicators (body condition, behaviour, appetite,
# social interaction, environment use) are weighted for one species
# or a named species group, and how often subjects are re-assessed.
# Subjects are individual specimens or a species cohort in one tank
# (the group an aquarist actually scores for schooling fish).
# Assessments are immutable: a correction is a new assessment that
# supersedes the original, which stays on record. A concern or
# critical band automatically opens an action plan; there is only
# ever one live plan per subject, so a further poor assessment
# extends that plan's required actions -- and a critical one
# escalates it and pulls its due date in -- instead of duplicating it.

INDICATORS = (
    "body-condition",
    "behaviour",
    "appetite",
    "social-interaction",
    "environment-use",
)
_INDICATOR_COLUMNS = {
    "body-condition": "body_condition",
    "behaviour": "behaviour",
    "appetite": "appetite",
    "social-interaction": "social_interaction",
    "environment-use": "environment_use",
}
BANDS = ("good", "watch", "concern", "critical")
PLAN_STATUSES = ("open", "in-progress", "resolved", "escalated")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in-progress", "escalated"),
    "in-progress": ("resolved", "escalated"),
    "escalated": ("in-progress",),
    "resolved": (),
}
DEFAULT_ASSESSMENT_INTERVAL_DAYS = 30
PLAN_DUE_DAYS = {"concern": 14, "critical": 7}


def parse_indicator_weights(
    weights: str | dict[str, float] | None,
) -> dict[str, float]:
    """Normalise profile weights; every indicator, positive weight.

    Accepts a mapping or the CLI form
    ``body-condition=2,behaviour=1,...``. Omitted indicators default
    to weight 1, so a profile can emphasise one indicator without
    restating the rest.
    """
    parsed: dict[str, float] = {indicator: 1.0 for indicator in INDICATORS}
    if weights is None or weights == "":
        return parsed
    items: list[tuple[str, object]]
    if isinstance(weights, str):
        items = []
        for part in weights.split(","):
            raw_name, sep, raw = part.partition("=")
            if not sep:
                raise ValidationError(
                    "weights must look like body-condition=2,behaviour=1;"
                    f" got {part.strip()!r}",
                    code="invalid_weights",
                )
            try:
                items.append((raw_name.strip().lower(), float(raw)))
            except ValueError:
                raise ValidationError(
                    f"weight for {raw_name.strip()!r} is not a number",
                    code="invalid_weights",
                ) from None
    else:
        items = [(str(k).strip().lower(), v) for k, v in weights.items()]
    seen: set[str] = set()
    for indicator_name, raw_value in items:
        if indicator_name not in INDICATORS:
            raise ValidationError(
                f"unknown indicator {indicator_name!r}; expected one of"
                f" {', '.join(INDICATORS)}",
                code="invalid_weights",
            )
        if indicator_name in seen:
            raise ValidationError(
                f"indicator {indicator_name} is weighted twice",
                code="invalid_weights",
            )
        seen.add(indicator_name)
        if isinstance(raw_value, bool) or not isinstance(raw_value, int | float):
            raise ValidationError(
                f"weight for {indicator_name} must be a number",
                code="invalid_weights",
            )
        parsed[indicator_name] = validate_float(
            float(raw_value),
            f"weight[{indicator_name}]",
            minimum=0.01,
            maximum=10.0,
        )
    return parsed


def indicator_weighted_score(
    scores: dict[str, int], weights: dict[str, float]
) -> float:
    """Weighted mean indicator score, 1.0-5.0, weights normalised."""
    total_weight = sum(weights[indicator] for indicator in INDICATORS)
    return round(
        sum(scores[indicator] * weights[indicator] for indicator in INDICATORS)
        / total_weight,
        2,
    )


def indicator_band(weighted_score: float, scores: dict[str, int]) -> str:
    """Band for a weighted score; any indicator at 1 caps at concern.

    A single collapsed indicator (an animal not eating, say) is a
    welfare problem however good the rest looks, so it must open an
    action plan rather than average away.
    """
    if weighted_score >= 4.2:
        band = "good"
    elif weighted_score >= 3.4:
        band = "watch"
    elif weighted_score >= 2.6:
        band = "concern"
    else:
        band = "critical"
    if min(scores.values()) <= 1 and band in ("good", "watch"):
        band = "concern"
    return band


def _profile_row(store: Store, code: str) -> Row:
    code = validate_code(code, "profile code")
    row = store.one("SELECT * FROM welfare_profiles WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"welfare profile {code} does not exist", code="profile_not_found"
        )
    return row


def _enrich_profile(store: Store, profile: Row) -> Row:
    profile = dict(profile)
    weights = {
        str(row["indicator"]): float(row["weight"])
        for row in store.all(
            "SELECT indicator, weight FROM welfare_profile_indicators"
            " WHERE profile_code = ?",
            (profile["code"],),
        )
    }
    profile["weights"] = {
        indicator: weights.get(indicator, 1.0) for indicator in INDICATORS
    }
    profile["assessments"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM welfare_indicator_assessments"
            " WHERE profile_code = ?",
            (profile["code"],),
        )
        or 0
    )
    return profile


def create_profile(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    species_code: str | None = None,
    group_label: str = "",
    weights: str | dict[str, float] | None = None,
    assessment_interval_days: int = DEFAULT_ASSESSMENT_INTERVAL_DAYS,
    notes: str = "",
) -> Row:
    """Create a welfare indicator profile for a species or group.

    Exactly one of ``species_code`` / ``group_label`` names what the
    profile covers, and only one active profile may cover the same
    species or group -- two cadences for one animal is how
    assessments quietly stop happening.
    """
    code = validate_code(code, "profile code")
    name = validate_text(name, "name", max_len=160)
    group_label = optional_text(group_label, "group_label", max_len=120)
    if bool(species_code) == bool(group_label):
        raise ValidationError(
            "a profile covers exactly one of a species or a species group",
            code="profile_scope",
        )
    species = species_mod.get_species(store, species_code) if species_code else None
    parsed_weights = parse_indicator_weights(weights)
    interval = validate_int(
        assessment_interval_days,
        "assessment_interval_days",
        minimum=1,
        maximum=365,
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM welfare_profiles WHERE code = ?", (code,)):
        raise ConflictError(
            f"welfare profile {code} already exists", code="already_exists"
        )
    clash = store.one(
        "SELECT code FROM welfare_profiles WHERE status = 'active'"
        " AND ((? IS NOT NULL AND species_code = ?)"
        "      OR (? != '' AND lower(group_label) = lower(?)))",
        (
            species["code"] if species else None,
            species["code"] if species else None,
            group_label,
            group_label,
        ),
    )
    if clash is not None:
        raise ConflictError(
            f"active profile {clash['code']} already covers this"
            " species/group; retire it first",
            code="active_profile_exists",
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO welfare_profiles (code, name, species_code,"
            " group_label, assessment_interval_days, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                species["code"] if species else None,
                group_label,
                interval,
                notes,
                now,
                now,
            ),
        )
        for indicator in INDICATORS:
            conn.execute(
                "INSERT INTO welfare_profile_indicators (profile_code,"
                " indicator, weight, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (code, indicator, parsed_weights[indicator], now, now),
            )
        store.audit(
            conn,
            actor,
            "create",
            "welfare_profile",
            code,
            species["code"] if species else group_label,
        )
    return get_profile(store, code)


def get_profile(store: Store, code: str) -> Row:
    return _enrich_profile(store, _profile_row(store, code))


def list_profiles(
    store: Store,
    *,
    status: str | None = None,
    species_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(validate_code(species_code, "species code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM welfare_profiles {where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_enrich_profile(store, row) for row in rows]


def retire_profile(store: Store, actor: str, code: str, *, reason: str = "") -> Row:
    profile = _profile_row(store, code)
    if profile["status"] == "retired":
        raise ConflictError(
            f"welfare profile {profile['code']} is already retired",
            code="invalid_transition",
        )
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE welfare_profiles SET status = 'retired',"
            " status_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), profile["code"]),
        )
        store.audit(conn, actor, "retire", "welfare_profile", profile["code"], reason)
    return get_profile(store, profile["code"])


def _resolve_subject(
    store: Store,
    *,
    subject_kind: str,
    specimen_code: str | None,
    species_code: str | None,
    tank_code: str | None,
) -> Row:
    """Validate an assessment subject and describe it uniformly."""
    subject_kind = validate_choice(subject_kind, ("specimen", "group"), "subject_kind")
    if subject_kind == "specimen":
        if not specimen_code or species_code or tank_code:
            raise ValidationError(
                "a specimen subject takes --specimen only",
                code="subject_shape",
            )
        specimen = _live_specimen(store, specimen_code)
        return {
            "subject_kind": "specimen",
            "specimen_code": specimen["code"],
            "species_code": None,
            "tank_code": None,
            "effective_species_code": specimen["species_code"],
            "effective_tank_code": specimen["tank_code"],
            "quantity": int(specimen["quantity"]),
            "subject_label": specimen["code"],
        }
    if specimen_code or not species_code or not tank_code:
        raise ValidationError(
            "a group subject takes --species and --tank",
            code="subject_shape",
        )
    species = species_mod.get_species(store, species_code)
    tank = tanks_mod.get_tank(store, tank_code)
    quantity = int(
        store.scalar(
            "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
            " WHERE species_code = ? AND tank_code = ?"
            " AND status IN ('resident', 'quarantine')",
            (species["code"], tank["code"]),
        )
        or 0
    )
    if quantity <= 0:
        raise ConflictError(
            f"no live {species['code']} in tank {tank['code']} to assess",
            code="group_empty",
        )
    return {
        "subject_kind": "group",
        "specimen_code": None,
        "species_code": species["code"],
        "tank_code": tank["code"],
        "effective_species_code": species["code"],
        "effective_tank_code": tank["code"],
        "quantity": quantity,
        "subject_label": f"{species['code']}@{tank['code']}",
    }


def _subject_key(row: Row) -> tuple[object, ...]:
    return (
        row["subject_kind"],
        row["specimen_code"],
        row["species_code"],
        row["tank_code"],
    )


def _assessment_row(store: Store, code: str) -> Row:
    code = validate_code(code, "assessment code")
    row = store.one(
        "SELECT * FROM welfare_indicator_assessments WHERE code = ?", (code,)
    )
    if row is None:
        raise NotFoundError(
            f"indicator assessment {code} does not exist",
            code="assessment_not_found",
        )
    return row


def _enrich_assessment(store: Store, row: Row) -> Row:
    row = dict(row)
    row["scores"] = {
        indicator: int(row[_INDICATOR_COLUMNS[indicator]]) for indicator in INDICATORS
    }
    superseder = store.one(
        "SELECT code FROM welfare_indicator_assessments" " WHERE supersedes_code = ?",
        (row["code"],),
    )
    row["superseded_by_code"] = superseder["code"] if superseder else None
    if row["subject_kind"] == "specimen":
        row["subject_label"] = row["specimen_code"]
    else:
        row["subject_label"] = f"{row['species_code']}@{row['tank_code']}"
    plan = store.one(
        "SELECT code, status FROM welfare_action_plans"
        " WHERE last_assessment_code = ? OR assessment_code = ?"
        " ORDER BY created_at DESC, code DESC LIMIT 1",
        (row["code"], row["code"]),
    )
    row["action_plan_code"] = plan["code"] if plan else None
    row["action_plan_status"] = plan["status"] if plan else None
    return row


def get_indicator_assessment(store: Store, code: str) -> Row:
    return _enrich_assessment(store, _assessment_row(store, code))


def list_indicator_assessments(
    store: Store,
    *,
    profile_code: str | None = None,
    specimen_code: str | None = None,
    band: str | None = None,
    include_superseded: bool = True,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if profile_code is not None:
        clauses.append("profile_code = ?")
        params.append(validate_code(profile_code, "profile code"))
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if band is not None:
        clauses.append("band = ?")
        params.append(validate_choice(band, BANDS, "band"))
    if not include_superseded:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM welfare_indicator_assessments s"
            " WHERE s.supersedes_code = welfare_indicator_assessments.code)"
        )
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    rows = store.all(
        f"SELECT * FROM welfare_indicator_assessments {where}"  # noqa: S608
        " ORDER BY assessed_on DESC, code DESC LIMIT ?",
        tuple(params),
    )
    return [_enrich_assessment(store, row) for row in rows]


def _default_required_actions(scores: dict[str, int], band: str) -> str:
    low = [indicator for indicator in INDICATORS if scores[indicator] <= 2]
    if not low:
        low = [min(INDICATORS, key=lambda indicator: scores[indicator])]
    lines = [
        f"Improve {indicator.replace('-', ' ')} (scored {scores[indicator]}/5)"
        for indicator in low
    ]
    lines.append(f"Re-assess and record the outcome ({band} band)")
    return "; ".join(lines)


def _new_plan_code(store: Store, assessment_code: str) -> str:
    base = f"WP-{assessment_code}"[:32].rstrip("-")
    candidate = base
    counter = 2
    while store.one(
        "SELECT code FROM welfare_action_plans WHERE code = ?", (candidate,)
    ):
        suffix = f"-{counter}"
        candidate = base[: 32 - len(suffix)] + suffix
        counter += 1
    return candidate


def record_indicator_assessment(
    store: Store,
    actor: str,
    *,
    code: str,
    profile_code: str,
    assessor_code: str,
    body_condition: int,
    behaviour: int,
    appetite: int,
    social_interaction: int,
    environment_use: int,
    subject_kind: str = "specimen",
    specimen_code: str | None = None,
    species_code: str | None = None,
    tank_code: str | None = None,
    on: str | None = None,
    supersedes_code: str | None = None,
    plan_owner_code: str | None = None,
    plan_due_days: int | None = None,
    required_actions: str = "",
    notes: str = "",
) -> Row:
    """Record an immutable indicator assessment for a subject.

    The assessor (and any plan owner) must be an active keeper, the
    subject must be alive, and a species profile only assesses its
    own species. A concern/critical band opens the subject's action
    plan, or extends/escalates the live one. ``supersedes_code``
    corrects an earlier assessment of the same subject under the
    same profile without rewriting it.
    """
    code = validate_code(code, "assessment code")
    profile = get_profile(store, profile_code)
    if profile["status"] != "active":
        raise ConflictError(
            f"welfare profile {profile['code']} is retired",
            code="profile_retired",
        )
    assessor = keepers.require_active_keeper(store, assessor_code, "assess welfare")
    owner = (
        keepers.require_active_keeper(store, plan_owner_code, "own a welfare plan")
        if plan_owner_code
        else assessor
    )
    subject = _resolve_subject(
        store,
        subject_kind=subject_kind,
        specimen_code=specimen_code,
        species_code=species_code,
        tank_code=tank_code,
    )
    if (
        profile["species_code"]
        and profile["species_code"] != subject["effective_species_code"]
    ):
        raise ConflictError(
            f"profile {profile['code']} covers {profile['species_code']},"
            f" not {subject['effective_species_code']}",
            code="profile_species_mismatch",
        )
    scores = {
        "body-condition": validate_int(
            body_condition, "body_condition", minimum=1, maximum=5
        ),
        "behaviour": validate_int(behaviour, "behaviour", minimum=1, maximum=5),
        "appetite": validate_int(appetite, "appetite", minimum=1, maximum=5),
        "social-interaction": validate_int(
            social_interaction, "social_interaction", minimum=1, maximum=5
        ),
        "environment-use": validate_int(
            environment_use, "environment_use", minimum=1, maximum=5
        ),
    }
    assessed_on = date_or_today(on, "on")
    if assessed_on > date_or_today(None, "on"):
        raise ValidationError(
            "an assessment cannot be dated in the future", code="date_order"
        )
    if store.one(
        "SELECT code FROM welfare_indicator_assessments WHERE code = ?", (code,)
    ):
        raise ConflictError(
            f"indicator assessment {code} already exists", code="already_exists"
        )
    supersedes: Row | None = None
    if supersedes_code:
        supersedes = _assessment_row(store, supersedes_code)
        if supersedes["code"] == code:
            raise ValidationError(
                "an assessment cannot supersede itself", code="supersede_self"
            )
        if _subject_key(supersedes) != _subject_key(subject) or (
            supersedes["profile_code"] != profile["code"]
        ):
            raise ConflictError(
                "a superseding assessment must keep the original"
                " subject and profile",
                code="supersede_mismatch",
            )
        if assessed_on < str(supersedes["assessed_on"]):
            raise ValidationError(
                "a superseding assessment cannot predate the original",
                code="date_order",
            )
        already = store.one(
            "SELECT code FROM welfare_indicator_assessments"
            " WHERE supersedes_code = ?",
            (supersedes["code"],),
        )
        if already is not None:
            raise ConflictError(
                f"assessment {supersedes['code']} is already superseded"
                f" by {already['code']}",
                code="already_superseded",
            )
    weights = profile["weights"]
    weighted = indicator_weighted_score(scores, weights)
    band = indicator_band(weighted, scores)
    due_days = (
        validate_int(plan_due_days, "plan_due_days", minimum=1, maximum=90)
        if plan_due_days is not None
        else PLAN_DUE_DAYS.get(band, 14)
    )
    actions_text = optional_text(required_actions, "required_actions", max_len=1000)
    if band in ("concern", "critical") and not actions_text:
        actions_text = _default_required_actions(scores, band)
    notes = optional_text(notes, "notes")
    now = now_iso()
    plan_code: str | None = None
    plan_action: str | None = None
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO welfare_indicator_assessments (code, profile_code,"
            " subject_kind, specimen_code, species_code, tank_code,"
            " assessed_on, assessor_code, body_condition, behaviour,"
            " appetite, social_interaction, environment_use,"
            " weighted_score, band, supersedes_code, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?)",
            (
                code,
                profile["code"],
                subject["subject_kind"],
                subject["specimen_code"],
                subject["species_code"],
                subject["tank_code"],
                assessed_on,
                assessor["code"],
                scores["body-condition"],
                scores["behaviour"],
                scores["appetite"],
                scores["social-interaction"],
                scores["environment-use"],
                weighted,
                band,
                supersedes["code"] if supersedes else None,
                notes,
                now,
                now,
            ),
        )
        if band in ("concern", "critical"):
            live_plan = conn.execute(
                "SELECT * FROM welfare_action_plans"
                " WHERE subject_kind = ?"
                " AND COALESCE(specimen_code, '') = COALESCE(?, '')"
                " AND COALESCE(species_code, '') = COALESCE(?, '')"
                " AND COALESCE(tank_code, '') = COALESCE(?, '')"
                " AND status IN ('open', 'in-progress', 'escalated')",
                (
                    subject["subject_kind"],
                    subject["specimen_code"],
                    subject["species_code"],
                    subject["tank_code"],
                ),
            ).fetchone()
            if live_plan is None:
                plan_code = _new_plan_code(store, code)
                conn.execute(
                    "INSERT INTO welfare_action_plans (code,"
                    " assessment_code, last_assessment_code, subject_kind,"
                    " specimen_code, species_code, tank_code, owner_code,"
                    " status, opened_on, due_on, required_actions,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?,"
                    " ?, ?, 'open', ?, ?, ?, ?, ?)",
                    (
                        plan_code,
                        code,
                        code,
                        subject["subject_kind"],
                        subject["specimen_code"],
                        subject["species_code"],
                        subject["tank_code"],
                        owner["code"],
                        assessed_on,
                        add_days(assessed_on, due_days),
                        actions_text,
                        now,
                        now,
                    ),
                )
                plan_action = "created"
            else:
                plan_code = str(live_plan["code"])
                escalate = band == "critical"
                new_status = "escalated" if escalate else live_plan["status"]
                candidate_due = add_days(assessed_on, due_days)
                new_due = (
                    min(str(live_plan["due_on"]), candidate_due)
                    if escalate
                    else live_plan["due_on"]
                )
                conn.execute(
                    "UPDATE welfare_action_plans SET status = ?,"
                    " due_on = ?, required_actions = required_actions"
                    " || ?, last_assessment_code = ?,"
                    " escalation_count = escalation_count + ?,"
                    " updated_at = ? WHERE code = ?",
                    (
                        new_status,
                        new_due,
                        f"\n[{assessed_on} {band}] {actions_text}",
                        code,
                        1 if escalate else 0,
                        now,
                        plan_code,
                    ),
                )
                plan_action = "escalated" if escalate else "extended"
        store.audit(
            conn,
            actor,
            "indicator-assess",
            "welfare_indicator_assessment",
            code,
            f"{subject['subject_label']} {band} {weighted:g}",
        )
    result = get_indicator_assessment(store, code)
    result["quantity"] = subject["quantity"]
    result["plan_action"] = plan_action
    if plan_code is not None:
        result["action_plan_code"] = plan_code
    return result


def _plan_row(store: Store, code: str) -> Row:
    code = validate_code(code, "plan code")
    row = store.one("SELECT * FROM welfare_action_plans WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"welfare action plan {code} does not exist", code="plan_not_found"
        )
    return row


def _enrich_plan(store: Store, row: Row, *, as_of: str) -> Row:
    row = dict(row)
    row["subject_label"] = (
        row["specimen_code"]
        if row["subject_kind"] == "specimen"
        else f"{row['species_code']}@{row['tank_code']}"
    )
    row["overdue"] = row["status"] != "resolved" and str(row["due_on"]) < as_of
    row["days_overdue"] = (
        days_between(str(row["due_on"]), as_of) if row["overdue"] else 0
    )
    return row


def get_action_plan(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _enrich_plan(
        store, _plan_row(store, code), as_of=date_or_today(as_of, "as_of")
    )


def list_action_plans(
    store: Store,
    *,
    status: str | None = None,
    owner_code: str | None = None,
    overdue_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PLAN_STATUSES, "status"))
    if owner_code is not None:
        clauses.append("owner_code = ?")
        params.append(validate_code(owner_code, "owner code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM welfare_action_plans {where}"  # noqa: S608
        " ORDER BY due_on, code",
        tuple(params),
    )
    plans = [_enrich_plan(store, row, as_of=day) for row in rows]
    if overdue_only:
        plans = [plan for plan in plans if plan["overdue"]]
    return plans


def assign_action_plan(store: Store, actor: str, code: str, *, owner_code: str) -> Row:
    plan = _plan_row(store, code)
    if plan["status"] == "resolved":
        raise ConflictError(
            f"plan {plan['code']} is resolved", code="invalid_transition"
        )
    owner = keepers.require_active_keeper(store, owner_code, "own a welfare plan")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE welfare_action_plans SET owner_code = ?,"
            " updated_at = ? WHERE code = ?",
            (owner["code"], now_iso(), plan["code"]),
        )
        store.audit(
            conn, actor, "assign", "welfare_action_plan", plan["code"], owner["code"]
        )
    return get_action_plan(store, plan["code"])


def set_action_plan_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    outcome: str = "",
    reason: str = "",
    on: str | None = None,
) -> Row:
    """Walk a plan open -> in-progress -> resolved, or escalate it.

    Resolving needs a recorded outcome and must pass through
    in-progress (an escalated plan returns to in-progress first);
    escalating needs a reason.
    """
    plan = _plan_row(store, code)
    status = validate_choice(status, PLAN_STATUSES, "status")
    current = str(plan["status"])
    if status not in PLAN_TRANSITIONS[current]:
        raise ConflictError(
            f"plan {plan['code']} cannot go from {current} to {status}",
            code="invalid_transition",
        )
    outcome = optional_text(outcome, "outcome", max_len=1000)
    reason = optional_text(reason, "reason", max_len=1000)
    if status == "resolved" and not outcome:
        raise ValidationError(
            "resolving a welfare plan needs an outcome", code="outcome_required"
        )
    if status == "escalated" and not reason:
        raise ValidationError(
            "escalating a welfare plan needs a reason", code="reason_required"
        )
    day = date_or_today(on, "on")
    if day < str(plan["opened_on"]):
        raise ValidationError(
            "plan status cannot predate the plan opening", code="date_order"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE welfare_action_plans SET status = ?,"
            " outcome = CASE WHEN ? != '' THEN ? ELSE outcome END,"
            " status_reason = CASE WHEN ? != '' THEN ?"
            " ELSE status_reason END,"
            " resolved_on = CASE WHEN ? = 'resolved' THEN ?"
            " ELSE resolved_on END,"
            " escalation_count = escalation_count"
            " + CASE WHEN ? = 'escalated' THEN 1 ELSE 0 END,"
            " updated_at = ? WHERE code = ?",
            (
                status,
                outcome,
                outcome,
                reason,
                reason,
                status,
                day,
                status,
                now_iso(),
                plan["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            f"status:{status}",
            "welfare_action_plan",
            plan["code"],
            outcome or reason,
        )
    return get_action_plan(store, plan["code"], as_of=day)


def _latest_indicator_assessments(store: Store) -> list[Row]:
    """Latest non-superseded assessment per subject."""
    rows = store.all(
        "SELECT a.* FROM welfare_indicator_assessments a"
        " WHERE NOT EXISTS (SELECT 1 FROM welfare_indicator_assessments s"
        "                   WHERE s.supersedes_code = a.code)"
        " ORDER BY a.assessed_on, a.created_at, a.code"
    )
    latest: dict[tuple[object, ...], Row] = {}
    for row in rows:
        latest[_subject_key(row)] = row
    return list(latest.values())


def welfare_due(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Overdue plans plus subjects whose re-assessment is due.

    A live specimen covered by an active species profile is due
    when its latest indicator assessment is older than the profile
    interval (or it has never been assessed and the interval since
    acquisition has elapsed). A previously assessed group cohort is
    due on the same rule under its assessment's profile.
    """
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for plan in list_action_plans(store, as_of=day):
        if plan["status"] != "resolved" and str(plan["due_on"]) <= day:
            due.append(
                {
                    "code": plan["code"],
                    "kind": "overdue-plan" if plan["overdue"] else "plan-due",
                    "subject_label": plan["subject_label"],
                    "due_on": plan["due_on"],
                    "days_overdue": plan["days_overdue"],
                    "detail": f"plan {plan['status']}, owner {plan['owner_code']}",
                }
            )
    latest = {_subject_key(row): row for row in _latest_indicator_assessments(store)}
    specimens_due = store.all(
        "SELECT sp.code AS specimen_code, sp.species_code,"
        " sp.acquired_on, p.code AS profile_code,"
        " p.assessment_interval_days AS interval_days"
        " FROM specimens sp"
        " JOIN welfare_profiles p ON p.species_code = sp.species_code"
        " AND p.status = 'active'"
        " WHERE sp.status IN ('resident', 'quarantine') ORDER BY sp.code"
    )
    for row in specimens_due:
        last = latest.get(("specimen", row["specimen_code"], None, None))
        base = str(last["assessed_on"]) if last else str(row["acquired_on"])
        due_on = add_days(base, int(row["interval_days"]))
        if due_on <= day:
            due.append(
                {
                    "code": row["specimen_code"],
                    "kind": "assessment-due" if last else "never-assessed",
                    "subject_label": row["specimen_code"],
                    "due_on": due_on,
                    "days_overdue": max(0, days_between(due_on, day)),
                    "detail": f"profile {row['profile_code']},"
                    f" last assessed {last['assessed_on'] if last else 'never'}",
                }
            )
    for row in latest.values():
        if row["subject_kind"] != "group":
            continue
        profile = store.one(
            "SELECT * FROM welfare_profiles WHERE code = ? AND status = 'active'",
            (row["profile_code"],),
        )
        if profile is None:
            continue
        due_on = add_days(
            str(row["assessed_on"]), int(profile["assessment_interval_days"])
        )
        if due_on <= day:
            label = f"{row['species_code']}@{row['tank_code']}"
            due.append(
                {
                    "code": label,
                    "kind": "assessment-due",
                    "subject_label": label,
                    "due_on": due_on,
                    "days_overdue": max(0, days_between(due_on, day)),
                    "detail": f"profile {profile['code']},"
                    f" last assessed {row['assessed_on']}",
                }
            )
    due.sort(key=lambda item: (str(item["due_on"]), str(item["code"])))
    return due


def indicator_report(store: Store, *, as_of: str | None = None) -> Row:
    """Bands by tank/exhibit, overdue plans and assessment coverage."""
    day = date_or_today(as_of, "as_of")
    latest = _latest_indicator_assessments(store)
    by_tank: dict[str, dict[str, int]] = {}
    by_exhibit: dict[str, dict[str, int]] = {}
    bands: dict[str, int] = {band: 0 for band in BANDS}
    for row in latest:
        bands[str(row["band"])] += 1
        if row["subject_kind"] == "specimen":
            place = store.one(
                "SELECT sp.tank_code, t.exhibit_code FROM specimens sp"
                " LEFT JOIN tanks t ON t.code = sp.tank_code"
                " WHERE sp.code = ?",
                (row["specimen_code"],),
            )
        else:
            place = store.one(
                "SELECT code AS tank_code, exhibit_code FROM tanks WHERE code = ?",
                (row["tank_code"],),
            )
        tank_code = str(place["tank_code"]) if place and place["tank_code"] else "-"
        exhibit_code = (
            str(place["exhibit_code"]) if place and place["exhibit_code"] else "-"
        )
        for rollup, key in ((by_tank, tank_code), (by_exhibit, exhibit_code)):
            bucket = rollup.setdefault(key, {band: 0 for band in BANDS})
            bucket[str(row["band"])] += 1
    plans = list_action_plans(store, as_of=day)
    overdue_plans = [plan for plan in plans if plan["overdue"]]
    live = store.all(
        "SELECT sp.code, sp.species_code FROM specimens sp"
        " WHERE sp.status IN ('resident', 'quarantine')"
    )
    profile_by_species = {
        str(row["species_code"]): row
        for row in store.all(
            "SELECT * FROM welfare_profiles WHERE status = 'active'"
            " AND species_code IS NOT NULL"
        )
    }
    latest_by_specimen = {
        str(row["specimen_code"]): row
        for row in latest
        if row["subject_kind"] == "specimen"
    }
    covered = 0
    current = 0
    for specimen in live:
        profile = profile_by_species.get(str(specimen["species_code"]))
        if profile is None:
            continue
        covered += 1
        last = latest_by_specimen.get(str(specimen["code"]))
        if (
            last is not None
            and add_days(
                str(last["assessed_on"]), int(profile["assessment_interval_days"])
            )
            > day
        ):
            current += 1
    return {
        "as_of": day,
        "subjects_assessed": len(latest),
        "bands": bands,
        "bands_by_tank": by_tank,
        "bands_by_exhibit": by_exhibit,
        "plans_by_status": {
            status: sum(1 for plan in plans if plan["status"] == status)
            for status in PLAN_STATUSES
        },
        "overdue_plans": [plan["code"] for plan in overdue_plans],
        "coverage": {
            "live_specimens": len(live),
            "with_active_profile": covered,
            "assessed_within_interval": current,
            "coverage_percent": percent(current, covered),
        },
        "due_count": len(welfare_due(store, as_of=day)),
    }
