"""Water care: water changes, chemical dosing and salt stock.

Life-support chemistry is arithmetic with animals attached, so the
calculations live here once and every entry point uses them:

* A water change of fraction ``f`` with source water at value ``s``
  moves a dissolved parameter from ``v`` to ``v*(1-f) + s*f`` -- used
  to predict nitrate and salinity after a change before it happens.
* Salt for replacement water is ``litres * salinity_ppt / 1000`` kg
  (a part per thousand is a gram per litre), drawn from a tracked
  salt stock that refuses to go negative.
* A dosing product's potency is how much it raises its parameter per
  unit dosed per 100 litres, so the dose to move a tank from current
  to target is ``(target-current) * volume/100 / potency``. Safe
  daily-change caps per parameter split large corrections over days
  instead of shocking the animals.
* Schedules (water changes and dosing plans) advance only when the
  work is recorded against them, and overdue work is listable.
* Guards: routine changes over 50% need an emergency/chemistry
  justification, salinity may not swing more than 2 ppt in a routine
  change, expired or inactive products cannot be dosed, and stock
  cannot be overdrawn.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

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

CHANGE_KINDS = ("routine", "emergency", "chemistry", "maintenance", "acclimation")
PARAMETERS = (
    "alkalinity",
    "calcium",
    "magnesium",
    "ph",
    "salinity",
    "nitrate",
    "phosphate",
    "iodine",
    "iron",
)
PARAMETER_UNITS = {
    "alkalinity": "dKH",
    "calcium": "mg/L",
    "magnesium": "mg/L",
    "ph": "",
    "salinity": "ppt",
    "nitrate": "mg/L",
    "phosphate": "mg/L",
    "iodine": "mg/L",
    "iron": "mg/L",
}
# Largest safe one-day rise per parameter; bigger corrections are
# split across days by calculate_dose.
MAX_DAILY_RISE = {
    "alkalinity": 1.0,
    "calcium": 20.0,
    "magnesium": 50.0,
    "ph": 0.2,
    "salinity": 1.0,
    "nitrate": 5.0,
    "phosphate": 0.1,
    "iodine": 0.03,
    "iron": 0.1,
}
# Plausible target bands, used to reject nonsense targets early.
TARGET_BANDS = {
    "alkalinity": (4.0, 16.0),
    "calcium": (200.0, 600.0),
    "magnesium": (800.0, 1600.0),
    "ph": (6.0, 9.0),
    "salinity": (0.0, 45.0),
    "nitrate": (0.0, 200.0),
    "phosphate": (0.0, 5.0),
    "iodine": (0.0, 0.2),
    "iron": (0.0, 1.0),
}
ROUTINE_MAX_PERCENT = 50.0
ROUTINE_MAX_SALINITY_SWING_PPT = 2.0
ROUTINE_MAX_TEMP_SWING_C = 2.0


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _add_days(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _days_between(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


# -- pure calculations --------------------------------------------------


def diluted_value(current: float, source: float, fraction: float) -> float:
    """Parameter value after replacing ``fraction`` of the water."""
    return current * (1.0 - fraction) + source * fraction


def salt_kg_for(litres: float, salinity_ppt: float) -> float:
    """Kilograms of salt mix for ``litres`` at ``salinity_ppt``."""
    return litres * salinity_ppt / 1000.0


def dose_amount_for(
    *,
    volume_litres: float,
    current: float,
    target: float,
    potency: float,
) -> float:
    """Units of product to move a tank from current to target.

    Potency is the parameter rise per unit dosed per 100 litres.
    """
    return (target - current) * (volume_litres / 100.0) / potency


def calculate_water_change(
    store: Store,
    tank_code: str,
    *,
    percent_change: float,
    source_salinity_ppt: float | None = None,
    source_temp_c: float | None = None,
    nitrate_mg_l: float | None = None,
    salinity_ppt: float | None = None,
    temperature_c: float | None = None,
) -> Row:
    """Preview a water change without recording it."""
    tank = tanks_mod.get_tank(store, tank_code)
    pct = validate_float(percent_change, "percent", minimum=0.1, maximum=100.0)
    fraction = pct / 100.0
    volume = float(tank["volume_litres"]) * fraction
    result: Row = {
        "tank_code": tank["code"],
        "tank_volume_litres": float(tank["volume_litres"]),
        "percent": pct,
        "change_volume_litres": round(volume, 1),
        "salt_kg": (
            round(salt_kg_for(volume, source_salinity_ppt), 3)
            if source_salinity_ppt is not None
            else None
        ),
        "predicted_nitrate_mg_l": (
            round(diluted_value(nitrate_mg_l, 0.0, fraction), 2)
            if nitrate_mg_l is not None
            else None
        ),
        "predicted_salinity_ppt": (
            round(diluted_value(salinity_ppt, source_salinity_ppt, fraction), 3)
            if salinity_ppt is not None and source_salinity_ppt is not None
            else None
        ),
        "predicted_temperature_c": (
            round(diluted_value(temperature_c, source_temp_c, fraction), 2)
            if temperature_c is not None and source_temp_c is not None
            else None
        ),
    }
    warnings: list[str] = []
    if pct > ROUTINE_MAX_PERCENT:
        warnings.append(
            f"{pct:g}% exceeds the routine maximum of "
            f"{ROUTINE_MAX_PERCENT:g}%; record it as emergency or chemistry"
        )
    if (
        result["predicted_salinity_ppt"] is not None
        and salinity_ppt is not None
        and abs(float(result["predicted_salinity_ppt"]) - salinity_ppt)
        > ROUTINE_MAX_SALINITY_SWING_PPT
    ):
        warnings.append("salinity swing exceeds 2 ppt")
    if (
        result["predicted_temperature_c"] is not None
        and temperature_c is not None
        and abs(float(result["predicted_temperature_c"]) - temperature_c)
        > ROUTINE_MAX_TEMP_SWING_C
    ):
        warnings.append("temperature swing exceeds 2 C")
    result["warnings"] = warnings
    return result


def calculate_dose(
    store: Store,
    tank_code: str,
    product_code: str,
    *,
    current: float,
    target: float,
) -> Row:
    """Preview a dose, split over days when the rise is too fast."""
    tank = tanks_mod.get_tank(store, tank_code)
    product = get_product(store, product_code)
    parameter = str(product["parameter"])
    low, high = TARGET_BANDS[parameter]
    current = validate_float(current, "current", minimum=0.0)
    target = validate_float(target, "target", minimum=low, maximum=high)
    if target <= current:
        raise ValidationError(
            f"target {target:g} is not above current {current:g}; dosing "
            f"{product['code']} only raises {parameter} -- use a water "
            "change to lower it",
            code="target_not_above_current",
        )
    rise = target - current
    total = dose_amount_for(
        volume_litres=float(tank["volume_litres"]),
        current=current,
        target=target,
        potency=float(product["potency"]),
    )
    cap = MAX_DAILY_RISE[parameter]
    days = max(1, math.ceil(rise / cap))
    per_day = total / days
    return {
        "tank_code": tank["code"],
        "product_code": product["code"],
        "parameter": parameter,
        "unit": PARAMETER_UNITS[parameter],
        "dose_unit": product["unit"],
        "current": current,
        "target": target,
        "rise": round(rise, 4),
        "max_daily_rise": cap,
        "total_amount": round(total, 3),
        "days": days,
        "amount_per_day": round(per_day, 3),
        "stock_amount": float(product["stock_amount"]),
        "stock_sufficient": float(product["stock_amount"]) >= total,
        "days_of_stock_at_this_rate": (
            int(float(product["stock_amount"]) // per_day) if per_day > 0 else None
        ),
    }


# -- salt stock ---------------------------------------------------------


def salt_stock(store: Store) -> Row:
    row = store.one("SELECT * FROM salt_stock WHERE id = 1") or {
        "kg": 0.0,
        "reorder_kg": 0.0,
        "updated_at": "",
    }
    row["low"] = float(row["kg"]) <= float(row["reorder_kg"])
    return row


def restock_salt(
    store: Store,
    actor: str,
    *,
    kg: float,
    reorder_kg: float | None = None,
) -> Row:
    kg = validate_float(kg, "kg", minimum=0.001)
    if reorder_kg is not None:
        reorder_kg = validate_float(reorder_kg, "reorder_kg", minimum=0.0)
    with store.mutate(actor) as conn:
        current = salt_stock(store)
        new_kg = float(current["kg"]) + kg
        conn.execute(
            "INSERT INTO salt_stock (id, kg, reorder_kg, updated_at)"
            " VALUES (1, ?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET kg = excluded.kg,"
            " reorder_kg = excluded.reorder_kg,"
            " updated_at = excluded.updated_at",
            (
                new_kg,
                reorder_kg if reorder_kg is not None else current["reorder_kg"],
                now_iso(),
            ),
        )
        store.audit(
            conn, actor, "restock", "salt", "SALT", f"+{kg:g} kg -> {new_kg:g} kg"
        )
    return salt_stock(store)


# -- water change schedules ---------------------------------------------


def create_schedule(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    percent_change: float,
    interval_days: int,
    first_due_on: str | None = None,
    source_salinity_ppt: float | None = None,
    source_temp_c: float | None = None,
    notes: str = "",
) -> Row:
    pct = validate_float(percent_change, "percent", minimum=0.1, maximum=100.0)
    if pct > ROUTINE_MAX_PERCENT:
        raise ValidationError(
            f"a routine schedule cannot exceed {ROUTINE_MAX_PERCENT:g}% " "per change",
            code="percent_too_large",
        )
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=365)
    if source_salinity_ppt is not None:
        source_salinity_ppt = validate_float(
            source_salinity_ppt, "source_salinity_ppt", minimum=0.0, maximum=60.0
        )
    if source_temp_c is not None:
        source_temp_c = validate_float(
            source_temp_c, "source_temp_c", minimum=-2.0, maximum=40.0
        )
    due = _date_or_today(first_due_on, "first_due_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
            )
        if tank["salinity_class"] == "fresh" and (source_salinity_ppt or 0) > 1:
            raise ConflictError(
                f"tank {tank['code']} is freshwater but source salinity "
                f"is {source_salinity_ppt:g} ppt",
                code="salinity_class_mismatch",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO water_change_schedules (tank_code, percent,"
            " interval_days, source_salinity_ppt, source_temp_c, active,"
            " next_due_on, notes, created_at, updated_at) VALUES (?, ?, ?,"
            " ?, ?, 1, ?, ?, ?, ?)",
            (
                tank["code"],
                pct,
                interval_days,
                source_salinity_ppt,
                source_temp_c,
                due,
                notes,
                stamp,
                stamp,
            ),
        )
        schedule_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "water-change-schedule",
            str(schedule_id),
            f"{pct:g}% every {interval_days}d on {tank['code']}",
        )
    return get_schedule(store, schedule_id)


def get_schedule(store: Store, schedule_id: int, *, as_of: str | None = None) -> Row:
    schedule_id = validate_int(schedule_id, "schedule id", minimum=1)
    row = store.one("SELECT * FROM water_change_schedules WHERE id = ?", (schedule_id,))
    if row is None:
        raise NotFoundError(
            f"water change schedule {schedule_id} does not exist",
            code="schedule_not_found",
        )
    return _enrich_schedule(row, as_of=as_of)


def _enrich_schedule(row: Row, *, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    row["active"] = bool(row["active"])
    row["due"] = bool(row["active"]) and day >= str(row["next_due_on"])
    row["days_overdue"] = (
        _days_between(str(row["next_due_on"]), day)
        if row["active"] and day > str(row["next_due_on"])
        else 0
    )
    return row


def list_schedules(
    store: Store,
    *,
    tank_code: str | None = None,
    due_as_of: str | None = None,
    active_only: bool = False,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if active_only:
        clauses.append("active = 1")
    if due_as_of is not None:
        clauses.append("active = 1 AND next_due_on <= ?")
        params.append(parse_date(due_as_of, "due_as_of"))
    sql = "SELECT * FROM water_change_schedules"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY next_due_on, id"
    return [_enrich_schedule(r, as_of=due_as_of) for r in store.all(sql, tuple(params))]


def set_schedule_active(
    store: Store, actor: str, schedule_id: int, *, active: bool, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        schedule = get_schedule(store, schedule_id)
        if bool(schedule["active"]) == active:
            raise ConflictError(
                f"schedule {schedule_id} is already "
                f"{'active' if active else 'inactive'}",
                code="no_change",
            )
        conn.execute(
            "UPDATE water_change_schedules SET active = ?, updated_at = ?"
            " WHERE id = ?",
            (1 if active else 0, now_iso(), schedule_id),
        )
        store.audit(
            conn,
            actor,
            "activate" if active else "deactivate",
            "water-change-schedule",
            str(schedule_id),
            reason,
        )
    return get_schedule(store, schedule_id)


# -- water changes ------------------------------------------------------


def record_water_change(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    percent_change: float | None = None,
    volume_litres: float | None = None,
    kind: str = "routine",
    schedule_id: int | None = None,
    on: str | None = None,
    source_salinity_ppt: float | None = None,
    source_temp_c: float | None = None,
    salinity_before_ppt: float | None = None,
    salinity_after_ppt: float | None = None,
    temperature_before_c: float | None = None,
    temperature_after_c: float | None = None,
    nitrate_before_mg_l: float | None = None,
    reason: str = "",
    use_salt_stock: bool = True,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, CHANGE_KINDS, "kind")
    performed = _date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    notes = optional_text(notes, "notes")
    if percent_change is None and volume_litres is None and schedule_id is None:
        raise ValidationError(
            "a water change needs --percent, --volume-litres or a schedule",
            code="size_required",
        )
    if kind in ("emergency", "chemistry") and not reason:
        raise ValidationError(
            f"a {kind} water change needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
            )
        schedule = None
        if schedule_id is not None:
            schedule = get_schedule(store, schedule_id)
            if schedule["tank_code"] != tank["code"]:
                raise ConflictError(
                    f"schedule {schedule_id} belongs to tank "
                    f"{schedule['tank_code']}, not {tank['code']}",
                    code="schedule_tank_mismatch",
                )
            if not schedule["active"]:
                raise ConflictError(
                    f"schedule {schedule_id} is inactive", code="schedule_inactive"
                )
            if percent_change is None and volume_litres is None:
                percent_change = float(schedule["percent"])
            if source_salinity_ppt is None:
                source_salinity_ppt = schedule["source_salinity_ppt"]
            if source_temp_c is None:
                source_temp_c = schedule["source_temp_c"]
        tank_volume = float(tank["volume_litres"])
        if volume_litres is not None:
            volume = validate_float(volume_litres, "volume_litres", minimum=0.1)
            if volume > tank_volume:
                raise ValidationError(
                    f"volume {volume:g} L exceeds tank volume " f"{tank_volume:g} L",
                    code="volume_exceeds_tank",
                )
            pct = volume / tank_volume * 100.0
        else:
            pct = validate_float(
                float(percent_change or 0), "percent", minimum=0.1, maximum=100.0
            )
            volume = tank_volume * pct / 100.0
        if pct > ROUTINE_MAX_PERCENT and kind == "routine":
            raise ConflictError(
                f"a {pct:g}% change is not routine; record it as "
                "emergency or chemistry with a reason",
                code="percent_too_large",
            )
        if (
            salinity_before_ppt is not None
            and salinity_after_ppt is not None
            and kind == "routine"
            and abs(salinity_after_ppt - salinity_before_ppt)
            > ROUTINE_MAX_SALINITY_SWING_PPT
        ):
            raise ConflictError(
                f"salinity swung {salinity_before_ppt:g} -> "
                f"{salinity_after_ppt:g} ppt in a routine change "
                f"(max {ROUTINE_MAX_SALINITY_SWING_PPT:g} ppt)",
                code="salinity_swing",
            )
        if (
            temperature_before_c is not None
            and temperature_after_c is not None
            and kind == "routine"
            and abs(temperature_after_c - temperature_before_c)
            > ROUTINE_MAX_TEMP_SWING_C
        ):
            raise ConflictError(
                "temperature swung more than "
                f"{ROUTINE_MAX_TEMP_SWING_C:g} C in a routine change",
                code="temperature_swing",
            )
        fraction = pct / 100.0
        predicted_nitrate = (
            round(diluted_value(nitrate_before_mg_l, 0.0, fraction), 2)
            if nitrate_before_mg_l is not None
            else None
        )
        salt_kg = (
            salt_kg_for(volume, source_salinity_ppt) if source_salinity_ppt else 0.0
        )
        if salt_kg > 0 and use_salt_stock:
            stock = salt_stock(store)
            if float(stock["kg"]) < salt_kg:
                raise ConflictError(
                    f"change needs {salt_kg:.1f} kg of salt but only "
                    f"{float(stock['kg']):g} kg is in stock; restock or "
                    "record with --no-salt-stock",
                    code="insufficient_salt",
                )
            conn.execute(
                "UPDATE salt_stock SET kg = kg - ?, updated_at = ? WHERE id = 1",
                (salt_kg, now_iso()),
            )
        cursor = conn.execute(
            "INSERT INTO water_changes (tank_code, schedule_id,"
            " performed_on, performed_by, kind, volume_litres, percent,"
            " source_salinity_ppt, source_temp_c, salinity_before_ppt,"
            " salinity_after_ppt, temperature_before_c,"
            " temperature_after_c, nitrate_before_mg_l,"
            " predicted_nitrate_mg_l, salt_kg, reason, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                tank["code"],
                schedule_id,
                performed,
                actor,
                kind,
                round(volume, 2),
                round(pct, 3),
                source_salinity_ppt,
                source_temp_c,
                salinity_before_ppt,
                salinity_after_ppt,
                temperature_before_c,
                temperature_after_c,
                nitrate_before_mg_l,
                predicted_nitrate,
                round(salt_kg, 3),
                reason,
                notes,
                now_iso(),
            ),
        )
        change_id = int(cursor.lastrowid or 0)
        if schedule is not None:
            conn.execute(
                "UPDATE water_change_schedules SET last_done_on = ?,"
                " next_due_on = ?, updated_at = ? WHERE id = ?",
                (
                    performed,
                    _add_days(performed, int(schedule["interval_days"])),
                    now_iso(),
                    schedule_id,
                ),
            )
        store.audit(
            conn,
            actor,
            "record",
            "water-change",
            str(change_id),
            f"{kind} {pct:g}% ({volume:g} L) on {tank['code']}"
            + (f": {reason}" if reason else ""),
        )
    return get_water_change(store, change_id)


def get_water_change(store: Store, change_id: int) -> Row:
    change_id = validate_int(change_id, "water change id", minimum=1)
    row = store.one("SELECT * FROM water_changes WHERE id = ?", (change_id,))
    if row is None:
        raise NotFoundError(
            f"water change {change_id} does not exist", code="change_not_found"
        )
    return row


def list_water_changes(
    store: Store,
    *,
    tank_code: str | None = None,
    kind: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, CHANGE_KINDS, "kind"))
    if date_from is not None:
        clauses.append("performed_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("performed_on <= ?")
        params.append(parse_date(date_to, "to"))
    sql = "SELECT * FROM water_changes"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY performed_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- dosing products, plans, events -------------------------------------


def create_product(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    parameter: str,
    potency: float,
    unit: str = "ml",
    stock_amount: float = 0.0,
    reorder_level: float = 0.0,
    expires_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "product code")
    name = validate_text(name, "name")
    parameter = validate_choice(parameter, PARAMETERS, "parameter")
    potency = validate_float(potency, "potency", minimum=0.000001)
    unit = validate_choice(unit, ("ml", "g"), "unit")
    stock_amount = validate_float(stock_amount, "stock_amount", minimum=0.0)
    reorder_level = validate_float(reorder_level, "reorder_level", minimum=0.0)
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM dosing_products WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"dosing product {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO dosing_products (code, name, parameter, potency,"
            " unit, stock_amount, reorder_level, expires_on, active,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, 1, ?, ?, ?)",
            (
                code,
                name,
                parameter,
                potency,
                unit,
                stock_amount,
                reorder_level,
                expires,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn, actor, "create", "dosing-product", code, f"{parameter} {name}"
        )
    return get_product(store, code)


def get_product(store: Store, code: str) -> Row:
    code = validate_code(code, "product code")
    row = store.one("SELECT * FROM dosing_products WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"dosing product {code} does not exist", code="product_not_found"
        )
    return _enrich_product(row)


def _enrich_product(row: Row) -> Row:
    row["active"] = bool(row["active"])
    row["low_stock"] = float(row["stock_amount"]) <= float(row["reorder_level"])
    row["expired"] = bool(row["expires_on"] and row["expires_on"] < today_iso())
    row["parameter_unit"] = PARAMETER_UNITS[str(row["parameter"])]
    row["max_daily_rise"] = MAX_DAILY_RISE[str(row["parameter"])]
    return row


def list_products(
    store: Store, *, parameter: str | None = None, low_stock_only: bool = False
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if parameter is not None:
        clauses.append("parameter = ?")
        params.append(validate_choice(parameter, PARAMETERS, "parameter"))
    if low_stock_only:
        clauses.append("stock_amount <= reorder_level")
    sql = "SELECT * FROM dosing_products"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_product(r) for r in store.all(sql, tuple(params))]


def restock_product(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: float,
    expires_on: str | None = None,
) -> Row:
    amount = validate_float(amount, "amount", minimum=0.001)
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    with store.mutate(actor) as conn:
        product = get_product(store, code)
        conn.execute(
            "UPDATE dosing_products SET stock_amount = stock_amount + ?,"
            " expires_on = COALESCE(?, expires_on), updated_at = ?"
            " WHERE code = ?",
            (amount, expires, now_iso(), product["code"]),
        )
        store.audit(
            conn,
            actor,
            "restock",
            "dosing-product",
            str(product["code"]),
            f"+{amount:g} {product['unit']}",
        )
    return get_product(store, code)


def set_product_active(
    store: Store, actor: str, code: str, *, active: bool, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        product = get_product(store, code)
        if bool(product["active"]) == active:
            raise ConflictError(
                f"product {code} is already {'active' if active else 'inactive'}",
                code="no_change",
            )
        conn.execute(
            "UPDATE dosing_products SET active = ?, updated_at = ? WHERE code = ?",
            (1 if active else 0, now_iso(), product["code"]),
        )
        store.audit(
            conn,
            actor,
            "activate" if active else "deactivate",
            "dosing-product",
            str(product["code"]),
            reason,
        )
    return get_product(store, code)


def create_plan(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    product_code: str,
    target_value: float,
    dose_amount: float,
    interval_days: int = 1,
    first_due_on: str | None = None,
    notes: str = "",
) -> Row:
    dose_amount = validate_float(dose_amount, "dose_amount", minimum=0.001)
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=90)
    due = _date_or_today(first_due_on, "first_due_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        product = get_product(store, product_code)
        parameter = str(product["parameter"])
        low, high = TARGET_BANDS[parameter]
        target_value = validate_float(
            target_value, "target_value", minimum=low, maximum=high
        )
        if parameter in ("alkalinity", "calcium", "magnesium") and (
            tank["salinity_class"] == "fresh"
        ):
            raise ConflictError(
                f"{parameter} dosing is reef chemistry; tank "
                f"{tank['code']} is freshwater",
                code="salinity_class_mismatch",
            )
        # The planned dose must not raise the parameter faster than the
        # safe daily cap, averaged over its interval.
        rise_per_dose = (
            float(product["potency"])
            * dose_amount
            / (float(tank["volume_litres"]) / 100.0)
        )
        if rise_per_dose / interval_days > MAX_DAILY_RISE[parameter]:
            raise ConflictError(
                f"planned dose raises {parameter} by {rise_per_dose:.3g} "
                f"{PARAMETER_UNITS[parameter]} every {interval_days}d, "
                f"above the safe {MAX_DAILY_RISE[parameter]:g}/day",
                code="dose_too_fast",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO dosing_plans (tank_code, product_code,"
            " target_value, dose_amount, interval_days, active,"
            " next_due_on, notes, created_at, updated_at) VALUES (?, ?, ?,"
            " ?, ?, 1, ?, ?, ?, ?)",
            (
                tank["code"],
                product["code"],
                target_value,
                dose_amount,
                interval_days,
                due,
                notes,
                stamp,
                stamp,
            ),
        )
        plan_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "dosing-plan",
            str(plan_id),
            f"{dose_amount:g} {product['unit']} {product['code']} every "
            f"{interval_days}d on {tank['code']}",
        )
    return get_plan(store, plan_id)


def get_plan(store: Store, plan_id: int, *, as_of: str | None = None) -> Row:
    plan_id = validate_int(plan_id, "plan id", minimum=1)
    row = store.one(
        "SELECT p.*, pr.parameter, pr.unit FROM dosing_plans p"
        " JOIN dosing_products pr ON pr.code = p.product_code WHERE p.id = ?",
        (plan_id,),
    )
    if row is None:
        raise NotFoundError(
            f"dosing plan {plan_id} does not exist", code="plan_not_found"
        )
    return _enrich_plan(row, as_of=as_of)


def _enrich_plan(row: Row, *, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    row["active"] = bool(row["active"])
    row["due"] = bool(row["active"]) and day >= str(row["next_due_on"])
    row["days_overdue"] = (
        _days_between(str(row["next_due_on"]), day)
        if row["active"] and day > str(row["next_due_on"])
        else 0
    )
    return row


def list_plans(
    store: Store,
    *,
    tank_code: str | None = None,
    due_as_of: str | None = None,
    active_only: bool = False,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("p.tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if active_only:
        clauses.append("p.active = 1")
    if due_as_of is not None:
        clauses.append("p.active = 1 AND p.next_due_on <= ?")
        params.append(parse_date(due_as_of, "due_as_of"))
    sql = (
        "SELECT p.*, pr.parameter, pr.unit FROM dosing_plans p"
        " JOIN dosing_products pr ON pr.code = p.product_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY p.next_due_on, p.id"
    return [_enrich_plan(r, as_of=due_as_of) for r in store.all(sql, tuple(params))]


def set_plan_active(
    store: Store, actor: str, plan_id: int, *, active: bool, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        plan = get_plan(store, plan_id)
        if bool(plan["active"]) == active:
            raise ConflictError(
                f"plan {plan_id} is already {'active' if active else 'inactive'}",
                code="no_change",
            )
        conn.execute(
            "UPDATE dosing_plans SET active = ?, updated_at = ? WHERE id = ?",
            (1 if active else 0, now_iso(), plan_id),
        )
        store.audit(
            conn,
            actor,
            "activate" if active else "deactivate",
            "dosing-plan",
            str(plan_id),
            reason,
        )
    return get_plan(store, plan_id)


def record_dose(
    store: Store,
    actor: str,
    *,
    tank_code: str | None = None,
    product_code: str | None = None,
    amount: float | None = None,
    plan_id: int | None = None,
    on: str | None = None,
    value_before: float | None = None,
    measured_after: float | None = None,
    notes: str = "",
) -> Row:
    dosed = _date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    if plan_id is None and (
        tank_code is None or product_code is None or amount is None
    ):
        raise ValidationError(
            "a dose needs a plan, or tank + product + amount",
            code="dose_target_required",
        )
    with store.mutate(actor) as conn:
        plan = None
        if plan_id is not None:
            plan = get_plan(store, plan_id)
            if not plan["active"]:
                raise ConflictError(f"plan {plan_id} is inactive", code="plan_inactive")
            tank_code = tank_code or str(plan["tank_code"])
            product_code = product_code or str(plan["product_code"])
            if amount is None:
                amount = float(plan["dose_amount"])
            if tank_code != plan["tank_code"] or product_code != plan["product_code"]:
                raise ConflictError(
                    "dose tank/product do not match the plan",
                    code="plan_mismatch",
                )
        tank = tanks_mod.get_tank(store, str(tank_code))
        product = get_product(store, str(product_code))
        amount = validate_float(float(amount or 0), "amount", minimum=0.001)
        if not product["active"]:
            raise ConflictError(
                f"product {product['code']} is inactive", code="product_inactive"
            )
        if product["expires_on"] and product["expires_on"] < dosed:
            raise ConflictError(
                f"product {product['code']} expired on " f"{product['expires_on']}",
                code="product_expired",
            )
        if float(product["stock_amount"]) < amount:
            raise ConflictError(
                f"dose of {amount:g} {product['unit']} exceeds stock "
                f"{float(product['stock_amount']):g} {product['unit']} of "
                f"{product['code']}",
                code="insufficient_stock",
            )
        expected_change = (
            float(product["potency"]) * amount / (float(tank["volume_litres"]) / 100.0)
        )
        parameter = str(product["parameter"])
        if expected_change > MAX_DAILY_RISE[parameter] * 2:
            raise ConflictError(
                f"one dose raising {parameter} by {expected_change:.3g} "
                f"{PARAMETER_UNITS[parameter]} is more than twice the "
                f"safe daily rise; split it",
                code="dose_too_fast",
            )
        stock_after = float(product["stock_amount"]) - amount
        conn.execute(
            "UPDATE dosing_products SET stock_amount = ?, updated_at = ?"
            " WHERE code = ?",
            (stock_after, now_iso(), product["code"]),
        )
        cursor = conn.execute(
            "INSERT INTO dosing_events (plan_id, tank_code, product_code,"
            " parameter, dosed_on, dosed_by, amount, value_before,"
            " expected_change, predicted_value, measured_after,"
            " stock_after, notes, created_at) VALUES (?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                tank["code"],
                product["code"],
                parameter,
                dosed,
                actor,
                amount,
                value_before,
                round(expected_change, 5),
                (
                    round(value_before + expected_change, 4)
                    if value_before is not None
                    else None
                ),
                measured_after,
                stock_after,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        if plan is not None:
            conn.execute(
                "UPDATE dosing_plans SET last_dosed_on = ?, next_due_on = ?,"
                " updated_at = ? WHERE id = ?",
                (
                    dosed,
                    _add_days(dosed, int(plan["interval_days"])),
                    now_iso(),
                    plan_id,
                ),
            )
        store.audit(
            conn,
            actor,
            "dose",
            "dosing",
            str(event_id),
            f"{amount:g} {product['unit']} {product['code']} into "
            f"{tank['code']} (+{expected_change:.3g} {parameter})",
        )
    return get_dose(store, event_id)


def get_dose(store: Store, event_id: int) -> Row:
    event_id = validate_int(event_id, "dose id", minimum=1)
    row = store.one("SELECT * FROM dosing_events WHERE id = ?", (event_id,))
    if row is None:
        raise NotFoundError(f"dose {event_id} does not exist", code="dose_not_found")
    if row["measured_after"] is not None and row["predicted_value"] is not None:
        row["prediction_error"] = round(
            float(row["measured_after"]) - float(row["predicted_value"]), 4
        )
    return row


def list_doses(
    store: Store,
    *,
    tank_code: str | None = None,
    product_code: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if product_code is not None:
        clauses.append("product_code = ?")
        params.append(validate_code(product_code, "product code"))
    if date_from is not None:
        clauses.append("dosed_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("dosed_on <= ?")
        params.append(parse_date(date_to, "to"))
    sql = "SELECT * FROM dosing_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY dosed_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- report -------------------------------------------------------------


def watercare_report(
    store: Store,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    as_of: str | None = None,
) -> Row:
    day = _date_or_today(as_of, "as_of")
    start = parse_date(date_from, "from") if date_from else "0001-01-01"
    end = parse_date(date_to, "to") if date_to else "9999-12-31"
    if start > end:
        raise ValidationError("from is after to", code="date_order")
    window = (start, end)

    def one(sql: str, params: tuple[object, ...] = ()) -> Row:
        return store.one(sql, params) or {}

    changes = one(
        "SELECT COUNT(*) AS cases, COALESCE(SUM(volume_litres), 0) AS"
        " litres, COALESCE(SUM(salt_kg), 0) AS salt_kg FROM water_changes"
        " WHERE performed_on BETWEEN ? AND ?",
        window,
    )
    by_kind = {
        kind: int(
            store.scalar(
                "SELECT COUNT(*) FROM water_changes WHERE kind = ?"
                " AND performed_on BETWEEN ? AND ?",
                (kind, *window),
            )
            or 0
        )
        for kind in CHANGE_KINDS
    }
    per_tank = store.all(
        "SELECT wc.tank_code, COUNT(*) AS changes,"
        " SUM(wc.volume_litres) AS litres, SUM(wc.percent) AS percent_sum,"
        " t.volume_litres AS tank_volume FROM water_changes wc"
        " JOIN tanks t ON t.code = wc.tank_code"
        " WHERE wc.performed_on BETWEEN ? AND ?"
        " GROUP BY wc.tank_code ORDER BY wc.tank_code",
        window,
    )
    for row in per_tank:
        row["turnover_percent"] = round(float(row["percent_sum"]), 1)
        row["litres"] = round(float(row["litres"]), 1)
    dosing = store.all(
        "SELECT product_code, parameter, COUNT(*) AS doses,"
        " SUM(amount) AS total_amount FROM dosing_events"
        " WHERE dosed_on BETWEEN ? AND ?"
        " GROUP BY product_code, parameter ORDER BY product_code",
        window,
    )
    errors = store.all(
        "SELECT measured_after - predicted_value AS error FROM dosing_events"
        " WHERE measured_after IS NOT NULL AND predicted_value IS NOT NULL"
        " AND dosed_on BETWEEN ? AND ?",
        window,
    )
    mean_error = (
        round(sum(float(r["error"]) for r in errors) / len(errors), 4)
        if errors
        else None
    )
    schedules_due = list_schedules(store, due_as_of=day)
    plans_due = list_plans(store, due_as_of=day)
    salt = salt_stock(store)
    low_products = list_products(store, low_stock_only=True)
    return {
        "as_of": day,
        "from": None if date_from is None else start,
        "to": None if date_to is None else end,
        "water_changes_in_window": int(changes.get("cases", 0)),
        "water_changed_litres": round(float(changes.get("litres", 0)), 1),
        "salt_used_kg": round(float(changes.get("salt_kg", 0)), 2),
        "changes_by_kind": by_kind,
        "per_tank": per_tank,
        "dosing_by_product": dosing,
        "doses_with_measurement": len(errors),
        "mean_prediction_error": mean_error,
        "schedules_due": len(schedules_due),
        "schedules_overdue": sum(1 for s in schedules_due if s["days_overdue"] > 0),
        "dosing_plans_due": len(plans_due),
        "dosing_plans_overdue": sum(1 for p in plans_due if p["days_overdue"] > 0),
        "salt_stock_kg": float(salt["kg"]),
        "salt_low": bool(salt["low"]),
        "low_stock_products": [p["code"] for p in low_products],
        "active_schedules": int(
            store.scalar("SELECT COUNT(*) FROM water_change_schedules WHERE active = 1")
            or 0
        ),
        "active_dosing_plans": int(
            store.scalar("SELECT COUNT(*) FROM dosing_plans WHERE active = 1") or 0
        ),
        "schedule_adherence_percent": percent(
            int(changes.get("cases", 0)) - by_kind["emergency"],
            max(1, int(changes.get("cases", 0))),
        ),
    }
