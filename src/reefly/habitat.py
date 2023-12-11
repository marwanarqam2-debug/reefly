"""Habitat and aquascape management: features, inspections, work.

A habitat feature is a physical part of a tank's aquascape --
rockwork, a substrate bed, planting, a macroalgae bed, a hide, a
branching structure or a coral structure. Features are planned,
installed, inspected on an interval, worked on (pruned, vacuumed,
rescaped, repaired) and eventually removed.

Rules that make it more than a register:

* A feature kind must fit the tank's salinity class: freshwater
  planting does not go in a marine tank, macroalgae beds need
  brackish or marine water, and coral structure is marine only.
  Installed coverage in a tank may not exceed the whole footprint.
* Installation is refused into a quarantine, maintenance or
  decommissioned tank, or a tank whose exhibit is not open.
* Inspections score cover, algae, stability and condition. A
  failing stability or condition score (or heavy algae) flags the
  feature, forces a required action and pulls the next inspection
  forward; a clean inspection clears the flag and reschedules by
  the feature's interval.
* Disturbance work needs an active keeper and is blocked -- at
  scheduling and again at completion -- while the tank holds
  quarantined residents, active breeding/spawning, or an active
  chemical treatment. Removal is refused while other scheduled
  work on the feature is still open.
* The due list surfaces overdue inspections, flagged features,
  stale plans, overdue work and algae-heavy features.
"""

from __future__ import annotations

from reefly import exhibits, keepers, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

FEATURE_KINDS = (
    "rockwork",
    "substrate-bed",
    "planting",
    "macroalgae-bed",
    "hide-refuge",
    "branching-structure",
    "coral-structure",
)
FEATURE_STATUSES = ("planned", "active", "quarantined", "removed")
WORK_KINDS = ("prune", "gravel-vacuum", "rescape", "repair", "remove")
WORK_STATUSES = ("scheduled", "done", "cancelled")
ACTIONS = ("none", "monitor", "prune", "repair", "rescape", "remove")
# Which salinity classes each kind can live in.
KIND_SALINITY: dict[str, tuple[str, ...]] = {
    "rockwork": ("fresh", "brackish", "marine"),
    "substrate-bed": ("fresh", "brackish", "marine"),
    "planting": ("fresh", "brackish"),
    "macroalgae-bed": ("brackish", "marine"),
    "hide-refuge": ("fresh", "brackish", "marine"),
    "branching-structure": ("fresh", "brackish", "marine"),
    "coral-structure": ("marine",),
}
STALE_PLANNED_DAYS = 30
FLAG_SCORE = 2.0
FLAG_ALGAE_PERCENT = 75.0
ALGAE_DUE_PERCENT = 60.0
FLAGGED_REINSPECT_DAYS = 7


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _feature_row(store: Store, code: str) -> Row:
    code = validate_code(code, "feature code")
    row = store.one(
        "SELECT f.*, t.exhibit_code, t.status AS tank_status,"
        " t.salinity_class AS tank_salinity"
        " FROM habitat_features f JOIN tanks t ON t.code = f.tank_code"
        " WHERE f.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"habitat feature {code} does not exist", code="feature_not_found"
        )
    return row


def _enrich(store: Store, feature: Row, as_of: str) -> Row:
    latest = store.one(
        "SELECT * FROM habitat_inspections WHERE feature_code = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (feature["code"],),
    )
    feature["last_inspected_on"] = latest["inspected_on"] if latest else None
    feature["latest_cover_percent"] = latest["cover_percent"] if latest else None
    feature["latest_algae_percent"] = latest["algae_percent"] if latest else None
    feature["latest_stability_score"] = latest["stability_score"] if latest else None
    feature["latest_condition_score"] = latest["condition_score"] if latest else None
    feature["latest_action_required"] = latest["action_required"] if latest else None
    feature["inspections"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM habitat_inspections WHERE feature_code = ?",
            (feature["code"],),
        )
        or 0
    )
    feature["open_work"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM habitat_work"
            " WHERE feature_code = ? AND status = 'scheduled'",
            (feature["code"],),
        )
        or 0
    )
    feature["flagged"] = bool(feature["flagged"])
    feature["inspection_overdue"] = bool(
        feature["status"] in ("active", "quarantined")
        and feature["next_inspection_on"]
        and str(feature["next_inspection_on"]) < as_of
    )
    feature["days_planned"] = (
        days_between(str(feature["planned_on"]), as_of)
        if feature["status"] == "planned"
        else None
    )
    return feature


def _check_salinity(kind: str, tank: Row) -> None:
    allowed = KIND_SALINITY[kind]
    if tank["salinity_class"] not in allowed:
        raise ConflictError(
            f"{kind} needs {' or '.join(allowed)} water; tank"
            f" {tank['code']} is {tank['salinity_class']}",
            code="salinity_mismatch",
        )


def _installed_coverage(store: Store, tank_code: str, exclude: str = "") -> float:
    value = store.scalar(
        "SELECT COALESCE(SUM(coverage_percent), 0) FROM habitat_features"
        " WHERE tank_code = ? AND status IN ('active', 'quarantined')"
        " AND code != ?",
        (tank_code, exclude),
    )
    return float(value or 0)


def _disturbance_blockers(store: Store, tank_code: str) -> list[str]:
    """Why aquascape disturbance in this tank is currently unsafe."""
    blockers: list[str] = []
    quarantined = store.scalar(
        "SELECT COUNT(*) FROM specimens"
        " WHERE tank_code = ? AND status = 'quarantine'",
        (tank_code,),
    )
    observing = store.scalar(
        "SELECT COUNT(*) FROM quarantine_cases"
        " WHERE tank_code = ? AND status = 'observing'",
        (tank_code,),
    )
    if quarantined or observing:
        blockers.append(
            f"{int(quarantined or 0) + int(observing or 0)} quarantined"
            " resident(s)/case(s)"
        )
    breeding = store.scalar(
        "SELECT COUNT(*) FROM breeding_groups"
        " WHERE tank_code = ? AND status = 'paired'",
        (tank_code,),
    )
    spawning = store.scalar(
        "SELECT COUNT(*) FROM spawning_events s"
        " JOIN breeding_groups g ON g.code = s.group_code"
        " WHERE g.tank_code = ? AND s.status = 'incubating'",
        (tank_code,),
    )
    if breeding or spawning:
        blockers.append("active breeding/spawning")
    treatment = store.scalar(
        "SELECT COUNT(*) FROM treatment_courses tc"
        " LEFT JOIN specimens sp ON sp.code = tc.specimen_code"
        " WHERE tc.status = 'active'"
        " AND (tc.tank_code = ? OR sp.tank_code = ?)",
        (tank_code, tank_code),
    )
    if treatment:
        blockers.append(f"{int(treatment)} active chemical treatment(s)")
    return blockers


def _require_disturbance_clear(store: Store, tank_code: str, what: str) -> None:
    blockers = _disturbance_blockers(store, tank_code)
    if blockers:
        raise ConflictError(
            f"cannot {what} in tank {tank_code}: " + "; ".join(blockers),
            code="disturbance_blocked",
        )


# -- features ----------------------------------------------------------------------


def create_feature(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    name: str,
    kind: str,
    material: str,
    footprint_m2: float,
    coverage_percent: float,
    inspection_interval_days: int = 30,
    planned_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "feature code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, FEATURE_KINDS, "kind")
    material = validate_text(material, "material")
    footprint_m2 = validate_float(footprint_m2, "footprint_m2", minimum=0.01)
    coverage_percent = validate_float(
        coverage_percent, "coverage_percent", minimum=0.1, maximum=100
    )
    inspection_interval_days = validate_int(
        inspection_interval_days,
        "inspection_interval_days",
        minimum=7,
        maximum=365,
    )
    planned = date_or_today(planned_on, "planned_on")
    notes = optional_text(notes, "notes")
    tank = tanks.get_tank(store, tank_code)
    if tank["status"] == "decommissioned":
        raise ConflictError(
            f"tank {tank['code']} is decommissioned; no habitat planning",
            code="tank_decommissioned",
        )
    _check_salinity(kind, tank)
    if store.one("SELECT code FROM habitat_features WHERE code = ?", (code,)):
        raise ConflictError(
            f"habitat feature {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO habitat_features (code, tank_code, name, kind,"
            " material, footprint_m2, coverage_percent,"
            " inspection_interval_days, planned_on, status_changed_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                name,
                kind,
                material,
                footprint_m2,
                coverage_percent,
                inspection_interval_days,
                planned,
                planned,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "habitat.create",
            "habitat_feature",
            code,
            f"{kind} planned for {tank['code']} at {coverage_percent:g}% cover",
        )
    return get_feature(store, code, as_of=planned)


def get_feature(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich(store, _feature_row(store, code), day)


def list_features(
    store: Store,
    *,
    tank_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    flagged: bool | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("f.tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if kind is not None:
        clauses.append("f.kind = ?")
        params.append(validate_choice(kind, FEATURE_KINDS, "kind"))
    if status is not None:
        clauses.append("f.status = ?")
        params.append(validate_choice(status, FEATURE_STATUSES, "status"))
    if flagged is not None:
        clauses.append("f.flagged = ?")
        params.append(1 if flagged else 0)
    sql = (
        "SELECT f.*, t.exhibit_code, t.status AS tank_status,"
        " t.salinity_class AS tank_salinity"
        " FROM habitat_features f JOIN tanks t ON t.code = f.tank_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY f.tank_code, f.code"
    return [_enrich(store, row, day) for row in store.all(sql, tuple(params))]


def install_feature(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
) -> Row:
    feature = _feature_row(store, code)
    if feature["status"] != "planned":
        raise ConflictError(
            f"habitat feature {feature['code']} is {feature['status']};"
            " only a planned feature can be installed",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "install habitat")
    day = date_or_today(on, "on")
    if day < str(feature["planned_on"]):
        raise ValidationError(
            f"installation {day} is before the plan {feature['planned_on']}",
            code="date_order",
        )
    tank = tanks.get_tank(store, str(feature["tank_code"]))
    if tank["status"] != "active":
        raise ConflictError(
            f"tank {tank['code']} is {tank['status']}; habitat installs"
            " only into an active tank",
            code="tank_not_active",
        )
    exhibit = exhibits.get_exhibit(store, str(tank["exhibit_code"]))
    if exhibit["status"] != "open":
        raise ConflictError(
            f"exhibit {exhibit['code']} is {exhibit['status']}; habitat"
            " installs only while the gallery is open",
            code="exhibit_not_open",
        )
    _check_salinity(str(feature["kind"]), tank)
    coverage = _installed_coverage(store, str(tank["code"]), str(feature["code"]))
    if coverage + float(feature["coverage_percent"]) > 100.0:
        raise ConflictError(
            f"tank {tank['code']} already has {coverage:g}% habitat"
            f" coverage; {feature['code']} would take it over 100%",
            code="coverage_exceeded",
        )
    next_inspection = add_days(day, int(feature["inspection_interval_days"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE habitat_features SET status = 'active',"
            " installed_on = ?, next_inspection_on = ?,"
            " status_changed_on = ?, updated_at = ?"
            " WHERE code = ?",
            (day, next_inspection, day, now_iso(), feature["code"]),
        )
        store.audit(
            conn,
            actor,
            "habitat.install",
            "habitat_feature",
            str(feature["code"]),
            f"installed in {tank['code']} by {keeper['code']}",
        )
    return get_feature(store, str(feature["code"]), as_of=day)


def set_feature_quarantine(
    store: Store,
    actor: str,
    code: str,
    *,
    quarantined: bool,
    keeper_code: str,
    reason: str = "",
    on: str | None = None,
) -> Row:
    feature = _feature_row(store, code)
    keeper = _require_active_keeper(store, keeper_code, "quarantine habitat")
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    if quarantined:
        if feature["status"] != "active":
            raise ConflictError(
                f"habitat feature {feature['code']} is"
                f" {feature['status']}; only an active feature can be"
                " quarantined",
                code="invalid_transition",
            )
        if not reason:
            raise ValidationError(
                "quarantining a feature needs a reason", code="reason_required"
            )
        target, flag_reason = "quarantined", reason
        next_inspection = feature["next_inspection_on"]
    else:
        if feature["status"] != "quarantined":
            raise ConflictError(
                f"habitat feature {feature['code']} is"
                f" {feature['status']}; only a quarantined feature can"
                " be released",
                code="invalid_transition",
            )
        latest = store.one(
            "SELECT inspected_on FROM habitat_inspections"
            " WHERE feature_code = ? ORDER BY inspected_on DESC, id DESC"
            " LIMIT 1",
            (feature["code"],),
        )
        if latest is None or str(latest["inspected_on"]) < str(
            feature["status_changed_on"]
        ):
            raise ConflictError(
                f"feature {feature['code']} needs an inspection since"
                f" quarantine began {feature['status_changed_on']}"
                " before release",
                code="inspection_required",
            )
        target, flag_reason = "active", ""
        next_inspection = add_days(day, int(feature["inspection_interval_days"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE habitat_features SET status = ?, flagged = ?,"
            " flag_reason = ?, next_inspection_on = ?,"
            " status_changed_on = ?, updated_at = ?"
            " WHERE code = ?",
            (
                target,
                1 if quarantined else 0,
                flag_reason,
                next_inspection,
                day,
                now_iso(),
                feature["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "habitat.quarantine" if quarantined else "habitat.release",
            "habitat_feature",
            str(feature["code"]),
            f"{feature['status']} -> {target} by {keeper['code']}"
            + (f": {reason}" if reason else ""),
        )
    return get_feature(store, str(feature["code"]), as_of=day)


def remove_feature(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    reason: str,
    on: str | None = None,
) -> Row:
    feature = _feature_row(store, code)
    if feature["status"] == "removed":
        raise ConflictError(
            f"habitat feature {feature['code']} is already removed",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "remove habitat")
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    open_work = store.all(
        "SELECT id, kind FROM habitat_work"
        " WHERE feature_code = ? AND status = 'scheduled' ORDER BY id",
        (feature["code"],),
    )
    if open_work:
        raise ConflictError(
            f"feature {feature['code']} has open work"
            f" ({', '.join(str(w['kind']) + ' #' + str(w['id']) for w in open_work)});"
            " finish or cancel it before removal",
            code="open_work_exists",
        )
    if day < str(feature["planned_on"]):
        raise ValidationError(
            f"removal {day} is before the plan {feature['planned_on']}",
            code="date_order",
        )
    if feature["status"] in ("active", "quarantined"):
        _require_disturbance_clear(
            store, str(feature["tank_code"]), f"remove {feature['code']}"
        )
        if day < str(feature["installed_on"]):
            raise ValidationError(
                f"removal {day} is before installation" f" {feature['installed_on']}",
                code="date_order",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE habitat_features SET status = 'removed',"
            " installed_on = COALESCE(installed_on, ?), removed_on = ?,"
            " flagged = 0, flag_reason = '', next_inspection_on = NULL,"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (day, day, day, now_iso(), feature["code"]),
        )
        store.audit(
            conn,
            actor,
            "habitat.remove",
            "habitat_feature",
            str(feature["code"]),
            f"removed by {keeper['code']}: {reason}",
        )
    return get_feature(store, str(feature["code"]), as_of=day)


# -- inspections ---------------------------------------------------------------------


def _derived_action(
    stability: float, condition: float, algae: float, cover: float
) -> str:
    if stability < 1.0:
        return "remove"
    if stability < FLAG_SCORE:
        return "repair"
    if algae > FLAG_ALGAE_PERCENT:
        return "prune"
    if condition < FLAG_SCORE or cover < 10.0:
        return "rescape"
    if algae > ALGAE_DUE_PERCENT:
        return "monitor"
    return "none"


def inspect_feature(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    cover_percent: float,
    algae_percent: float,
    stability_score: float,
    condition_score: float,
    action_required: str | None = None,
    on: str | None = None,
    notes: str = "",
) -> Row:
    feature = _feature_row(store, code)
    if feature["status"] not in ("active", "quarantined"):
        raise ConflictError(
            f"habitat feature {feature['code']} is {feature['status']};"
            " only installed features are inspected",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "inspect habitat")
    cover = validate_float(cover_percent, "cover_percent", minimum=0, maximum=100)
    algae = validate_float(algae_percent, "algae_percent", minimum=0, maximum=100)
    stability = validate_float(stability_score, "stability_score", minimum=0, maximum=5)
    condition = validate_float(condition_score, "condition_score", minimum=0, maximum=5)
    day = date_or_today(on, "on")
    if day < str(feature["installed_on"]):
        raise ValidationError(
            f"inspection {day} is before installation" f" {feature['installed_on']}",
            code="date_order",
        )
    derived = _derived_action(stability, condition, algae, cover)
    if action_required is None:
        action = derived
    else:
        action = validate_choice(action_required, ACTIONS, "action_required")
        if derived != "none" and action == "none":
            raise ValidationError(
                f"scores demand action '{derived}'; 'none' understates it",
                code="action_understated",
            )
    flagged = (
        stability < FLAG_SCORE or condition < FLAG_SCORE or algae > FLAG_ALGAE_PERCENT
    )
    if flagged:
        reasons = []
        if stability < FLAG_SCORE:
            reasons.append(f"stability {stability:g}/5")
        if condition < FLAG_SCORE:
            reasons.append(f"condition {condition:g}/5")
        if algae > FLAG_ALGAE_PERCENT:
            reasons.append(f"algae {algae:g}%")
        flag_reason = "; ".join(reasons)
        interval = min(int(feature["inspection_interval_days"]), FLAGGED_REINSPECT_DAYS)
    else:
        flag_reason = ""
        interval = int(feature["inspection_interval_days"])
    next_inspection = add_days(day, interval)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO habitat_inspections (feature_code, inspected_on,"
            " keeper_code, cover_percent, algae_percent, stability_score,"
            " condition_score, action_required, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                feature["code"],
                day,
                keeper["code"],
                cover,
                algae,
                stability,
                condition,
                action,
                notes,
                now_iso(),
            ),
        )
        inspection_id = int(require_row(cursor.lastrowid, "inspection id"))
        # A quarantined feature keeps its quarantine flag reason.
        if feature["status"] == "quarantined":
            conn.execute(
                "UPDATE habitat_features SET next_inspection_on = ?,"
                " updated_at = ? WHERE code = ?",
                (next_inspection, now_iso(), feature["code"]),
            )
        else:
            conn.execute(
                "UPDATE habitat_features SET flagged = ?, flag_reason = ?,"
                " next_inspection_on = ?, updated_at = ? WHERE code = ?",
                (
                    1 if flagged else 0,
                    flag_reason,
                    next_inspection,
                    now_iso(),
                    feature["code"],
                ),
            )
        store.audit(
            conn,
            actor,
            "habitat.inspect",
            "habitat_feature",
            str(feature["code"]),
            f"cover {cover:g}% algae {algae:g}% stability {stability:g}"
            f" condition {condition:g} action {action}",
        )
    row = require_row(
        store.one("SELECT * FROM habitat_inspections WHERE id = ?", (inspection_id,)),
        "inspection",
    )
    row["flagged"] = flagged
    row["next_inspection_on"] = next_inspection
    return row


def list_inspections(
    store: Store, *, feature_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if feature_code is not None:
        clauses.append("feature_code = ?")
        params.append(validate_code(feature_code, "feature code"))
    sql = "SELECT * FROM habitat_inspections"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY inspected_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- disturbance work ------------------------------------------------------------------


def schedule_work(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    keeper_code: str,
    scheduled_on: str,
    notes: str = "",
) -> Row:
    feature = _feature_row(store, code)
    kind = validate_choice(kind, WORK_KINDS, "kind")
    if feature["status"] not in ("active", "quarantined"):
        raise ConflictError(
            f"habitat feature {feature['code']} is {feature['status']};"
            " work schedules only on installed features",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "do habitat work")
    day = date_or_today(scheduled_on, "scheduled_on")
    if day < str(feature["installed_on"]):
        raise ValidationError(
            f"work {day} is before installation {feature['installed_on']}",
            code="date_order",
        )
    if kind == "prune" and feature["kind"] not in (
        "planting",
        "macroalgae-bed",
        "coral-structure",
    ):
        raise ConflictError(
            f"{feature['kind']} cannot be pruned; prune is for living"
            " planting, macroalgae and coral",
            code="work_kind_mismatch",
        )
    if kind == "gravel-vacuum" and feature["kind"] != "substrate-bed":
        raise ConflictError(
            "gravel-vacuum applies to a substrate bed, not" f" {feature['kind']}",
            code="work_kind_mismatch",
        )
    _require_disturbance_clear(
        store, str(feature["tank_code"]), f"schedule {kind} on {feature['code']}"
    )
    clash = store.one(
        "SELECT id FROM habitat_work WHERE feature_code = ?"
        " AND status = 'scheduled' AND scheduled_on = ?",
        (feature["code"], day),
    )
    if clash:
        raise ConflictError(
            f"feature {feature['code']} already has scheduled work"
            f" #{clash['id']} on {day}",
            code="work_clash",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO habitat_work (feature_code, kind, keeper_code,"
            " scheduled_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (feature["code"], kind, keeper["code"], day, notes, now_iso(), now_iso()),
        )
        work_id = int(require_row(cursor.lastrowid, "work id"))
        store.audit(
            conn,
            actor,
            "habitat.work_schedule",
            "habitat_feature",
            str(feature["code"]),
            f"{kind} on {day} by {keeper['code']}",
        )
    return get_work(store, work_id)


def get_work(store: Store, work_id: int) -> Row:
    work_id = validate_int(work_id, "work id", minimum=1)
    row = store.one(
        "SELECT w.*, f.tank_code, f.kind AS feature_kind,"
        " f.status AS feature_status"
        " FROM habitat_work w"
        " JOIN habitat_features f ON f.code = w.feature_code"
        " WHERE w.id = ?",
        (work_id,),
    )
    if row is None:
        raise NotFoundError(
            f"habitat work {work_id} does not exist", code="work_not_found"
        )
    return row


def list_work(
    store: Store,
    *,
    feature_code: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if feature_code is not None:
        clauses.append("w.feature_code = ?")
        params.append(validate_code(feature_code, "feature code"))
    if status is not None:
        clauses.append("w.status = ?")
        params.append(validate_choice(status, WORK_STATUSES, "status"))
    sql = (
        "SELECT w.*, f.tank_code, f.kind AS feature_kind,"
        " f.status AS feature_status FROM habitat_work w"
        " JOIN habitat_features f ON f.code = w.feature_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY w.scheduled_on DESC, w.id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def complete_work(
    store: Store,
    actor: str,
    work_id: int,
    *,
    keeper_code: str,
    on: str | None = None,
    new_coverage_percent: float | None = None,
    notes: str = "",
) -> Row:
    work = get_work(store, work_id)
    if work["status"] != "scheduled":
        raise ConflictError(
            f"habitat work {work['id']} is {work['status']}; only"
            " scheduled work can be completed",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "do habitat work")
    day = date_or_today(on, "on")
    if day < str(work["scheduled_on"]):
        raise ValidationError(
            f"completion {day} is before the scheduled {work['scheduled_on']}",
            code="date_order",
        )
    feature = _feature_row(store, str(work["feature_code"]))
    _require_disturbance_clear(
        store, str(feature["tank_code"]), f"complete {work['kind']}"
    )
    coverage = None
    if new_coverage_percent is not None:
        if work["kind"] not in ("prune", "rescape"):
            raise ValidationError(
                "new coverage only follows prune or rescape work",
                code="coverage_not_applicable",
            )
        coverage = validate_float(
            new_coverage_percent, "new_coverage_percent", minimum=0.1, maximum=100
        )
        others = _installed_coverage(
            store, str(feature["tank_code"]), str(feature["code"])
        )
        if others + coverage > 100.0:
            raise ConflictError(
                f"coverage {coverage:g}% would take tank"
                f" {feature['tank_code']} over 100%",
                code="coverage_exceeded",
            )
    if work["kind"] == "remove":
        others = store.scalar(
            "SELECT COUNT(*) FROM habitat_work WHERE feature_code = ?"
            " AND status = 'scheduled' AND id != ?",
            (feature["code"], work["id"]),
        )
        if others:
            raise ConflictError(
                f"feature {feature['code']} has {int(others)} other open"
                " work item(s); removal waits for them",
                code="open_work_exists",
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE habitat_work SET status = 'done', completed_on = ?,"
            " completed_by = ?, notes = CASE WHEN ? != '' THEN ?"
            " ELSE notes END, updated_at = ? WHERE id = ?",
            (day, keeper["code"], notes, notes, now_iso(), work["id"]),
        )
        if work["kind"] == "remove":
            conn.execute(
                "UPDATE habitat_features SET status = 'removed',"
                " removed_on = ?, flagged = 0, flag_reason = '',"
                " next_inspection_on = NULL, status_changed_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, day, now_iso(), feature["code"]),
            )
        elif work["kind"] == "repair" and feature["status"] == "active":
            conn.execute(
                "UPDATE habitat_features SET flagged = 0, flag_reason = '',"
                " next_inspection_on = ?, updated_at = ? WHERE code = ?",
                (
                    add_days(day, int(feature["inspection_interval_days"])),
                    now_iso(),
                    feature["code"],
                ),
            )
        if coverage is not None:
            conn.execute(
                "UPDATE habitat_features SET coverage_percent = ?,"
                " updated_at = ? WHERE code = ?",
                (coverage, now_iso(), feature["code"]),
            )
        store.audit(
            conn,
            actor,
            "habitat.work_complete",
            "habitat_feature",
            str(feature["code"]),
            f"{work['kind']} work #{work['id']} done by {keeper['code']}",
        )
    return get_work(store, int(work["id"]))


def cancel_work(
    store: Store, actor: str, work_id: int, *, reason: str, on: str | None = None
) -> Row:
    work = get_work(store, work_id)
    if work["status"] != "scheduled":
        raise ConflictError(
            f"habitat work {work['id']} is {work['status']} and cannot" " be cancelled",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE habitat_work SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), work["id"]),
        )
        store.audit(
            conn,
            actor,
            "habitat.work_cancel",
            "habitat_feature",
            str(work["feature_code"]),
            f"work #{work['id']} cancelled: {reason}",
        )
    return get_work(store, int(work["id"]))


# -- due list and report


def due_habitat(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for feature in list_features(store, as_of=day):
        if feature["inspection_overdue"]:
            due.append(
                {
                    "code": feature["code"],
                    "kind": "inspection-overdue",
                    "tank_code": feature["tank_code"],
                    "reason": (
                        f"inspection due {feature['next_inspection_on']}"
                        f" ({days_between(str(feature['next_inspection_on']), day)}"
                        " day(s) late)"
                    ),
                    "overdue": True,
                }
            )
        if feature["flagged"] and feature["status"] in ("active", "quarantined"):
            due.append(
                {
                    "code": feature["code"],
                    "kind": "feature-flagged",
                    "tank_code": feature["tank_code"],
                    "reason": str(feature["flag_reason"]),
                    "overdue": True,
                }
            )
        if (
            feature["status"] == "planned"
            and int(feature["days_planned"] or 0) > STALE_PLANNED_DAYS
        ):
            due.append(
                {
                    "code": feature["code"],
                    "kind": "planned-stale",
                    "tank_code": feature["tank_code"],
                    "reason": (
                        f"planned {feature['planned_on']}, still not"
                        f" installed after {feature['days_planned']} days"
                    ),
                    "overdue": False,
                }
            )
        algae = feature["latest_algae_percent"]
        if (
            feature["status"] == "active"
            and algae is not None
            and float(algae) > ALGAE_DUE_PERCENT
        ):
            due.append(
                {
                    "code": feature["code"],
                    "kind": "algae-high",
                    "tank_code": feature["tank_code"],
                    "reason": f"latest algae {float(algae):g}% over"
                    f" {ALGAE_DUE_PERCENT:g}%",
                    "overdue": False,
                }
            )
    for work in list_work(store, status="scheduled", limit=1000):
        if str(work["scheduled_on"]) < day:
            due.append(
                {
                    "code": work["feature_code"],
                    "kind": "work-overdue",
                    "tank_code": work["tank_code"],
                    "reason": (
                        f"{work['kind']} work #{work['id']} scheduled"
                        f" {work['scheduled_on']} and not done"
                    ),
                    "overdue": True,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def habitat_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    features = list_features(store, as_of=day)
    installed = [f for f in features if f["status"] in ("active", "quarantined")]
    compliant = [f for f in installed if not f["inspection_overdue"]]
    inspections = require_row(
        store.one(
            "SELECT COUNT(*) AS n, AVG(cover_percent) AS cover,"
            " AVG(algae_percent) AS algae,"
            " AVG(stability_score) AS stability,"
            " AVG(condition_score) AS condition,"
            " SUM(CASE WHEN action_required != 'none' THEN 1 ELSE 0 END)"
            "   AS actions"
            " FROM habitat_inspections"
            " WHERE inspected_on BETWEEN ? AND ?",
            (start, day),
        ),
        "habitat inspection totals",
    )
    work = require_row(
        store.one(
            "SELECT SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END)"
            "   AS done,"
            " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END)"
            "   AS scheduled,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled"
            " FROM habitat_work WHERE scheduled_on BETWEEN ? AND ?",
            (start, day),
        ),
        "habitat work totals",
    )
    by_tank = store.all(
        "SELECT tank_code, COUNT(*) AS features,"
        " ROUND(SUM(coverage_percent), 1) AS coverage_percent"
        " FROM habitat_features"
        " WHERE status IN ('active', 'quarantined')"
        " GROUP BY tank_code ORDER BY tank_code"
    )
    by_kind = store.all(
        "SELECT kind, COUNT(*) AS features,"
        " ROUND(SUM(coverage_percent), 1) AS coverage_percent,"
        " ROUND(AVG(coverage_percent), 1) AS avg_coverage_percent"
        " FROM habitat_features"
        " WHERE status IN ('active', 'quarantined')"
        " GROUP BY kind ORDER BY kind"
    )

    def _avg(value: object) -> float | None:
        return round(float(value), 2) if value is not None else None  # type: ignore[arg-type]

    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "features": len(features),
        "planned": sum(1 for f in features if f["status"] == "planned"),
        "active": sum(1 for f in features if f["status"] == "active"),
        "quarantined": sum(1 for f in features if f["status"] == "quarantined"),
        "removed": sum(1 for f in features if f["status"] == "removed"),
        "flagged": sum(1 for f in installed if f["flagged"]),
        "inspection_compliance_percent": percent(
            float(len(compliant)), float(len(installed))
        ),
        "inspections_in_window": int(inspections["n"] or 0),
        "avg_cover_percent": _avg(inspections["cover"]),
        "avg_algae_percent": _avg(inspections["algae"]),
        "avg_stability_score": _avg(inspections["stability"]),
        "avg_condition_score": _avg(inspections["condition"]),
        "actions_required": int(inspections["actions"] or 0),
        "work_done": int(work["done"] or 0),
        "work_scheduled": int(work["scheduled"] or 0),
        "work_cancelled": int(work["cancelled"] or 0),
        "coverage_by_tank": by_tank,
        "coverage_by_kind": by_kind,
        "due": len(due_habitat(store, as_of=day)),
    }
