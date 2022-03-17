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
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.values import (
    format_money,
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
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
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
