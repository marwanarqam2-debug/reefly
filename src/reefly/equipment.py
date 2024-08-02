"""Life-support equipment, maintenance and readings.

Pumps, filters, chillers, UV sterilisers, skimmers, heaters, lights and
sensors keep animals alive, so each unit belongs to a tank (or a whole
exhibit system), has a maintenance interval, and records readings
(flow, pressure, temperature delta, lamp hours) against expected bands.
A reading outside its band raises the unit to ``degraded``; a failure
report takes it ``down`` and, for critical equipment on an occupied
tank, that state is visible in the tank risk report until repaired.
Maintenance completion reschedules from the completion date, overdue
work surfaces on the due list, and decommissioning is final.

Going ``down`` opens an outage record; returning to service (directly
or through a maintenance record) closes it, so downtime and repeat
failures are measured rather than remembered. A critical unit down
on an occupied tank raises an urgent keeper task in the same
transaction. Placement refuses a tank that has lost every running
unit of a critical kind it depends on -- new animals do not move
into a tank whose life support is already beaten. The redundancy
report names single points of failure per tank before they fail.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.values import (
    format_money,
    median,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

KINDS = (
    "pump",
    "filter",
    "chiller",
    "heater",
    "uv-steriliser",
    "skimmer",
    "light",
    "sensor",
    "ozone",
    "backup-power",
)
STATUSES = ("running", "degraded", "down", "maintenance", "decommissioned")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "running": ("degraded", "down", "maintenance", "decommissioned"),
    "degraded": ("running", "down", "maintenance", "decommissioned"),
    "down": ("maintenance", "decommissioned"),
    "maintenance": ("running", "degraded", "decommissioned"),
    "decommissioned": (),
}
READING_KINDS = (
    "flow-lpm",
    "pressure-kpa",
    "temp-delta-c",
    "lamp-hours",
    "power-w",
    "orp-mv",
)
MAINTENANCE_KINDS = (
    "inspection",
    "cleaning",
    "media-change",
    "lamp-change",
    "calibration",
    "repair",
    "overhaul",
)
# Default maintenance interval in days per equipment kind.
DEFAULT_INTERVALS = {
    "pump": 90,
    "filter": 30,
    "chiller": 90,
    "heater": 90,
    "uv-steriliser": 180,
    "skimmer": 14,
    "light": 180,
    "sensor": 30,
    "ozone": 60,
    "backup-power": 30,
}
CRITICAL_KINDS = ("pump", "filter", "chiller", "heater", "backup-power")
# Kinds every stocked tank needs running; large tanks also need
# backup power, marine systems a skimmer.
BASE_REQUIRED_KINDS = ("pump", "filter")
LARGE_TANK_LITRES = 50_000.0
# Statuses that count as providing life support right now.
SUPPORTING_STATUSES = ("running", "degraded")


def required_kinds(tank: Row) -> tuple[str, ...]:
    kinds = list(BASE_REQUIRED_KINDS)
    if float(tank["volume_litres"]) >= LARGE_TANK_LITRES:
        kinds.append("backup-power")
    if tank["salinity_class"] == "marine":
        kinds.append("skimmer")
    return tuple(kinds)


def lost_critical_kinds(store: Store, tank_code: str) -> list[str]:
    """Critical kinds the tank has units of but none supporting."""
    lost = []
    for kind in CRITICAL_KINDS:
        units = store.all(
            "SELECT status FROM equipment WHERE tank_code = ? AND kind = ?"
            " AND critical = 1 AND status != 'decommissioned'",
            (tank_code, kind),
        )
        if units and not any(u["status"] in SUPPORTING_STATUSES for u in units):
            lost.append(kind)
    return lost


def assert_tank_life_support(store: Store, tank: Row) -> None:
    """Refuse placement into a tank that lost a critical kind."""
    lost = lost_critical_kinds(store, str(tank["code"]))
    if lost:
        raise ConflictError(
            f"tank {tank['code']} has no running {' or '.join(lost)};"
            " restore life support before moving animals in",
            code="life_support_down",
        )


def _open_outage(store: Store, code: str) -> Row | None:
    return store.one(
        "SELECT * FROM equipment_outages WHERE equipment_code = ?"
        " AND restored_on IS NULL",
        (code,),
    )


def _close_outage(conn: object, store: Store, actor: str, unit: Row, on: str) -> None:
    outage = _open_outage(store, str(unit["code"]))
    if outage is None:
        return
    restored = max(on, str(outage["went_down_on"]))
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE equipment_outages SET restored_on = ?, updated_at = ?" " WHERE id = ?",
        (restored, now_iso(), outage["id"]),
    )
    days = (
        date.fromisoformat(restored) - date.fromisoformat(str(outage["went_down_on"]))
    ).days
    store.audit(
        conn,  # type: ignore[arg-type]
        actor,
        "outage_close",
        "equipment",
        str(unit["code"]),
        f"outage #{outage['id']} restored on {restored} after {days} day(s)",
    )


def get_equipment(store: Store, code: str) -> Row:
    code = validate_code(code, "equipment code")
    row = store.one("SELECT * FROM equipment WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"equipment {code} does not exist", code="equipment_not_found"
        )
    return row


def create_equipment(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    tank_code: str | None = None,
    exhibit_code: str | None = None,
    manufacturer: str = "",
    model: str = "",
    installed_on: str | None = None,
    maintenance_interval_days: int | None = None,
    critical: bool | None = None,
    purchase_cost: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "equipment code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, KINDS, "kind")
    if bool(tank_code) == bool(exhibit_code):
        raise ValidationError(
            "equipment belongs to exactly one of --tank or --exhibit",
            code="owner_required",
        )
    interval = (
        validate_int(
            maintenance_interval_days,
            "maintenance_interval_days",
            minimum=1,
            maximum=3650,
        )
        if maintenance_interval_days is not None
        else DEFAULT_INTERVALS[kind]
    )
    installed = (
        parse_date(installed_on, "installed_on") if installed_on else today_iso()
    )
    manufacturer = optional_text(manufacturer, "manufacturer", max_len=120)
    model = optional_text(model, "model", max_len=120)
    notes = optional_text(notes, "notes")
    cost_cents = (
        parse_money_cents(purchase_cost, "purchase_cost")
        if purchase_cost is not None
        else None
    )
    if cost_cents is not None and cost_cents < 0:
        raise ValidationError("purchase_cost must not be negative")
    is_critical = kind in CRITICAL_KINDS if critical is None else critical
    next_due = (date.fromisoformat(installed) + timedelta(days=interval)).isoformat()
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        if tank and tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        if conn.execute("SELECT 1 FROM equipment WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"equipment {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO equipment (code, name, kind, tank_code,"
            " exhibit_code, manufacturer, model, status, critical,"
            " installed_on, maintenance_interval_days, next_maintenance_on,"
            " purchase_cost_cents, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                tank["code"] if tank else None,
                exhibit["code"] if exhibit else None,
                manufacturer,
                model,
                1 if is_critical else 0,
                installed,
                interval,
                next_due,
                cost_cents,
                notes,
                stamp,
                stamp,
            ),
        )
        owner = str(tank["code"]) if tank else str(exhibit["code"]) if exhibit else ""
        store.audit(
            conn,
            actor,
            "create",
            "equipment",
            code,
            f"{kind} on {owner}, maintenance every {interval}d",
        )
    return equipment_summary(store, code)


def equipment_summary(store: Store, code: str) -> Row:
    row = get_equipment(store, code)
    row["critical"] = bool(row["critical"])
    if row["purchase_cost_cents"] is not None:
        row["purchase_cost"] = format_money(int(row["purchase_cost_cents"]))
    row["maintenance_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM maintenance_records WHERE equipment_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["maintenance_cost_cents"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(cost_cents), 0) FROM maintenance_records"
            " WHERE equipment_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["maintenance_cost"] = format_money(row["maintenance_cost_cents"])
    row["failure_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM equipment_outages WHERE equipment_code = ?",
            (row["code"],),
        )
        or 0
    )
    open_outage = _open_outage(store, str(row["code"]))
    row["open_outage"] = open_outage
    row["latest_readings"] = store.all(
        "SELECT r.* FROM equipment_readings r WHERE r.equipment_code = ?"
        " AND r.id = (SELECT MAX(id) FROM equipment_readings"
        "   WHERE equipment_code = r.equipment_code AND kind = r.kind)"
        " ORDER BY r.kind",
        (row["code"],),
    )
    return row


def list_equipment(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, KINDS, "kind"))
    sql = "SELECT * FROM equipment"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["critical"] = bool(row["critical"])
    return rows


def set_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    changed_on = parse_date(on, "on") if on else today_iso()
    if status in ("down", "degraded") and not reason:
        raise ValidationError(
            f"marking equipment {status} needs a reason saying what failed",
            code="reason_required",
        )
    with store.mutate(actor) as conn:
        unit = get_equipment(store, code)
        current = str(unit["status"])
        if status == current:
            raise ConflictError(
                f"equipment {unit['code']} is already {status}", code="no_change"
            )
        if status not in TRANSITIONS[current]:
            raise ConflictError(
                f"equipment cannot go from {current} to {status};"
                " repair through maintenance first",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE equipment SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "equipment",
            str(unit["code"]),
            f"{current} -> {status}" + (f": {reason}" if reason else ""),
        )
        if status == "down" and _open_outage(store, str(unit["code"])) is None:
            cursor = conn.execute(
                "INSERT INTO equipment_outages (equipment_code, tank_code,"
                " went_down_on, reason, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    unit["code"],
                    unit["tank_code"],
                    changed_on,
                    reason,
                    now_iso(),
                    now_iso(),
                ),
            )
            outage_id = int(cursor.lastrowid or 0)
            task_id = None
            if (
                unit["critical"]
                and unit["tank_code"]
                and tanks_mod.resident_count(store, str(unit["tank_code"]))
            ):
                stamp = now_iso()
                task_cursor = conn.execute(
                    "INSERT INTO keeper_tasks (title, kind, priority,"
                    " status, keeper_code, tank_code, exhibit_code,"
                    " due_on, due_minute, recurrence_days, notes,"
                    " created_at, updated_at) VALUES (?, 'maintenance',"
                    " 'urgent', 'open', NULL, ?, NULL, ?, NULL, NULL,"
                    " ?, ?, ?)",
                    (
                        f"Critical {unit['kind']} {unit['code']} down in"
                        f" {unit['tank_code']}: {reason}",
                        unit["tank_code"],
                        changed_on,
                        f"Outage #{outage_id}; tank is occupied and this"
                        " unit is critical life support.",
                        stamp,
                        stamp,
                    ),
                )
                task_id = int(task_cursor.lastrowid or 0)
                conn.execute(
                    "UPDATE equipment_outages SET task_id = ? WHERE id = ?",
                    (task_id, outage_id),
                )
            store.audit(
                conn,
                actor,
                "outage_open",
                "equipment",
                str(unit["code"]),
                f"outage #{outage_id} opened on {changed_on}: {reason}"
                + (f"; urgent task #{task_id} raised" if task_id else ""),
            )
        if status in SUPPORTING_STATUSES or status == "decommissioned":
            _close_outage(conn, store, actor, unit, changed_on)
    return equipment_summary(store, code)


def record_reading(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    value: float,
    expected_min: float | None = None,
    expected_max: float | None = None,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, READING_KINDS, "kind")
    value = validate_float(value, "value", minimum=-1e7, maximum=1e7)
    low = (
        validate_float(expected_min, "expected_min", minimum=-1e7, maximum=1e7)
        if expected_min is not None
        else None
    )
    high = (
        validate_float(expected_max, "expected_max", minimum=-1e7, maximum=1e7)
        if expected_max is not None
        else None
    )
    if low is not None and high is not None and low > high:
        raise ValidationError(
            "expected_min must not exceed expected_max", code="invalid_range"
        )
    read = parse_date(read_on, "read_on") if read_on else today_iso()
    notes = optional_text(notes, "notes")
    in_band = (low is None or value >= low) and (high is None or value <= high)
    with store.mutate(actor) as conn:
        unit = get_equipment(store, code)
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"equipment {unit['code']} is decommissioned",
                code="equipment_decommissioned",
            )
        cursor = conn.execute(
            "INSERT INTO equipment_readings (equipment_code, kind, value,"
            " expected_min, expected_max, in_band, read_on, read_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                kind,
                value,
                low,
                high,
                1 if in_band else 0,
                read,
                actor,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        degraded = False
        if not in_band and unit["status"] == "running":
            conn.execute(
                "UPDATE equipment SET status = 'degraded', updated_at = ?"
                " WHERE code = ?",
                (now_iso(), unit["code"]),
            )
            degraded = True
        store.audit(
            conn,
            actor,
            "reading",
            "equipment",
            str(unit["code"]),
            f"{kind} {value:g} on {read}"
            + ("" if in_band else " OUT OF BAND")
            + ("; marked degraded" if degraded else ""),
        )
    row = (
        store.one("SELECT * FROM equipment_readings WHERE id = ?", (reading_id,)) or {}
    )
    row["in_band"] = bool(row["in_band"])
    row["equipment_status"] = get_equipment(store, code)["status"]
    return row


def list_readings(
    store: Store, code: str, *, kind: str | None = None, limit: int = 50
) -> list[Row]:
    unit = get_equipment(store, code)
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses = ["equipment_code = ?"]
    params: list[object] = [unit["code"]]
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, READING_KINDS, "kind"))
    # Clauses are fixed strings; values stay parameterised.
    sql = (
        "SELECT * FROM equipment_readings WHERE "  # noqa: S608
        + " AND ".join(clauses)
        + " ORDER BY read_on DESC, id DESC LIMIT ?"
    )
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["in_band"] = bool(row["in_band"])
    return rows


def record_maintenance(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    done_on: str | None = None,
    cost: str | None = None,
    downtime_hours: float = 0,
    notes: str = "",
    return_to_service: bool = True,
) -> Row:
    kind = validate_choice(kind, MAINTENANCE_KINDS, "kind")
    done = parse_date(done_on, "done_on") if done_on else today_iso()
    cost_cents = parse_money_cents(cost, "cost") if cost is not None else 0
    if cost_cents < 0:
        raise ValidationError("cost must not be negative")
    downtime_hours = validate_float(
        downtime_hours, "downtime_hours", minimum=0, maximum=100_000
    )
    notes = optional_text(notes, "notes", max_len=1000)
    with store.mutate(actor) as conn:
        unit = get_equipment(store, code)
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"equipment {unit['code']} is decommissioned",
                code="equipment_decommissioned",
            )
        cursor = conn.execute(
            "INSERT INTO maintenance_records (equipment_code, kind,"
            " done_on, done_by, cost_cents, downtime_hours, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                kind,
                done,
                actor,
                cost_cents,
                downtime_hours,
                notes,
                now_iso(),
            ),
        )
        record_id = int(cursor.lastrowid or 0)
        next_due = (
            date.fromisoformat(done)
            + timedelta(days=int(unit["maintenance_interval_days"]))
        ).isoformat()
        new_status = str(unit["status"])
        if return_to_service and new_status in ("down", "degraded", "maintenance"):
            new_status = "running"
        conn.execute(
            "UPDATE equipment SET status = ?, last_maintenance_on = ?,"
            " next_maintenance_on = ?, updated_at = ? WHERE code = ?",
            (new_status, done, next_due, now_iso(), unit["code"]),
        )
        if new_status in SUPPORTING_STATUSES:
            _close_outage(conn, store, actor, unit, done)
        store.audit(
            conn,
            actor,
            "maintenance",
            "equipment",
            str(unit["code"]),
            f"{kind} on {done} cost {format_money(cost_cents)}"
            f" downtime {downtime_hours:g}h; next due {next_due}",
        )
    row = (
        store.one("SELECT * FROM maintenance_records WHERE id = ?", (record_id,)) or {}
    )
    row["cost"] = format_money(int(row["cost_cents"]))
    row["equipment_status"] = new_status
    row["next_maintenance_on"] = next_due
    return row


def maintenance_history(store: Store, code: str, *, limit: int = 50) -> list[Row]:
    unit = get_equipment(store, code)
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    rows = store.all(
        "SELECT * FROM maintenance_records WHERE equipment_code = ?"
        " ORDER BY done_on DESC, id DESC LIMIT ?",
        (unit["code"], limit),
    )
    for row in rows:
        row["cost"] = format_money(int(row["cost_cents"]))
    return rows


def maintenance_due(store: Store, *, on: str | None = None) -> list[Row]:
    reference = date.fromisoformat(on or today_iso())
    rows = store.all(
        "SELECT * FROM equipment WHERE status != 'decommissioned'"
        " AND next_maintenance_on <= ?"
        " ORDER BY critical DESC, next_maintenance_on, code",
        (reference.isoformat(),),
    )
    for row in rows:
        row["critical"] = bool(row["critical"])
        row["days_overdue"] = (
            reference - date.fromisoformat(str(row["next_maintenance_on"]))
        ).days
    return rows


def tank_risk_report(store: Store, *, on: str | None = None) -> Row:
    """Occupied tanks whose critical life support is down or overdue."""
    reference = date.fromisoformat(on or today_iso())
    risks = []
    for tank in tanks_mod.list_tanks(store):
        if tank["status"] in ("decommissioned", "maintenance"):
            continue
        residents = tanks_mod.resident_count(store, str(tank["code"]))
        units = list_equipment(store, tank_code=str(tank["code"]))
        down = [u for u in units if u["status"] == "down"]
        degraded = [u for u in units if u["status"] == "degraded"]
        overdue = [
            u
            for u in units
            if u["status"] != "decommissioned"
            and date.fromisoformat(str(u["next_maintenance_on"])) < reference
        ]
        critical_down = [u for u in down if u["critical"]]
        if not (down or degraded or overdue):
            continue
        risks.append(
            {
                "tank_code": tank["code"],
                "tank_status": tank["status"],
                "resident_count": residents,
                "risk": (
                    "critical"
                    if critical_down and residents
                    else "high"
                    if down or (degraded and residents)
                    else "medium"
                ),
                "down": [u["code"] for u in down],
                "degraded": [u["code"] for u in degraded],
                "maintenance_overdue": [u["code"] for u in overdue],
            }
        )
    order = {"critical": 0, "high": 1, "medium": 2}
    risks.sort(key=lambda r: (order[str(r["risk"])], str(r["tank_code"])))
    return {"as_of": reference.isoformat(), "tanks_at_risk": risks}


def redundancy_report(store: Store) -> Row:
    """Per-tank life-support coverage and single points of failure."""
    tanks = []
    single_points = 0
    uncovered = 0
    for tank in tanks_mod.list_tanks(store):
        if tank["status"] in ("decommissioned", "maintenance"):
            continue
        units = list_equipment(store, tank_code=str(tank["code"]))
        coverage = {}
        for kind in required_kinds(tank):
            of_kind = [u for u in units if u["kind"] == kind]
            supporting = [u for u in of_kind if u["status"] in SUPPORTING_STATUSES]
            if not of_kind:
                state = "missing"
            elif not supporting:
                state = "down"
            elif len(supporting) == 1:
                state = "single-point"
            else:
                state = "redundant"
            coverage[kind] = {
                "units": len(of_kind),
                "supporting": len(supporting),
                "state": state,
            }
            if state == "single-point":
                single_points += 1
            if state in ("missing", "down"):
                uncovered += 1
        tanks.append(
            {
                "tank_code": tank["code"],
                "tank_status": tank["status"],
                "resident_count": tanks_mod.resident_count(store, str(tank["code"])),
                "coverage": coverage,
                "lost_critical_kinds": lost_critical_kinds(store, str(tank["code"])),
            }
        )
    return {
        "tanks": tanks,
        "single_points_of_failure": single_points,
        "uncovered_required_kinds": uncovered,
    }


def outage_report(store: Store, *, as_of: str | None = None) -> Row:
    """Open outages, restore times and repeat-failure units."""
    reference = parse_date(as_of, "as_of") if as_of else today_iso()
    reference_day = date.fromisoformat(reference)
    outages = store.all(
        "SELECT o.*, e.kind, e.critical FROM equipment_outages o"
        " JOIN equipment e ON e.code = o.equipment_code ORDER BY o.id"
    )
    open_rows = []
    restore_days: list[int] = []
    downtime_by_kind: dict[str, int] = {}
    failures_by_unit: dict[str, int] = {}
    for outage in outages:
        went = date.fromisoformat(str(outage["went_down_on"]))
        failures_by_unit[str(outage["equipment_code"])] = (
            failures_by_unit.get(str(outage["equipment_code"]), 0) + 1
        )
        if outage["restored_on"]:
            days = (date.fromisoformat(str(outage["restored_on"])) - went).days
            restore_days.append(days)
        else:
            days = max(0, (reference_day - went).days)
            open_rows.append(
                {
                    "id": outage["id"],
                    "equipment_code": outage["equipment_code"],
                    "kind": outage["kind"],
                    "critical": bool(outage["critical"]),
                    "tank_code": outage["tank_code"],
                    "went_down_on": outage["went_down_on"],
                    "days_down": days,
                    "reason": outage["reason"],
                    "task_id": outage["task_id"],
                }
            )
        downtime_by_kind[str(outage["kind"])] = (
            downtime_by_kind.get(str(outage["kind"]), 0) + days
        )
    open_rows.sort(key=lambda r: (-int(r["days_down"]), int(r["id"])))
    return {
        "as_of": reference,
        "open_outages": open_rows,
        "open_count": len(open_rows),
        "closed_count": len(restore_days),
        "median_days_to_restore": median(restore_days),
        "downtime_days_by_kind": downtime_by_kind,
        "repeat_failure_units": {
            code: count
            for code, count in sorted(failures_by_unit.items())
            if count >= 2
        },
    }
