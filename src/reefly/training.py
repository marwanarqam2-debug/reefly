"""Animal training: behaviours, plans, steps and sessions.

Positive-reinforcement training is husbandry, not entertainment: a
behaviour in the catalogue (stationing, voluntary blood draw, crate
entry, recall) is taught to one specimen through a plan of ordered
steps, each step passed only when the animal meets the plan's
criterion over consecutive completed sessions. The rules that make
this more than a session log:

* A behaviour may be species-specific; a plan for the wrong species
  is refused, as is a second live plan for the same specimen and
  behaviour, a retired behaviour, a non-resident specimen
  (quarantine, deceased, transferred out) and a trainer who is not
  an active keeper in a training role.
* Sessions are welfare-capped: at most three sessions and ninety
  minutes per specimen per day across all its plans, and neither
  the trainer nor the specimen can be in two sessions at once.
* Food rewards come out of the shared feed stock, may not be
  expired on the session date, and are only given for completed
  sessions -- a refused session earns no reward.
* Progression is earned, never declared: the last
  ``sessions_to_advance`` completed sessions on the current step
  must all meet the criterion before the step passes, and passing
  the final step masters the plan. Three consecutive completed
  sessions below 50% flag the plan ``needs_review``; a named review
  then continues, regresses one step, or pauses the plan, with a
  reason. Sessions on a paused, mastered or ended plan are refused.
"""

from __future__ import annotations

import sqlite3

from reefly import feeding, keepers, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
    now_iso,
    optional_text,
    parse_time_minutes,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

BEHAVIOR_CATEGORIES = (
    "husbandry",
    "medical",
    "enrichment",
    "show",
    "safety",
    "research",
)
BEHAVIOR_STATUSES = ("active", "retired")
PLAN_STATUSES = ("active", "paused", "mastered", "ended")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "mastered": (),
    "ended": (),
}
SESSION_OUTCOMES = ("completed", "aborted", "refused")
REVIEW_DECISIONS = ("continue", "regress", "pause")
# Roles that may train animals; educators and technicians may not.
TRAINER_ROLES = ("keeper", "senior-keeper", "diver", "vet-tech", "manager")
# Welfare rails: training is enrichment, not a shift.
MAX_SESSIONS_PER_DAY = 3
MAX_MINUTES_PER_DAY = 90
MAX_REWARD_GRAMS = 500.0
# Three completed sessions in a row under this flag a plan for review.
REVIEW_STREAK = 3
REVIEW_BELOW_PERCENT = 50.0
DEFAULT_STEPS = ("Acquisition", "Generalisation")


def _require_trainer(store: Store, code: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot"
            " train animals",
            code="keeper_not_active",
        )
    if keeper["role"] not in TRAINER_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; training"
            f" needs one of {', '.join(TRAINER_ROLES)}",
            code="trainer_role",
        )
    return keeper


def _require_resident(store: Store, code: str) -> Row:
    specimen = specimens.get_specimen(store, code)
    if specimen["status"] != "resident":
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['status']}; only"
            " resident animals train",
            code="specimen_not_resident",
        )
    return specimen


# -- behaviour catalogue ------------------------------------------------------


def get_behavior(store: Store, code: str) -> Row:
    code = validate_code(code, "behavior code")
    row = store.one("SELECT * FROM training_behaviors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"training behavior {code} does not exist",
            code="behavior_not_found",
        )
    row = dict(row)
    counts = require_row(
        store.one(
            "SELECT"
            " SUM(status IN ('active', 'paused')) AS live,"
            " SUM(status = 'mastered') AS mastered"
            " FROM training_plans WHERE behavior_code = ?",
            (code,),
        )
    )
    row["live_plans"] = int(counts["live"] or 0)
    row["mastered_plans"] = int(counts["mastered"] or 0)
    return row


def create_behavior(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    species_code: str | None = None,
    cue: str = "",
    difficulty: int = 3,
    notes: str = "",
) -> Row:
    code = validate_code(code, "behavior code")
    name = validate_text(name, "name")
    category = validate_choice(category, BEHAVIOR_CATEGORIES, "category")
    difficulty = validate_int(difficulty, "difficulty", minimum=1, maximum=5)
    cue = optional_text(cue, "cue", max_len=200)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        species = None
        if species_code:
            row = store.one(
                "SELECT code FROM species WHERE code = ?",
                (validate_code(species_code, "species code"),),
            )
            if row is None:
                raise NotFoundError(
                    f"species {species_code} does not exist",
                    code="species_not_found",
                )
            species = str(row["code"])
        if conn.execute(
            "SELECT 1 FROM training_behaviors WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"training behavior {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO training_behaviors (code, name, category,"
            " species_code, cue, difficulty, status, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (code, name, category, species, cue, difficulty, notes, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "create",
            "training_behavior",
            code,
            f"{category} difficulty {difficulty}"
            + (f" for {species}" if species else " (any species)"),
        )
    return get_behavior(store, code)


def list_behaviors(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    species_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, BEHAVIOR_STATUSES, "status"))
    if category:
        clauses.append("category = ?")
        params.append(validate_choice(category, BEHAVIOR_CATEGORIES, "category"))
    if species_code:
        clauses.append("(species_code = ? OR species_code IS NULL)")
        params.append(validate_code(species_code, "species code"))
    sql = "SELECT code FROM training_behaviors"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category, code"
    return [get_behavior(store, str(r["code"])) for r in store.all(sql, tuple(params))]


def retire_behavior(store: Store, actor: str, code: str, *, reason: str = "") -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        behavior = get_behavior(store, code)
        if behavior["status"] == "retired":
            raise ConflictError(
                f"training behavior {code} is already retired",
                code="invalid_transition",
            )
        if int(behavior["live_plans"]):
            raise ConflictError(
                f"training behavior {code} still has"
                f" {behavior['live_plans']} live plan(s); end or master"
                " them before retiring it",
                code="behavior_in_use",
            )
        conn.execute(
            "UPDATE training_behaviors SET status = 'retired',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), behavior["code"]),
        )
        store.audit(
            conn, actor, "retire", "training_behavior", str(behavior["code"]), reason
        )
    return get_behavior(store, code)


# -- plans --------------------------------------------------------------------


def _steps(store: Store, plan_code: str) -> list[Row]:
    return store.all(
        "SELECT * FROM training_steps WHERE plan_code = ? ORDER BY seq",
        (plan_code,),
    )


def _plan_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    reference = date_or_today(as_of, "as_of")
    steps = _steps(store, str(row["code"]))
    row["steps"] = steps
    row["total_steps"] = len(steps)
    row["passed_steps"] = sum(1 for s in steps if s["status"] == "passed")
    current = next((s for s in steps if s["status"] == "current"), None)
    row["current_step_title"] = current["title"] if current else None
    row["progress_percent"] = percent(row["passed_steps"], len(steps))
    stats = require_row(
        store.one(
            "SELECT COUNT(*) AS sessions,"
            " SUM(outcome = 'completed') AS completed,"
            " COALESCE(SUM(trials), 0) AS trials,"
            " COALESCE(SUM(successes), 0) AS successes,"
            " COALESCE(SUM(reward_grams), 0) AS reward_grams"
            " FROM training_sessions WHERE plan_code = ?",
            (row["code"],),
        )
    )
    row["session_count"] = int(stats["sessions"] or 0)
    row["completed_sessions"] = int(stats["completed"] or 0)
    row["trial_count"] = int(stats["trials"] or 0)
    row["success_percent"] = (
        round(100.0 * int(stats["successes"]) / int(stats["trials"]), 1)
        if int(stats["trials"] or 0)
        else None
    )
    row["reward_grams_total"] = round(float(stats["reward_grams"] or 0), 1)
    row["overdue_days"] = (
        max(0, days_between(str(row["next_due_on"]), reference))
        if row["status"] == "active"
        else 0
    )
    row["due"] = bool(row["status"] == "active" and row["next_due_on"] <= reference)
    return row


def _raw_plan(store: Store, code: str) -> Row:
    code = validate_code(code, "plan code")
    row = store.one(
        "SELECT p.*, sp.species_code, sp.tank_code,"
        " b.name AS behavior_name, b.category AS behavior_category,"
        " k.name AS trainer_name"
        " FROM training_plans p"
        " JOIN specimens sp ON sp.code = p.specimen_code"
        " JOIN training_behaviors b ON b.code = p.behavior_code"
        " JOIN keepers k ON k.code = p.trainer_code"
        " WHERE p.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"training plan {code} does not exist", code="plan_not_found"
        )
    return row


def get_plan(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _plan_extras(store, _raw_plan(store, code), as_of=as_of)


def list_plans(
    store: Store,
    *,
    status: str | None = None,
    specimen_code: str | None = None,
    trainer_code: str | None = None,
    needs_review: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("p.status = ?")
        params.append(validate_choice(status, PLAN_STATUSES, "status"))
    if specimen_code:
        clauses.append("p.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if trainer_code:
        clauses.append("p.trainer_code = ?")
        params.append(validate_code(trainer_code, "keeper code"))
    if needs_review:
        clauses.append("p.needs_review = 1")
    sql = "SELECT p.code FROM training_plans p"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY p.next_due_on, p.code"
    return [
        get_plan(store, str(r["code"]), as_of=as_of)
        for r in store.all(sql, tuple(params))
    ]


def create_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    specimen_code: str,
    behavior_code: str,
    trainer_code: str,
    steps: list[str] | tuple[str, ...] | None = None,
    criterion_percent: float = 80.0,
    sessions_to_advance: int = 3,
    session_interval_days: int = 2,
    started_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "plan code")
    criterion = validate_float(
        criterion_percent, "criterion_percent", minimum=50, maximum=100
    )
    advance = validate_int(
        sessions_to_advance, "sessions_to_advance", minimum=1, maximum=10
    )
    interval = validate_int(
        session_interval_days, "session_interval_days", minimum=1, maximum=30
    )
    started = date_or_today(started_on, "started_on")
    notes = optional_text(notes, "notes")
    titles = [validate_text(s, "step title", max_len=120) for s in (steps or ())]
    if not titles:
        titles = list(DEFAULT_STEPS)
    if len(titles) > 20:
        raise ValidationError("a training plan has at most 20 steps")
    if len({t.lower() for t in titles}) != len(titles):
        raise ValidationError(
            "training step titles must be distinct", code="duplicate_step"
        )
    with store.mutate(actor) as conn:
        specimen = _require_resident(store, specimen_code)
        behavior = get_behavior(store, behavior_code)
        if behavior["status"] != "active":
            raise ConflictError(
                f"training behavior {behavior['code']} is retired",
                code="behavior_retired",
            )
        if (
            behavior["species_code"]
            and behavior["species_code"] != specimen["species_code"]
        ):
            raise ConflictError(
                f"behavior {behavior['code']} is for"
                f" {behavior['species_code']}, not"
                f" {specimen['species_code']}",
                code="species_mismatch",
            )
        trainer = _require_trainer(store, trainer_code)
        if conn.execute(
            "SELECT 1 FROM training_plans WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"training plan {code} already exists", code="duplicate"
            )
        live = conn.execute(
            "SELECT code FROM training_plans WHERE specimen_code = ?"
            " AND behavior_code = ? AND status IN ('active', 'paused')",
            (specimen["code"], behavior["code"]),
        ).fetchone()
        if live:
            raise ConflictError(
                f"specimen {specimen['code']} already has live plan"
                f" {live[0]} for behavior {behavior['code']}",
                code="duplicate_plan",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO training_plans (code, specimen_code,"
            " behavior_code, trainer_code, status, current_step,"
            " criterion_percent, sessions_to_advance,"
            " session_interval_days, needs_review, started_on,"
            " next_due_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'active', 1, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
            (
                code,
                specimen["code"],
                behavior["code"],
                trainer["code"],
                criterion,
                advance,
                interval,
                started,
                started,
                notes,
                stamp,
                stamp,
            ),
        )
        for seq, title in enumerate(titles, start=1):
            conn.execute(
                "INSERT INTO training_steps (plan_code, seq, title,"
                " status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    code,
                    seq,
                    title,
                    "current" if seq == 1 else "pending",
                    stamp,
                    stamp,
                ),
            )
        store.audit(
            conn,
            actor,
            "create",
            "training_plan",
            code,
            f"{specimen['code']} learns {behavior['code']} with"
            f" {trainer['code']}: {len(titles)} step(s), criterion"
            f" {criterion:g}% x{advance}",
        )
    return get_plan(store, code, as_of=started)


def set_plan_status(
    store: Store,
    actor: str,
    code: str,
    new_status: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    new_status = validate_choice(new_status, PLAN_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if new_status == "ended" and not reason:
        raise ValidationError(
            "ending a training plan needs a reason", code="reason_required"
        )
    if new_status == "mastered":
        raise ValidationError(
            "a plan is mastered by passing its final step, not by"
            " setting the status",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        plan = _raw_plan(store, code)
        if new_status not in PLAN_TRANSITIONS[str(plan["status"])]:
            raise ConflictError(
                f"training plan {code} is {plan['status']} and cannot"
                f" become {new_status}",
                code="invalid_transition",
            )
        if new_status == "active":
            _require_resident(store, str(plan["specimen_code"]))
            conn.execute(
                "UPDATE training_plans SET status = 'active',"
                " status_reason = '', next_due_on = ?, updated_at = ?"
                " WHERE code = ?",
                (day, now_iso(), plan["code"]),
            )
        else:
            conn.execute(
                "UPDATE training_plans SET status = ?,"
                " status_reason = ?, updated_at = ? WHERE code = ?",
                (new_status, reason, now_iso(), plan["code"]),
            )
        store.audit(
            conn,
            actor,
            f"plan-{new_status}",
            "training_plan",
            str(plan["code"]),
            reason,
        )
    return get_plan(store, code, as_of=day)


def assign_trainer(
    store: Store, actor: str, code: str, trainer_code: str, *, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        plan = _raw_plan(store, code)
        if plan["status"] not in ("active", "paused"):
            raise ConflictError(
                f"training plan {code} is {plan['status']}; its trainer"
                " cannot change",
                code="invalid_transition",
            )
        trainer = _require_trainer(store, trainer_code)
        conn.execute(
            "UPDATE training_plans SET trainer_code = ?, updated_at = ?"
            " WHERE code = ?",
            (trainer["code"], now_iso(), plan["code"]),
        )
        store.audit(
            conn,
            actor,
            "assign-trainer",
            "training_plan",
            str(plan["code"]),
            f"{plan['trainer_code']} -> {trainer['code']}"
            + (f": {reason}" if reason else ""),
        )
    return get_plan(store, code)


# -- sessions -----------------------------------------------------------------


def _overlap_clash(
    conn: sqlite3.Connection,
    *,
    day: str,
    start: int,
    end: int,
    column: str,
    value: str,
) -> Row | None:
    # ``column`` is one of two fixed literals chosen by the caller.
    row = conn.execute(
        "SELECT s.id, s.plan_code, s.start_minutes, s.duration_minutes"  # noqa: S608
        " FROM training_sessions s"
        " JOIN training_plans p ON p.code = s.plan_code"
        f" WHERE {column} = ? AND s.session_on = ?"
        " AND s.start_minutes < ? AND ? < s.start_minutes + s.duration_minutes"
        " ORDER BY s.start_minutes LIMIT 1",
        (value, day, end, start),
    ).fetchone()
    return dict(row) if row is not None else None


def record_session(
    store: Store,
    actor: str,
    plan_code: str,
    *,
    trainer_code: str | None = None,
    session_on: str | None = None,
    start_time: str = "09:00",
    duration_minutes: int = 15,
    trials: int = 0,
    successes: int = 0,
    outcome: str = "completed",
    reward_feed_code: str | None = None,
    reward_grams: float = 0.0,
    notes: str = "",
) -> Row:
    day = date_or_today(session_on, "session_on")
    start = parse_time_minutes(start_time, "start_time")
    duration = validate_int(
        duration_minutes, "duration_minutes", minimum=1, maximum=120
    )
    if start + duration > 1440:
        raise ValidationError(
            "a training session may not run past midnight",
            code="invalid_time",
        )
    trials = validate_int(trials, "trials", minimum=0, maximum=1000)
    successes = validate_int(successes, "successes", minimum=0, maximum=1000)
    if successes > trials:
        raise ValidationError(
            f"successes {successes} exceed trials {trials}",
            code="invalid_trials",
        )
    outcome = validate_choice(outcome, SESSION_OUTCOMES, "outcome")
    if outcome == "completed" and trials == 0:
        raise ValidationError(
            "a completed session records at least one trial",
            code="invalid_trials",
        )
    grams = validate_float(
        reward_grams, "reward_grams", minimum=0, maximum=MAX_REWARD_GRAMS
    )
    if grams > 0 and not reward_feed_code:
        raise ValidationError(
            "reward_grams needs a reward feed", code="reward_feed_required"
        )
    if grams > 0 and outcome != "completed":
        raise ValidationError(
            f"a {outcome} session earns no food reward",
            code="reward_outcome",
        )
    notes = optional_text(notes, "notes")
    success_percent = round(100.0 * successes / trials, 1) if trials else None

    with store.mutate(actor) as conn:
        plan = _raw_plan(store, plan_code)
        if plan["status"] != "active":
            raise ConflictError(
                f"training plan {plan['code']} is {plan['status']};"
                " sessions need an active plan",
                code="plan_not_active",
            )
        require_not_before(day, str(plan["started_on"]), "session_on", "plan start")
        _require_resident(store, str(plan["specimen_code"]))
        trainer = _require_trainer(store, trainer_code or str(plan["trainer_code"]))
        # Welfare caps across every plan the specimen is on.
        day_stats = require_row(
            store.one(
                "SELECT COUNT(*) AS n,"
                " COALESCE(SUM(s.duration_minutes), 0) AS minutes"
                " FROM training_sessions s"
                " JOIN training_plans p ON p.code = s.plan_code"
                " WHERE p.specimen_code = ? AND s.session_on = ?",
                (plan["specimen_code"], day),
            )
        )
        if int(day_stats["n"]) >= MAX_SESSIONS_PER_DAY:
            raise ConflictError(
                f"specimen {plan['specimen_code']} already had"
                f" {day_stats['n']} training sessions on {day}"
                f" (cap {MAX_SESSIONS_PER_DAY})",
                code="daily_session_cap",
            )
        if int(day_stats["minutes"]) + duration > MAX_MINUTES_PER_DAY:
            raise ConflictError(
                f"specimen {plan['specimen_code']} would train"
                f" {int(day_stats['minutes']) + duration} minutes on"
                f" {day} (cap {MAX_MINUTES_PER_DAY})",
                code="daily_minutes_cap",
            )
        clash = _overlap_clash(
            conn,
            day=day,
            start=start,
            end=start + duration,
            column="s.trainer_code",
            value=str(trainer["code"]),
        )
        if clash:
            raise ConflictError(
                f"trainer {trainer['code']} is already in session"
                f" {clash['id']} (plan {clash['plan_code']}) at that time",
                code="trainer_clash",
            )
        clash = _overlap_clash(
            conn,
            day=day,
            start=start,
            end=start + duration,
            column="p.specimen_code",
            value=str(plan["specimen_code"]),
        )
        if clash:
            raise ConflictError(
                f"specimen {plan['specimen_code']} is already in"
                f" session {clash['id']} (plan {clash['plan_code']})"
                " at that time",
                code="specimen_clash",
            )
        feed_code: str | None = None
        if reward_feed_code:
            feed = feeding.get_feed(store, reward_feed_code)
            feed_code = str(feed["code"])
            if grams > 0:
                # Rewards draw usable lots FIFO, like a feeding:
                # quarantined, recalled and expired lots never feed.
                held = feeding.held_grams(store, feed_code, day)
                if held["usable_grams"] + feeding.GRAM_EPSILON < grams:
                    if (
                        held["usable_grams"] <= feeding.GRAM_EPSILON
                        and held["expired_grams"] > 0
                        and held["quarantined_grams"] <= feeding.GRAM_EPSILON
                        and held["recalled_grams"] <= feeding.GRAM_EPSILON
                    ):
                        raise ConflictError(
                            f"reward feed {feed_code} stock is expired"
                            f" ({held['expired_grams']:g}g past its expiry)",
                            code="feed_expired",
                        )
                    raise ConflictError(
                        f"reward needs {grams:g}g of {feed_code} but"
                        f" only {held['usable_grams']:g}g is usable"
                        f" ({held['quarantined_grams']:g}g quarantined,"
                        f" {held['recalled_grams']:g}g recalled,"
                        f" {held['expired_grams']:g}g expired)",
                        code="insufficient_feed",
                    )
                feeding.consume_lots(conn, feed_code, grams, on=day)
        step = require_row(
            store.one(
                "SELECT * FROM training_steps WHERE plan_code = ?"
                " AND status = 'current'",
                (plan["code"],),
            ),
            "current training step",
        )
        cursor = conn.execute(
            "INSERT INTO training_sessions (plan_code, step_id,"
            " trainer_code, session_on, start_minutes, duration_minutes,"
            " trials, successes, success_percent, outcome,"
            " reward_feed_code, reward_grams, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan["code"],
                step["id"],
                trainer["code"],
                day,
                start,
                duration,
                trials,
                successes,
                success_percent,
                outcome,
                feed_code,
                grams,
                notes,
                now_iso(),
            ),
        )
        session_id = int(require_row(cursor.lastrowid, "training session id"))
        last = max(str(plan["last_session_on"] or day), day)
        conn.execute(
            "UPDATE training_plans SET last_session_on = ?,"
            " next_due_on = ?, updated_at = ? WHERE code = ?",
            (
                last,
                add_days(last, int(plan["session_interval_days"])),
                now_iso(),
                plan["code"],
            ),
        )
        step_passed = False
        mastered = False
        needs_review = bool(plan["needs_review"])
        if outcome == "completed":
            recent = store.all(
                "SELECT success_percent FROM training_sessions"
                " WHERE plan_code = ? AND step_id = ?"
                " AND outcome = 'completed'"
                " ORDER BY session_on DESC, id DESC LIMIT ?",
                (
                    plan["code"],
                    step["id"],
                    max(int(plan["sessions_to_advance"]), REVIEW_STREAK),
                ),
            )
            percents = [float(r["success_percent"]) for r in recent]
            advance_n = int(plan["sessions_to_advance"])
            if len(percents) >= advance_n and all(
                p >= float(plan["criterion_percent"]) for p in percents[:advance_n]
            ):
                step_passed = True
                needs_review = False
                conn.execute(
                    "UPDATE training_steps SET status = 'passed',"
                    " passed_on = ?, updated_at = ? WHERE id = ?",
                    (day, now_iso(), step["id"]),
                )
                following = store.one(
                    "SELECT * FROM training_steps WHERE plan_code = ?" " AND seq = ?",
                    (plan["code"], int(step["seq"]) + 1),
                )
                if following:
                    conn.execute(
                        "UPDATE training_steps SET status = 'current',"
                        " updated_at = ? WHERE id = ?",
                        (now_iso(), following["id"]),
                    )
                    conn.execute(
                        "UPDATE training_plans SET current_step = ?,"
                        " needs_review = 0, review_reason = '',"
                        " updated_at = ? WHERE code = ?",
                        (int(following["seq"]), now_iso(), plan["code"]),
                    )
                else:
                    mastered = True
                    conn.execute(
                        "UPDATE training_plans SET status = 'mastered',"
                        " mastered_on = ?, needs_review = 0,"
                        " review_reason = '', updated_at = ? WHERE code = ?",
                        (day, now_iso(), plan["code"]),
                    )
            elif len(percents) >= REVIEW_STREAK and all(
                p < REVIEW_BELOW_PERCENT for p in percents[:REVIEW_STREAK]
            ):
                needs_review = True
                conn.execute(
                    "UPDATE training_plans SET needs_review = 1,"
                    " review_reason = ?, updated_at = ? WHERE code = ?",
                    (
                        f"{REVIEW_STREAK} completed sessions under"
                        f" {REVIEW_BELOW_PERCENT:g}% on step"
                        f" {step['seq']} ({step['title']})",
                        now_iso(),
                        plan["code"],
                    ),
                )
        store.audit(
            conn,
            actor,
            "session",
            "training_plan",
            str(plan["code"]),
            f"{day} {format_minutes(start)} {duration}min {outcome}"
            f" {successes}/{trials} by {trainer['code']}"
            + (f" reward {grams:g}g {feed_code}" if grams else "")
            + ("; step passed" if step_passed else "")
            + ("; mastered" if mastered else "")
            + ("; needs review" if needs_review and not step_passed else ""),
        )
    row = require_row(
        store.one("SELECT * FROM training_sessions WHERE id = ?", (session_id,))
    )
    row = dict(row)
    row["start_time"] = format_minutes(int(row["start_minutes"]))
    row["step_passed"] = step_passed
    row["mastered"] = mastered
    row["needs_review"] = needs_review
    row["plan_status"] = "mastered" if mastered else "active"
    return row


def list_sessions(
    store: Store,
    *,
    plan_code: str | None = None,
    specimen_code: str | None = None,
    trainer_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if plan_code:
        get_plan(store, plan_code)
        clauses.append("s.plan_code = ?")
        params.append(validate_code(plan_code, "plan code"))
    if specimen_code:
        clauses.append("p.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if trainer_code:
        clauses.append("s.trainer_code = ?")
        params.append(validate_code(trainer_code, "keeper code"))
    sql = (
        "SELECT s.*, p.specimen_code, p.behavior_code"
        " FROM training_sessions s"
        " JOIN training_plans p ON p.code = s.plan_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.session_on DESC, s.id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["start_time"] = format_minutes(int(row["start_minutes"]))
    return rows


def review_plan(
    store: Store,
    actor: str,
    code: str,
    *,
    decision: str,
    reason: str,
    on: str | None = None,
) -> Row:
    decision = validate_choice(decision, REVIEW_DECISIONS, "decision")
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        plan = _raw_plan(store, code)
        if plan["status"] != "active" or not plan["needs_review"]:
            raise ConflictError(
                f"training plan {code} is not flagged for review",
                code="no_review_needed",
            )
        if decision == "regress":
            if int(plan["current_step"]) <= 1:
                raise ConflictError(
                    f"training plan {code} is on its first step and"
                    " cannot regress; pause or end it instead",
                    code="cannot_regress",
                )
            conn.execute(
                "UPDATE training_steps SET status = 'pending',"
                " updated_at = ? WHERE plan_code = ? AND seq = ?",
                (now_iso(), plan["code"], int(plan["current_step"])),
            )
            conn.execute(
                "UPDATE training_steps SET status = 'current',"
                " passed_on = NULL, updated_at = ?"
                " WHERE plan_code = ? AND seq = ?",
                (now_iso(), plan["code"], int(plan["current_step"]) - 1),
            )
            conn.execute(
                "UPDATE training_plans SET current_step = current_step - 1,"
                " needs_review = 0, review_reason = '', next_due_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), plan["code"]),
            )
        elif decision == "pause":
            conn.execute(
                "UPDATE training_plans SET status = 'paused',"
                " status_reason = ?, needs_review = 0,"
                " review_reason = '', updated_at = ? WHERE code = ?",
                (reason, now_iso(), plan["code"]),
            )
        else:  # continue
            conn.execute(
                "UPDATE training_plans SET needs_review = 0,"
                " review_reason = '', next_due_on = ?, updated_at = ?"
                " WHERE code = ?",
                (day, now_iso(), plan["code"]),
            )
        store.audit(
            conn,
            actor,
            f"review-{decision}",
            "training_plan",
            str(plan["code"]),
            reason,
        )
    return get_plan(store, code, as_of=day)


def due_plans(
    store: Store, *, as_of: str | None = None, within_days: int = 0
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    within = validate_int(within_days, "within_days", minimum=0, maximum=90)
    horizon = add_days(day, within)
    rows = store.all(
        "SELECT code FROM training_plans WHERE status = 'active'"
        " AND next_due_on <= ? ORDER BY next_due_on, code",
        (horizon,),
    )
    return [get_plan(store, str(r["code"]), as_of=day) for r in rows]


def training_report(store: Store, *, as_of: str | None = None, days: int = 30) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=366)
    start = add_days(day, -(days - 1))
    by_status = {
        str(r["status"]): int(r["n"])
        for r in store.all(
            "SELECT status, COUNT(*) AS n FROM training_plans GROUP BY status"
        )
    }
    window = require_row(
        store.one(
            "SELECT COUNT(*) AS sessions,"
            " SUM(outcome = 'completed') AS completed,"
            " SUM(outcome = 'aborted') AS aborted,"
            " SUM(outcome = 'refused') AS refused,"
            " COALESCE(SUM(trials), 0) AS trials,"
            " COALESCE(SUM(successes), 0) AS successes,"
            " COALESCE(SUM(duration_minutes), 0) AS minutes,"
            " COALESCE(SUM(reward_grams), 0) AS reward_grams"
            " FROM training_sessions WHERE session_on BETWEEN ? AND ?",
            (start, day),
        )
    )
    consistency = require_row(
        store.one(
            "SELECT COUNT(*) AS sessions,"
            " SUM(s.trainer_code = p.trainer_code) AS by_plan_trainer"
            " FROM training_sessions s"
            " JOIN training_plans p ON p.code = s.plan_code"
            " WHERE s.session_on BETWEEN ? AND ?",
            (start, day),
        )
    )
    reward_by_feed = store.all(
        "SELECT reward_feed_code AS feed_code,"
        " ROUND(SUM(reward_grams), 1) AS grams, COUNT(*) AS sessions"
        " FROM training_sessions"
        " WHERE session_on BETWEEN ? AND ? AND reward_grams > 0"
        " GROUP BY reward_feed_code ORDER BY grams DESC",
        (start, day),
    )
    mastered_window = int(
        store.scalar(
            "SELECT COUNT(*) FROM training_plans" " WHERE mastered_on BETWEEN ? AND ?",
            (start, day),
        )
        or 0
    )
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "behaviors_active": int(
            store.scalar(
                "SELECT COUNT(*) FROM training_behaviors WHERE status = 'active'"
            )
            or 0
        ),
        "behaviors_retired": int(
            store.scalar(
                "SELECT COUNT(*) FROM training_behaviors WHERE status = 'retired'"
            )
            or 0
        ),
        "plans_by_status": by_status,
        "specimens_in_training": int(
            store.scalar(
                "SELECT COUNT(DISTINCT specimen_code) FROM training_plans"
                " WHERE status IN ('active', 'paused')"
            )
            or 0
        ),
        "needs_review": int(
            store.scalar("SELECT COUNT(*) FROM training_plans WHERE needs_review = 1")
            or 0
        ),
        "overdue_plans": len(due_plans(store, as_of=day)),
        "due_within_7_days": len(due_plans(store, as_of=day, within_days=7)),
        "mastered_in_window": mastered_window,
        "sessions_in_window": int(window["sessions"] or 0),
        "completed_in_window": int(window["completed"] or 0),
        "aborted_in_window": int(window["aborted"] or 0),
        "refused_in_window": int(window["refused"] or 0),
        "trials_in_window": int(window["trials"] or 0),
        "success_percent": (
            round(100.0 * int(window["successes"]) / int(window["trials"]), 1)
            if int(window["trials"] or 0)
            else None
        ),
        "training_minutes_in_window": int(window["minutes"] or 0),
        "reward_grams_in_window": round(float(window["reward_grams"] or 0), 1),
        "reward_by_feed": reward_by_feed,
        "trainer_consistency_percent": percent(
            int(consistency["by_plan_trainer"] or 0),
            int(consistency["sessions"] or 0),
        ),
    }
