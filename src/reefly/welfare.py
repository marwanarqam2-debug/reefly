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
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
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


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _add_days(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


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
    observed_on = _date_or_today(on, "on")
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
    assert row is not None  # noqa: S101 - just inserted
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
    end = _date_or_today(as_of, "as_of")
    start = _add_days(end, -(days - 1))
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
    row["next_rotation_on"] = _add_days(row["last_rotated_on"], row["rotation_days"])
    row["rotation_due"] = row["status"] == "active" and row["next_rotation_on"] <= as_of
    stats = store.one(
        "SELECT COUNT(*) AS sessions, COALESCE(AVG(engagement), 0) AS avg_eng"
        " FROM enrichment_sessions WHERE item_code = ?",
        (row["code"],),
    )
    assert stats is not None  # noqa: S101 - aggregate always returns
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
    return _enrich_item(store, row, as_of=_date_or_today(as_of, "as_of"))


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
    introduced = _date_or_today(introduced_on, "introduced_on")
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
    as_of = _date_or_today(as_of, "as_of")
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
    rotated_on = _date_or_today(on, "on")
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
    session_on = _date_or_today(on, "on")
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
    assert row is not None  # noqa: S101 - just inserted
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
    assessed_on = _date_or_today(on, "on")
    overall = welfare_overall(scores)
    grade = welfare_grade(overall, scores)
    next_due = _add_days(assessed_on, REASSESS_DAYS[grade])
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
                    _add_days(assessed_on, ACTION_DUE_DAYS),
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
    assert row is not None  # noqa: S101 - just inserted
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
    as_of = _date_or_today(as_of, "as_of")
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
    row["overdue"] = row["status"] == "open" and row["due_on"] < _date_or_today(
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
    as_of = _date_or_today(as_of, "as_of")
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
    completed = _date_or_today(on, "on") if status == "done" else None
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
    as_of = _date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = _add_days(as_of, -(days - 1))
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
    assert averages is not None  # noqa: S101 - aggregate always returns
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
    }
