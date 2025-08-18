"""Structural integrity of viewing panels: load, condition, evidence.

The acrylic between visitors and several tonnes of seawater is a
pressure vessel, and it ages: crazing spreads, silicone seams
fatigue, panels creep outward under load. This module treats each
viewing panel as an engineered component:

* **Registration computes the load.** A panel records material
  (acrylic, glass, polycarbonate), position, dimensions, thickness
  and water depth. From the tank's salinity class come the water
  density, the hydrostatic pressure at the panel foot and the
  resultant force; from a documented material heuristic comes the
  required thickness for the span and depth, and hence a safety
  factor. A panel registered under eighty percent of required
  thickness is refused outright -- that is not a viewing window, it
  is a flood with a date.
* **Inspections score condition.** Crazing, scratching and seam
  condition are graded 0 (none) to 5 (severe), deflection is
  measured against a span-based limit, and any sign of leakage is
  recorded. The condition score and grade (sound, watch, repair,
  urgent) are computed, never asserted: leakage or a failing seam
  is urgent whatever the arithmetic says.
* **Bad grades open corrective work.** A repair or urgent
  inspection opens one corrective action per panel (polish, reseam,
  structural-engineer review, drain-down, replace panel) with a
  grade-driven deadline; a worse inspection shortens it. Actions
  close on evidence: a later inspection grading sound or watch,
  except replacement, which closes when a successor panel is
  registered for the same tank and position and the old panel is
  retired. A note saying "looks fine now" closes nothing.
* **Intervals follow material and age.** Acrylic and polycarbonate
  are inspected every 180 days, glass yearly; panels over fifteen
  years old halve their interval. The due list names overdue
  panels, overdue actions, urgent panels still in service, and
  occupied tanks with no panel registered at all.
"""

from __future__ import annotations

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
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

MATERIALS = ("acrylic", "glass", "polycarbonate")
POSITIONS = ("front", "back", "left", "right", "bottom", "tunnel", "dome")
#: Water density kg/m3 by tank salinity class.
DENSITY: dict[str, float] = {"fresh": 1000.0, "brackish": 1010.0, "marine": 1025.0}
#: Required-thickness heuristic factor per material: required mm is
#: factor x water depth (m) x sqrt(panel area m2). A screening rule
#: for registration and triage, not a substitute for engineering.
THICKNESS_FACTOR: dict[str, float] = {
    "acrylic": 10.0,
    "glass": 7.0,
    "polycarbonate": 8.0,
}
#: Inspection interval days by material, before the age halving.
INTERVAL_DAYS: dict[str, int] = {
    "acrylic": 180,
    "glass": 365,
    "polycarbonate": 180,
}
AGE_HALVING_YEARS = 15
#: Registration floor: thickness over required thickness.
MIN_SAFETY_FACTOR = 0.8
GRAVITY = 9.81
ACTION_KINDS = (
    "polish",
    "reseam",
    "structural-engineer",
    "drain-down",
    "replace-panel",
)
#: Deadline days for a corrective action, by triggering grade.
ACTION_DUE_DAYS: dict[str, int] = {"repair": 60, "urgent": 7}
GRADES = ("sound", "watch", "repair", "urgent")


def required_thickness_mm(
    material: str, width_m: float, height_m: float, water_depth_m: float
) -> float:
    area = width_m * height_m
    return float(round(THICKNESS_FACTOR[material] * water_depth_m * area**0.5, 1))


def deflection_limit_mm(width_m: float, height_m: float) -> float:
    """Creep limit: the shorter span over two hundred."""
    return round(min(width_m, height_m) * 1000.0 / 200.0, 1)


def condition(
    *,
    crazing: int,
    scratching: int,
    seam: int,
    deflection_mm: float,
    limit_mm: float,
    leak_signs: bool,
) -> tuple[int, str]:
    """Computed condition score (0-100) and grade for an inspection."""
    score = 100.0
    score -= crazing * 8
    score -= seam * 10
    score -= scratching * 3
    if limit_mm > 0 and deflection_mm > limit_mm:
        score -= min(25.0, 25.0 * (deflection_mm / limit_mm - 1.0))
    if leak_signs:
        score -= 40
    score_int = max(0, min(100, round(score)))
    if leak_signs or seam >= 5 or score_int < 40:
        grade = "urgent"
    elif score_int < 65:
        grade = "repair"
    elif score_int < 85:
        grade = "watch"
    else:
        grade = "sound"
    return score_int, grade


def _decorate_panel(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    tank = get_tank(store, str(row["tank_code"]))
    density = DENSITY[str(tank["salinity_class"])]
    depth = float(row["water_depth_m"])
    area = float(row["width_m"]) * float(row["height_m"])
    row["area_m2"] = round(area, 2)
    row["foot_pressure_kpa"] = round(density * GRAVITY * depth / 1000.0, 1)
    # Resultant force uses mean pressure over the submerged height.
    submerged = min(float(row["height_m"]), depth)
    mean_depth = depth - submerged / 2.0
    row["resultant_force_kn"] = round(density * GRAVITY * mean_depth * area / 1000.0, 1)
    required = required_thickness_mm(
        str(row["material"]),
        float(row["width_m"]),
        float(row["height_m"]),
        depth,
    )
    row["required_thickness_mm"] = required
    row["safety_factor"] = round(float(row["thickness_mm"]) / required, 2)
    row["deflection_limit_mm"] = deflection_limit_mm(
        float(row["width_m"]), float(row["height_m"])
    )
    day = as_of or today_iso()
    age_days = days_between(str(row["installed_on"]), day)
    row["age_years"] = round(age_days / 365.25, 1)
    interval = INTERVAL_DAYS[str(row["material"])]
    if age_days > AGE_HALVING_YEARS * 365:
        interval //= 2
    row["inspection_interval_days"] = interval
    latest = store.one(
        "SELECT inspected_on, grade, condition_score"
        " FROM panel_inspections WHERE panel_code = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_inspected_on"] = latest["inspected_on"] if latest else None
    row["last_grade"] = latest["grade"] if latest else None
    row["last_condition_score"] = latest["condition_score"] if latest else None
    base = str(latest["inspected_on"]) if latest else str(row["installed_on"])
    row["next_inspection_due_on"] = add_days(base, interval)
    return row


def get_panel(store: Store, code: str) -> Row:
    code = validate_code(code, "panel code")
    row = store.one("SELECT * FROM structural_panels WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"structural panel {code} does not exist",
            code="panel_not_found",
        )
    result = _decorate_panel(store, row)
    result["inspections"] = list_inspections(store, panel_code=code)
    result["actions"] = list_actions(store, panel_code=code)
    return result


def create_panel(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    material: str,
    position: str,
    width_m: float,
    height_m: float,
    thickness_mm: float,
    water_depth_m: float,
    installed_on: str | None = None,
    manufacturer: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "panel code")
    material = validate_choice(material, MATERIALS, "material")
    position = validate_choice(position, POSITIONS, "position")
    width = validate_float(width_m, "width_m", minimum=0.1, maximum=60)
    height = validate_float(height_m, "height_m", minimum=0.1, maximum=30)
    thickness = validate_float(thickness_mm, "thickness_mm", minimum=1, maximum=600)
    depth = validate_float(water_depth_m, "water_depth_m", minimum=0.1, maximum=30)
    if depth > height + 5:
        raise ValidationError(
            f"water depth {depth:g} m over a {height:g} m panel puts"
            " the whole panel deep below the surface; check the"
            " dimensions",
            code="depth_implausible",
        )
    installed = date_or_today(installed_on, "installed_on")
    if installed > today_iso():
        raise ValidationError(
            "a panel cannot be installed in the future",
            code="installed_in_future",
        )
    manufacturer = optional_text(manufacturer, "manufacturer", max_len=120)
    notes = optional_text(notes, "notes")
    required = required_thickness_mm(material, width, height, depth)
    safety = thickness / required
    if safety < MIN_SAFETY_FACTOR:
        raise ValidationError(
            f"{thickness:g} mm {material} over a {width:g}x{height:g} m"
            f" span at {depth:g} m depth is safety factor"
            f" {safety:.2f} against a required {required:g} mm;"
            f" registration floor is {MIN_SAFETY_FACTOR}",
            code="panel_under_thickness",
        )
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        existing = conn.execute(
            "SELECT code FROM structural_panels WHERE code = ?", (code,)
        ).fetchone()
        if existing:
            raise ConflictError(
                f"structural panel {code} already exists",
                code="panel_exists",
            )
        occupied_position = conn.execute(
            "SELECT code FROM structural_panels WHERE tank_code = ?"
            " AND position = ? AND status = 'in-service'",
            (tank["code"], position),
        ).fetchone()
        successor_of: str | None = None
        if occupied_position:
            # A second in-service panel at one position is a
            # replacement: retire the old, and close any open
            # replace-panel action on it with this as the evidence.
            successor_of = str(occupied_position[0])
            conn.execute(
                "UPDATE structural_panels SET status = 'replaced',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), successor_of),
            )
        conn.execute(
            "INSERT INTO structural_panels (code, tank_code, material,"
            " position, width_m, height_m, thickness_mm,"
            " water_depth_m, installed_on, manufacturer, status,"
            " successor_of, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'in-service', ?,"
            " ?, ?, ?)",
            (
                code,
                tank["code"],
                material,
                position,
                width,
                height,
                thickness,
                depth,
                installed,
                manufacturer,
                successor_of,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        if successor_of:
            # Now the successor row exists for the action's FK.
            conn.execute(
                "UPDATE panel_actions SET status = 'closed',"
                " closed_on = ?, successor_panel_code = ?,"
                " updated_at = ? WHERE panel_code = ?"
                " AND kind = 'replace-panel' AND status = 'open'",
                (installed, code, now_iso(), successor_of),
            )
        store.audit(
            conn,
            actor,
            "panel_registered",
            "structural_panel",
            code,
            f"{tank['code']} {position} {material} {thickness:g} mm,"
            f" safety factor {safety:.2f}"
            + (f", replaces {successor_of}" if successor_of else ""),
        )
    return get_panel(store, code)


def list_panels(
    store: Store,
    *,
    tank_code: str | None = None,
    material: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if material is not None:
        clauses.append("material = ?")
        params.append(validate_choice(material, MATERIALS, "material"))
    if status is not None:
        clauses.append("status = ?")
        params.append(
            validate_choice(status, ("in-service", "replaced", "removed"), "status")
        )
    sql = "SELECT * FROM structural_panels"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tank_code, position, code"
    return [_decorate_panel(store, row) for row in store.all(sql, tuple(params))]


def remove_panel(
    store: Store, actor: str, code: str, *, reason: str, on: str | None = None
) -> Row:
    reason = validate_text(reason, "reason", max_len=500)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        panel = get_panel(store, code)
        if panel["status"] != "in-service":
            raise ConflictError(
                f"panel {panel['code']} is {panel['status']}",
                code="panel_not_in_service",
            )
        residents = conn.execute(
            "SELECT COUNT(*) FROM specimens WHERE tank_code = ?"
            " AND status IN ('resident', 'quarantine')",
            (panel["tank_code"],),
        ).fetchone()
        if residents and int(residents[0]):
            raise ConflictError(
                f"{panel['tank_code']} still holds animals; a panel"
                " comes out of a drained, decanted tank or not at all",
                code="tank_occupied",
            )
        conn.execute(
            "UPDATE structural_panels SET status = 'removed',"
            " notes = ?, updated_at = ? WHERE code = ?",
            (
                f"{panel['notes']}\nRemoved {day}: {reason}".strip(),
                now_iso(),
                panel["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "panel_removed",
            "structural_panel",
            str(panel["code"]),
            f"{panel['tank_code']} {panel['position']}: {reason}",
        )
    return get_panel(store, code)


def record_inspection(
    store: Store,
    actor: str,
    panel_code: str,
    *,
    crazing: int = 0,
    scratching: int = 0,
    seam: int = 0,
    deflection_mm: float = 0.0,
    leak_signs: bool = False,
    inspected_on: str | None = None,
    notes: str = "",
) -> Row:
    crazing = validate_int(crazing, "crazing", minimum=0, maximum=5)
    scratching = validate_int(scratching, "scratching", minimum=0, maximum=5)
    seam = validate_int(seam, "seam", minimum=0, maximum=5)
    deflection = validate_float(deflection_mm, "deflection_mm", minimum=0, maximum=500)
    day = date_or_today(inspected_on, "inspected_on")
    if day > today_iso():
        raise ValidationError(
            "an inspection cannot be dated in the future",
            code="inspected_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        panel = get_panel(store, panel_code)
        if panel["status"] != "in-service":
            raise ConflictError(
                f"panel {panel['code']} is {panel['status']}; inspect"
                " the panel that is holding the water",
                code="panel_not_in_service",
            )
        if day < str(panel["installed_on"]):
            raise ValidationError(
                "an inspection cannot predate the panel's installation",
                code="inspected_before_installed",
            )
        latest = conn.execute(
            "SELECT MAX(inspected_on) FROM panel_inspections" " WHERE panel_code = ?",
            (panel["code"],),
        ).fetchone()
        if latest and latest[0] is not None and day < str(latest[0]):
            raise ConflictError(
                f"panel {panel['code']} was inspected on {latest[0]};"
                " inspections are recorded in order",
                code="inspection_out_of_order",
            )
        limit = deflection_limit_mm(float(panel["width_m"]), float(panel["height_m"]))
        score, grade = condition(
            crazing=crazing,
            scratching=scratching,
            seam=seam,
            deflection_mm=deflection,
            limit_mm=limit,
            leak_signs=leak_signs,
        )
        cursor = conn.execute(
            "INSERT INTO panel_inspections (panel_code, inspected_on,"
            " inspected_by, crazing, scratching, seam, deflection_mm,"
            " deflection_limit_mm, leak_signs, condition_score, grade,"
            " notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                panel["code"],
                day,
                actor,
                crazing,
                scratching,
                seam,
                deflection,
                limit,
                1 if leak_signs else 0,
                score,
                grade,
                notes,
                now_iso(),
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        action_id: int | None = None
        if grade in ACTION_DUE_DAYS:
            kind = (
                "drain-down"
                if leak_signs
                else "reseam"
                if seam >= 3
                else "structural-engineer"
                if grade == "urgent"
                else "polish"
            )
            due_on = add_days(day, ACTION_DUE_DAYS[grade])
            open_action = conn.execute(
                "SELECT id, due_on FROM panel_actions"
                " WHERE panel_code = ? AND status = 'open'",
                (panel["code"],),
            ).fetchone()
            if open_action:
                action_id = int(open_action[0])
                if due_on < str(open_action[1]):
                    conn.execute(
                        "UPDATE panel_actions SET due_on = ?,"
                        " inspection_id = ?, updated_at = ?"
                        " WHERE id = ?",
                        (due_on, inspection_id, now_iso(), action_id),
                    )
            else:
                cursor = conn.execute(
                    "INSERT INTO panel_actions (panel_code,"
                    " inspection_id, kind, status, opened_on, due_on,"
                    " reason, created_at, updated_at)"
                    " VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?)",
                    (
                        panel["code"],
                        inspection_id,
                        kind,
                        day,
                        due_on,
                        f"inspection graded {grade} (score {score})",
                        now_iso(),
                        now_iso(),
                    ),
                )
                action_id = int(cursor.lastrowid or 0)
        elif grade in ("sound", "watch"):
            # A clean re-inspection is the evidence that closes
            # corrective work, except replacement, which needs a
            # successor panel rather than a better look.
            conn.execute(
                "UPDATE panel_actions SET status = 'closed',"
                " closed_on = ?, closed_by_inspection_id = ?,"
                " updated_at = ? WHERE panel_code = ?"
                " AND status = 'open' AND kind != 'replace-panel'"
                " AND opened_on <= ?",
                (day, inspection_id, now_iso(), panel["code"], day),
            )
        store.audit(
            conn,
            actor,
            "panel_inspection",
            "structural_panel",
            str(panel["code"]),
            f"score {score} ({grade}), crazing {crazing}, seam"
            f" {seam}, deflection {deflection:g} mm"
            + (", leak signs" if leak_signs else ""),
        )
    row = store.one("SELECT * FROM panel_inspections WHERE id = ?", (inspection_id,))
    result = dict(row or {})
    result["action_id"] = action_id
    return result


def list_inspections(
    store: Store, *, panel_code: str | None = None, grade: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if panel_code is not None:
        clauses.append("panel_code = ?")
        params.append(validate_code(panel_code, "panel code"))
    if grade is not None:
        clauses.append("grade = ?")
        params.append(validate_choice(grade, GRADES, "grade"))
    sql = "SELECT * FROM panel_inspections"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY inspected_on, id"
    return store.all(sql, tuple(params))


def plan_action(
    store: Store,
    actor: str,
    panel_code: str,
    *,
    kind: str,
    due_on: str | None = None,
    reason: str = "",
) -> Row:
    kind = validate_choice(kind, ACTION_KINDS, "kind")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        panel = get_panel(store, panel_code)
        if panel["status"] != "in-service":
            raise ConflictError(
                f"panel {panel['code']} is {panel['status']}",
                code="panel_not_in_service",
            )
        open_action = conn.execute(
            "SELECT id, kind FROM panel_actions WHERE panel_code = ?"
            " AND status = 'open'",
            (panel["code"],),
        ).fetchone()
        if open_action:
            raise ConflictError(
                f"panel {panel['code']} already has open action"
                f" {open_action[0]} ({open_action[1]}); one corrective"
                " thread per panel",
                code="action_already_open",
            )
        opened = today_iso()
        due = due_on or add_days(opened, 60)
        if due < opened:
            raise ValidationError(
                "an action cannot be due before it opens",
                code="due_before_opened",
            )
        cursor = conn.execute(
            "INSERT INTO panel_actions (panel_code, inspection_id,"
            " kind, status, opened_on, due_on, reason, created_at,"
            " updated_at) VALUES (?, NULL, ?, 'open', ?, ?, ?, ?, ?)",
            (
                panel["code"],
                kind,
                opened,
                due,
                reason or f"planned {kind}",
                now_iso(),
                now_iso(),
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "panel_action_planned",
            "panel_action",
            str(action_id),
            f"{panel['code']}: {kind} due {due}",
        )
    row = store.one("SELECT * FROM panel_actions WHERE id = ?", (action_id,))
    return row or {}


def note_action(store: Store, actor: str, action_id: int, *, note: str) -> Row:
    note = validate_text(note, "note", max_len=500)
    action_id = validate_int(action_id, "action_id", minimum=1)
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT panel_code, status, work_notes FROM panel_actions" " WHERE id = ?",
            (action_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"panel action {action_id} does not exist",
                code="action_not_found",
            )
        if row[1] != "open":
            raise ConflictError(
                f"action {action_id} is {row[1]}",
                code="action_not_open",
            )
        combined = f"{row[2]}\n{note}".strip() if row[2] else note
        conn.execute(
            "UPDATE panel_actions SET work_notes = ?, updated_at = ?" " WHERE id = ?",
            (combined, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "panel_action_note",
            "panel_action",
            str(action_id),
            f"{row[0]}: {note}",
        )
    result = store.one("SELECT * FROM panel_actions WHERE id = ?", (action_id,))
    return result or {}


def list_actions(
    store: Store, *, panel_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if panel_code is not None:
        clauses.append("panel_code = ?")
        params.append(validate_code(panel_code, "panel code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM panel_actions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY due_on, id"
    return store.all(sql, tuple(params))


def structure_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    panels = [
        _decorate_panel(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM structural_panels"
            " WHERE status = 'in-service' ORDER BY code"
        )
    ]
    overdue_inspections = []
    for panel in panels:
        overdue = days_between(str(panel["next_inspection_due_on"]), day)
        if overdue > 0:
            overdue_inspections.append(
                {
                    "panel_code": panel["code"],
                    "tank_code": panel["tank_code"],
                    "last_inspected_on": panel["last_inspected_on"],
                    "due_on": panel["next_inspection_due_on"],
                    "days_overdue": overdue,
                }
            )
    open_actions = list_actions(store, status="open")
    for action in open_actions:
        action["days_overdue"] = max(0, days_between(str(action["due_on"]), day))
    occupied_without_panel = [
        str(row["tank_code"])
        for row in store.all(
            "SELECT t.code AS tank_code FROM tanks t"
            " WHERE t.status != 'decommissioned' AND EXISTS"
            " (SELECT 1 FROM specimens sp WHERE sp.tank_code = t.code"
            "  AND sp.status IN ('resident', 'quarantine'))"
            " AND NOT EXISTS"
            " (SELECT 1 FROM structural_panels p"
            "  WHERE p.tank_code = t.code"
            "  AND p.status = 'in-service')"
            " ORDER BY t.code"
        )
    ]
    return {
        "as_of": day,
        "overdue_inspections": overdue_inspections,
        "open_actions": open_actions,
        "overdue_actions": [a for a in open_actions if int(a["days_overdue"]) > 0],
        "urgent_panels": [
            {
                "panel_code": p["code"],
                "tank_code": p["tank_code"],
                "last_grade": p["last_grade"],
                "last_condition_score": p["last_condition_score"],
            }
            for p in panels
            if p["last_grade"] == "urgent"
        ],
        "occupied_without_panel": occupied_without_panel,
    }


def structure_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    panels = list_panels(store, status="in-service")
    inspections = (
        store.one(
            "SELECT COUNT(*) AS inspections,"
            " COALESCE(SUM(grade = 'sound'), 0) AS sound,"
            " COALESCE(SUM(grade = 'watch'), 0) AS watch,"
            " COALESCE(SUM(grade = 'repair'), 0) AS repair,"
            " COALESCE(SUM(grade = 'urgent'), 0) AS urgent,"
            " COALESCE(SUM(leak_signs), 0) AS leaks"
            " FROM panel_inspections"
        )
        or {}
    )
    total = int(inspections.get("inspections") or 0)
    scores = [
        int(p["last_condition_score"])
        for p in panels
        if p["last_condition_score"] is not None
    ]
    due = structure_due(store, as_of=day)
    return {
        "as_of": day,
        "panels_in_service": len(panels),
        "panels_replaced": int(
            store.scalar(
                "SELECT COUNT(*) FROM structural_panels" " WHERE status = 'replaced'"
            )
            or 0
        ),
        "mean_safety_factor": (
            round(
                sum(float(p["safety_factor"]) for p in panels) / len(panels),
                2,
            )
            if panels
            else None
        ),
        "min_safety_factor": (
            min(float(p["safety_factor"]) for p in panels) if panels else None
        ),
        "inspections": total,
        "sound_percent": (
            percent(int(inspections.get("sound") or 0), total) if total else None
        ),
        "urgent_inspections": int(inspections.get("urgent") or 0),
        "leak_signs": int(inspections.get("leaks") or 0),
        "mean_condition_score": (
            round(sum(scores) / len(scores), 1) if scores else None
        ),
        "open_actions": len(due["open_actions"]),
        "overdue_inspections": len(due["overdue_inspections"]),
        "overdue_actions": len(due["overdue_actions"]),
        "urgent_panels": len(due["urgent_panels"]),
        "occupied_without_panel": len(due["occupied_without_panel"]),
    }
