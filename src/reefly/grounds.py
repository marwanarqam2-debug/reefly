"""Grounds: trees, planting, irrigation and seasonal care.

The aquarium's grounds are habitat, shade and first impression --
and a mature tree over a queue is a managed risk, not scenery.
Grounds work is governed accordingly:

* **Trees are inspected on a risk clock.** Each tree records
  species, position, height, canopy spread and condition. The
  inspection interval follows risk: trees over visitor areas
  (high target) are inspected yearly, others on longer cycles,
  and a poor condition grade shortens the clock. Inspections
  grade defects and can require work -- crown lift, deadwood
  removal, reduction, felling -- with a deadline by severity.
* **Tree work respects wildlife law.** Work in nesting season
  (March to August) requires a recorded nesting check with no
  active nests before it can complete; a check that finds nests
  blocks the work until a later check clears it. Protected
  trees (preservation order) need a consent reference for any
  work beyond deadwood removal.
* **Planting beds are watered by need, not habit.** Beds record
  planting type, area and irrigation zone; watering is logged
  with litres drawn, and a bed's weekly water budget flags
  over-watering. Drought-tolerant planting carries a smaller
  budget per square metre, so the report can show whether the
  grounds are getting thirstier or smarter.
* **Seasonal tasks close the loop.** Leaf clearance, path
  gritting, fence and bench repairs are raised as tasks with
  due dates and close with completion evidence; storm damage
  reports raise urgent tree inspections automatically.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

TREE_TARGETS = ("high", "medium", "low")
TREE_CONDITIONS = ("good", "fair", "poor", "dead")
TREE_STATUSES = ("standing", "felled", "removed")
WORK_KINDS = (
    "deadwood-removal",
    "crown-lift",
    "crown-reduction",
    "pollard",
    "fell",
    "stump-grind",
    "bracing",
)
WORK_SEVERITIES = ("routine", "urgent", "emergency")
WORK_STATUSES = ("open", "completed", "cancelled")
BED_KINDS = ("ornamental", "drought-tolerant", "wetland", "lawn", "woodland")
TASK_KINDS = (
    "leaf-clearance",
    "path-gritting",
    "fence-repair",
    "bench-repair",
    "hedge-trim",
    "litter-pick",
    "signage-repair",
    "other",
)
TASK_STATUSES = ("open", "completed", "cancelled")

# Inspection interval in days by target and condition: a poor tree
# over a queue is looked at far more often than a sound tree in a
# quiet corner.
INSPECTION_INTERVALS = {
    "high": {"good": 365, "fair": 365, "poor": 180, "dead": 90},
    "medium": {"good": 730, "fair": 545, "poor": 365, "dead": 180},
    "low": {"good": 1095, "fair": 730, "poor": 545, "dead": 365},
}
# Work deadlines in days by severity.
WORK_DEADLINE_DAYS = {"routine": 180, "urgent": 30, "emergency": 2}
# Nesting season months: tree work needs a clear nesting check.
NESTING_MONTHS = (3, 4, 5, 6, 7, 8)
# Weekly water budget, litres per square metre, by bed kind.
WATER_BUDGET_L_PER_M2 = {
    "ornamental": 25.0,
    "drought-tolerant": 8.0,
    "wetland": 40.0,
    "lawn": 20.0,
    "woodland": 5.0,
}


def inspection_interval_days(target: str, condition: str) -> int:
    return INSPECTION_INTERVALS[target][condition]


def in_nesting_season(day: str) -> bool:
    return int(day[5:7]) in NESTING_MONTHS


# -- trees --------------------------------------------------------------------


def _tree_row(store: Store, code: str) -> Row:
    code = validate_code(code, "tree code")
    row = store.one("SELECT * FROM grounds_trees WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"tree {code} does not exist", code="tree_not_found")
    return row


def _decorate_tree(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = date_or_today(as_of, "as_of")
    row["inspection_interval_days"] = inspection_interval_days(
        str(row["target"]), str(row["condition"])
    )
    base = str(row["last_inspected_on"] or row["planted_on"])
    row["inspection_due_on"] = add_days(base, int(row["inspection_interval_days"]))
    row["inspection_due"] = (
        row["status"] == "standing" and str(row["inspection_due_on"]) <= day
    )
    row["age_years"] = round(
        max(0, days_between(str(row["planted_on"]), day)) / 365.25, 1
    )
    row["open_work"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM tree_work WHERE tree_code = ?" " AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_tree(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_tree(store, _tree_row(store, code), as_of=as_of)


def list_trees(
    store: Store, *, status: str | None = None, target: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, TREE_STATUSES, "status"))
    if target is not None:
        clauses.append("target = ?")
        params.append(validate_choice(target, TREE_TARGETS, "target"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM grounds_trees{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_tree(store, row) for row in rows]


def create_tree(
    store: Store,
    actor: str,
    *,
    code: str,
    species: str,
    location: str,
    target: str = "medium",
    height_m: float = 0.0,
    canopy_spread_m: float = 0.0,
    condition: str = "good",
    planted_on: str | None = None,
    protected: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "tree code")
    species = validate_text(species, "species", max_len=120)
    location = validate_text(location, "location", max_len=120)
    target = validate_choice(target, TREE_TARGETS, "target")
    condition = validate_choice(condition, TREE_CONDITIONS, "condition")
    height_m = validate_float(height_m, "height_m", minimum=0, maximum=80)
    canopy_spread_m = validate_float(
        canopy_spread_m, "canopy_spread_m", minimum=0, maximum=60
    )
    planted = date_or_today(planted_on, "planted_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM grounds_trees WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"tree {code} already exists", code="tree_exists")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO grounds_trees (code, species, location, target,"
            " height_m, canopy_spread_m, condition, planted_on,"
            " protected, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'standing', ?, ?, ?)",
            (
                code,
                species,
                location,
                target,
                height_m,
                canopy_spread_m,
                condition,
                planted,
                int(protected),
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "tree_registered",
            "grounds_tree",
            code,
            f"{species} at {location} ({target} target, {condition})"
            + ("; protected" if protected else ""),
        )
    return get_tree(store, code)


def inspect_tree(
    store: Store,
    actor: str,
    tree_code: str,
    *,
    condition: str,
    inspector: str,
    inspected_on: str | None = None,
    defects: str = "",
    work_kind: str | None = None,
    work_severity: str = "routine",
) -> Row:
    condition = validate_choice(condition, TREE_CONDITIONS, "condition")
    inspector = validate_text(inspector, "inspector", max_len=100)
    day = date_or_today(inspected_on, "inspected_on")
    defects = optional_text(defects, "defects")
    if work_kind is not None:
        work_kind = validate_choice(work_kind, WORK_KINDS, "work_kind")
        work_severity = validate_choice(work_severity, WORK_SEVERITIES, "work_severity")
    with store.mutate(actor) as conn:
        tree = _tree_row(store, tree_code)
        if tree["status"] != "standing":
            raise ConflictError(
                f"tree {tree['code']} is {tree['status']};" " it is not inspected",
                code="tree_not_standing",
            )
        cursor = conn.execute(
            "INSERT INTO tree_inspections (tree_code, inspected_on,"
            " inspector, condition, defects, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (tree["code"], day, inspector, condition, defects, now_iso()),
        )
        inspection_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE grounds_trees SET condition = ?,"
            " last_inspected_on = ?, updated_at = ? WHERE code = ?",
            (condition, day, now_iso(), tree["code"]),
        )
        work_id = None
        if work_kind is not None:
            deadline = add_days(day, WORK_DEADLINE_DAYS[work_severity])
            cursor = conn.execute(
                "INSERT INTO tree_work (tree_code, kind, severity,"
                " raised_on, deadline_on, status, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
                (
                    tree["code"],
                    work_kind,
                    work_severity,
                    day,
                    deadline,
                    defects,
                    now_iso(),
                ),
            )
            work_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "tree_inspected",
            "grounds_tree",
            str(tree["code"]),
            f"condition {condition} by {inspector} on {day}"
            + (f"; {work_severity} {work_kind} raised" if work_kind else ""),
        )
    row = store.one("SELECT * FROM tree_inspections WHERE id = ?", (inspection_id,))
    result = dict(row) if row else {}
    result["work_id"] = work_id
    return result


def record_nesting_check(
    store: Store,
    actor: str,
    tree_code: str,
    *,
    checked_on: str | None = None,
    checker: str,
    active_nests: int = 0,
    notes: str = "",
) -> Row:
    checker = validate_text(checker, "checker", max_len=100)
    day = date_or_today(checked_on, "checked_on")
    active_nests = validate_int(active_nests, "active_nests", minimum=0, maximum=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tree = _tree_row(store, tree_code)
        cursor = conn.execute(
            "INSERT INTO nesting_checks (tree_code, checked_on, checker,"
            " active_nests, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (tree["code"], day, checker, active_nests, notes, now_iso()),
        )
        check_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "nesting_checked",
            "grounds_tree",
            str(tree["code"]),
            f"{active_nests} active nests found by {checker} on {day}",
        )
    row = store.one("SELECT * FROM nesting_checks WHERE id = ?", (check_id,))
    return dict(row) if row else {}


def list_work(store: Store, *, open_only: bool = False) -> list[Row]:
    if open_only:
        return store.all(
            "SELECT * FROM tree_work WHERE status = 'open'" " ORDER BY deadline_on, id"
        )
    return store.all("SELECT * FROM tree_work ORDER BY raised_on, id")


def complete_work(
    store: Store,
    actor: str,
    work_id: int,
    *,
    completed_on: str | None = None,
    contractor: str = "",
    cost: str | int = 0,
    consent_reference: str = "",
) -> Row:
    work_id = validate_int(work_id, "work_id", minimum=1)
    day = date_or_today(completed_on, "completed_on")
    contractor = optional_text(contractor, "contractor", max_len=120)
    consent_reference = optional_text(
        consent_reference, "consent_reference", max_len=120
    )
    cost_cents = parse_money_cents(str(cost), "cost")
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    with store.mutate(actor) as conn:
        work = store.one("SELECT * FROM tree_work WHERE id = ?", (work_id,))
        if work is None:
            raise NotFoundError(
                f"tree work {work_id} does not exist", code="work_not_found"
            )
        if work["status"] != "open":
            raise ConflictError(
                f"tree work {work_id} is {work['status']}", code="work_not_open"
            )
        if day < str(work["raised_on"]):
            raise ValidationError(
                "work cannot complete before it was raised", code="date_order"
            )
        tree = _tree_row(store, str(work["tree_code"]))
        if tree["protected"] and work["kind"] != "deadwood-removal":
            if not consent_reference:
                raise ConflictError(
                    f"tree {tree['code']} is protected; {work['kind']}"
                    " needs a consent reference",
                    code="consent_required",
                )
        if in_nesting_season(day) and work["kind"] != "stump-grind":
            latest = store.one(
                "SELECT * FROM nesting_checks WHERE tree_code = ?"
                " AND checked_on <= ?"
                " ORDER BY checked_on DESC, id DESC LIMIT 1",
                (tree["code"], day),
            )
            if latest is None or days_between(str(latest["checked_on"]), day) > 14:
                raise ConflictError(
                    "tree work in nesting season needs a nesting check"
                    " within the last 14 days",
                    code="nesting_check_required",
                )
            if int(latest["active_nests"]) > 0:
                raise ConflictError(
                    f"{latest['active_nests']} active nests on"
                    f" {tree['code']}; work waits for fledging and a"
                    " clear re-check",
                    code="active_nests",
                )
        conn.execute(
            "UPDATE tree_work SET status = 'completed', completed_on = ?,"
            " contractor = ?, cost_cents = ?, consent_reference = ?"
            " WHERE id = ?",
            (day, contractor, cost_cents, consent_reference, work_id),
        )
        if work["kind"] == "fell":
            conn.execute(
                "UPDATE grounds_trees SET status = 'felled',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), tree["code"]),
            )
        store.audit(
            conn,
            actor,
            "tree_work_completed",
            "grounds_tree",
            str(tree["code"]),
            f"{work['kind']} completed {day} by {contractor or 'in-house'}"
            f" ({format_money(cost_cents)})",
        )
    row = store.one("SELECT * FROM tree_work WHERE id = ?", (work_id,))
    result = dict(row) if row else {}
    result["overdue"] = day > str(work["deadline_on"])
    return result


def report_storm_damage(
    store: Store,
    actor: str,
    tree_code: str,
    *,
    reported_on: str | None = None,
    description: str,
) -> Row:
    description = validate_text(description, "description", max_len=300)
    day = date_or_today(reported_on, "reported_on")
    with store.mutate(actor) as conn:
        tree = _tree_row(store, tree_code)
        if tree["status"] != "standing":
            raise ConflictError(
                f"tree {tree['code']} is {tree['status']}",
                code="tree_not_standing",
            )
        deadline = add_days(day, WORK_DEADLINE_DAYS["emergency"])
        cursor = conn.execute(
            "INSERT INTO tree_work (tree_code, kind, severity, raised_on,"
            " deadline_on, status, notes, created_at)"
            " VALUES (?, 'deadwood-removal', 'emergency', ?, ?, 'open',"
            " ?, ?)",
            (tree["code"], day, deadline, description, now_iso()),
        )
        work_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE grounds_trees SET last_inspected_on = NULL,"
            " updated_at = ? WHERE code = ?",
            (now_iso(), tree["code"]),
        )
        store.audit(
            conn,
            actor,
            "storm_damage_reported",
            "grounds_tree",
            str(tree["code"]),
            f"storm damage on {day}: {description}; emergency work"
            f" {work_id} raised and inspection clock reset",
        )
    row = store.one("SELECT * FROM tree_work WHERE id = ?", (work_id,))
    return dict(row) if row else {}


# -- planting beds and irrigation ---------------------------------------------


def _bed_row(store: Store, code: str) -> Row:
    code = validate_code(code, "bed code")
    row = store.one("SELECT * FROM planting_beds WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"bed {code} does not exist", code="bed_not_found")
    return row


def create_bed(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    area_m2: float,
    irrigation_zone: str = "",
    planted_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "bed code")
    name = validate_text(name, "name", max_len=120)
    kind = validate_choice(kind, BED_KINDS, "kind")
    area_m2 = validate_float(area_m2, "area_m2", minimum=0.1, maximum=100000)
    irrigation_zone = optional_text(irrigation_zone, "irrigation_zone", max_len=60)
    planted = date_or_today(planted_on, "planted_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM planting_beds WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"bed {code} already exists", code="bed_exists")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO planting_beds (code, name, kind, area_m2,"
            " irrigation_zone, planted_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                area_m2,
                irrigation_zone,
                planted,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "bed_created",
            "planting_bed",
            code,
            f"{name} ({kind}, {area_m2} m2)",
        )
    return get_bed(store, code)


def _decorate_bed(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = date_or_today(as_of, "as_of")
    row["weekly_budget_litres"] = round(
        WATER_BUDGET_L_PER_M2[str(row["kind"])] * float(row["area_m2"]), 1
    )
    week_start = add_days(day, -6)
    used = store.scalar(
        "SELECT COALESCE(SUM(litres), 0) FROM watering_records"
        " WHERE bed_code = ? AND watered_on BETWEEN ? AND ?",
        (row["code"], week_start, day),
    )
    row["watered_last_7_days_litres"] = round(float(used or 0), 1)
    row["over_budget"] = float(row["watered_last_7_days_litres"]) > float(
        row["weekly_budget_litres"]
    )
    last = store.scalar(
        "SELECT MAX(watered_on) FROM watering_records WHERE bed_code = ?",
        (row["code"],),
    )
    row["last_watered_on"] = last
    return row


def get_bed(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_bed(store, _bed_row(store, code), as_of=as_of)


def list_beds(store: Store, *, kind: str | None = None) -> list[Row]:
    if kind is not None:
        kind = validate_choice(kind, BED_KINDS, "kind")
        rows = store.all(
            "SELECT * FROM planting_beds WHERE kind = ? ORDER BY code", (kind,)
        )
    else:
        rows = store.all("SELECT * FROM planting_beds ORDER BY code")
    return [_decorate_bed(store, row) for row in rows]


def record_watering(
    store: Store,
    actor: str,
    bed_code: str,
    *,
    litres: float,
    watered_on: str | None = None,
    source: str = "mains",
    notes: str = "",
) -> Row:
    litres = validate_float(litres, "litres", minimum=0.1, maximum=1000000)
    day = date_or_today(watered_on, "watered_on")
    source = validate_choice(
        source, ("mains", "rainwater", "borehole", "recycled"), "source"
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        bed = _bed_row(store, bed_code)
        cursor = conn.execute(
            "INSERT INTO watering_records (bed_code, watered_on, litres,"
            " source, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (bed["code"], day, litres, source, notes, now_iso()),
        )
        record_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "bed_watered",
            "planting_bed",
            str(bed["code"]),
            f"{litres} litres ({source}) on {day}",
        )
    row = store.one("SELECT * FROM watering_records WHERE id = ?", (record_id,))
    result = dict(row) if row else {}
    decorated = get_bed(store, bed_code, as_of=day)
    result["over_budget"] = decorated["over_budget"]
    result["watered_last_7_days_litres"] = decorated["watered_last_7_days_litres"]
    result["weekly_budget_litres"] = decorated["weekly_budget_litres"]
    return result


# -- seasonal tasks -----------------------------------------------------------


def create_task(
    store: Store,
    actor: str,
    *,
    kind: str,
    title: str,
    due_on: str,
    location: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, TASK_KINDS, "kind")
    title = validate_text(title, "title", max_len=160)
    due = parse_date(due_on, "due_on")
    location = optional_text(location, "location", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO grounds_tasks (kind, title, location, due_on,"
            " status, notes, created_at)"
            " VALUES (?, ?, ?, ?, 'open', ?, ?)",
            (kind, title, location, due, notes, now_iso()),
        )
        task_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "grounds_task_created",
            "grounds_task",
            str(task_id),
            f"{kind}: {title} due {due}",
        )
    row = store.one("SELECT * FROM grounds_tasks WHERE id = ?", (task_id,))
    return dict(row) if row else {}


def complete_task(
    store: Store,
    actor: str,
    task_id: int,
    *,
    completed_on: str | None = None,
    completed_by: str,
    cost: str | int = 0,
) -> Row:
    task_id = validate_int(task_id, "task_id", minimum=1)
    completed_by = validate_text(completed_by, "completed_by", max_len=100)
    day = date_or_today(completed_on, "completed_on")
    cost_cents = parse_money_cents(str(cost), "cost")
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    with store.mutate(actor) as conn:
        task = store.one("SELECT * FROM grounds_tasks WHERE id = ?", (task_id,))
        if task is None:
            raise NotFoundError(
                f"grounds task {task_id} does not exist", code="task_not_found"
            )
        if task["status"] != "open":
            raise ConflictError(
                f"grounds task {task_id} is {task['status']}",
                code="task_not_open",
            )
        conn.execute(
            "UPDATE grounds_tasks SET status = 'completed',"
            " completed_on = ?, completed_by = ?, cost_cents = ?"
            " WHERE id = ?",
            (day, completed_by, cost_cents, task_id),
        )
        store.audit(
            conn,
            actor,
            "grounds_task_completed",
            "grounds_task",
            str(task_id),
            f"{task['kind']} completed {day} by {completed_by}",
        )
    row = store.one("SELECT * FROM grounds_tasks WHERE id = ?", (task_id,))
    result = dict(row) if row else {}
    result["overdue"] = day > str(task["due_on"])
    return result


def list_tasks(store: Store, *, open_only: bool = False) -> list[Row]:
    if open_only:
        return store.all(
            "SELECT * FROM grounds_tasks WHERE status = 'open'" " ORDER BY due_on, id"
        )
    return store.all("SELECT * FROM grounds_tasks ORDER BY due_on, id")


# -- due and report -----------------------------------------------------------


def grounds_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    inspections_due = [
        tree
        for tree in list_trees(store, status="standing")
        if _decorate_tree(store, tree, as_of=day)["inspection_due"]
    ]
    overdue_work = []
    for work in list_work(store, open_only=True):
        entry = dict(work)
        entry["days_overdue"] = max(0, days_between(str(work["deadline_on"]), day))
        overdue_work.append(entry)
    over_budget = [
        bed
        for bed in list_beds(store)
        if _decorate_bed(store, bed, as_of=day)["over_budget"]
    ]
    overdue_tasks = []
    for task in list_tasks(store, open_only=True):
        if str(task["due_on"]) <= day:
            entry = dict(task)
            entry["days_overdue"] = days_between(str(task["due_on"]), day)
            overdue_tasks.append(entry)
    return {
        "as_of": day,
        "inspections_due": inspections_due,
        "open_work": overdue_work,
        "beds_over_budget": over_budget,
        "tasks_due": overdue_tasks,
        "due_count": len(inspections_due)
        + len(overdue_work)
        + len(over_budget)
        + len(overdue_tasks),
    }


def grounds_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    trees = list_trees(store)
    beds = list_beds(store)
    work = list_work(store)
    tasks = list_tasks(store)
    watering = store.all("SELECT * FROM watering_records")
    total_litres = sum(float(w["litres"]) for w in watering)
    by_source = {
        source: round(
            sum(float(w["litres"]) for w in watering if w["source"] == source),
            1,
        )
        for source in ("mains", "rainwater", "borehole", "recycled")
    }
    completed_work = [w for w in work if w["status"] == "completed"]
    return {
        "as_of": day,
        "trees": len(trees),
        "trees_by_condition": {
            condition: sum(
                1
                for t in trees
                if t["condition"] == condition and t["status"] == "standing"
            )
            for condition in TREE_CONDITIONS
        },
        "protected_trees": sum(1 for t in trees if t["protected"]),
        "open_work": sum(1 for w in work if w["status"] == "open"),
        "work_completed": len(completed_work),
        "work_cost_cents": sum(int(w["cost_cents"]) for w in completed_work),
        "beds": len(beds),
        "bed_area_m2": round(sum(float(b["area_m2"]) for b in beds), 1),
        "watering_litres": round(total_litres, 1),
        "watering_by_source_litres": by_source,
        "mains_share_percent": percent(by_source["mains"], total_litres),
        "tasks_open": sum(1 for t in tasks if t["status"] == "open"),
        "tasks_completed": sum(1 for t in tasks if t["status"] == "completed"),
        "task_cost_cents": sum(
            int(t["cost_cents"]) for t in tasks if t["status"] == "completed"
        ),
    }
