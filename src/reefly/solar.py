"""Solar generation: arrays, yield against expectation, payback.

The roof is a power station that never sends a bill, which makes
it easy to ignore when it quietly stops earning. This module
holds generation to account the way utilities holds consumption:

* **Expectation is computed, not hoped.** Each array registers
  panel count and watt-peak (hence kWp), inverter size, tilt and
  azimuth. A documented specific-yield table by month, adjusted
  for tilt and azimuth away from the temperate optimum, gives the
  expected kWh for any period day by day, with panel degradation
  compounding yearly from installation.
* **Readings are judged.** Cumulative generation (and export)
  dials are read like utility meters; the period's generation,
  capacity factor and performance ratio against expectation are
  frozen onto the row. Below eighty percent of expectation is
  underperforming, below half is fault-suspect, and above 115
  percent the meter itself is suspect -- physics does not
  overdeliver by that much.
* **Savings follow the tariff.** Self-consumed kWh displace
  bought electricity at the linked meter's tariff, exported kWh
  earn the array's export tariff, and avoided carbon uses the
  meter's emission factor. All three are frozen per reading, so
  a tariff change never rewrites past savings, and payback is
  cumulative savings against installed cost.
* **Faults and soiling are tracked to resolution.** Inverter
  trips, string outages, shading and damage open fault records
  that close with a resolution; panel cleaning is logged, and
  an underperforming array with no recent clean is told to wash
  before it is told to repair.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_money_cents,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

ARRAY_LOCATIONS = ("roof", "carport", "ground", "facade")
ARRAY_STATUSES = ("active", "faulty", "retired")
FAULT_KINDS = (
    "inverter-trip",
    "string-outage",
    "soiling",
    "shading",
    "damage",
    "grid-outage",
    "other",
)
CLEANING_METHODS = ("rain-assisted", "manual-wash", "robotic", "pressure-wash")

# Specific yield, kWh per kWp per month, temperate northern
# hemisphere at optimal tilt/azimuth. A documented heuristic for
# expectation, not a promise: verdict bands are wide for a reason.
SPECIFIC_YIELD = {
    1: 42.0,
    2: 58.0,
    3: 88.0,
    4: 112.0,
    5: 128.0,
    6: 134.0,
    7: 130.0,
    8: 118.0,
    9: 96.0,
    10: 70.0,
    11: 46.0,
    12: 36.0,
}
OPTIMAL_TILT_DEG = 35.0
OPTIMAL_AZIMUTH_DEG = 180.0
UNDERPERFORMING_RATIO = 0.80
FAULT_SUSPECT_RATIO = 0.50
OVERPERFORMING_RATIO = 1.15
DEFAULT_EMISSION_KG_PER_KWH = 0.42
READING_OVERDUE_DAYS = 35
CLEANING_INTERVAL_DAYS = 180
FAULT_ESCALATION_DAYS = 7


def orientation_factor(tilt_deg: float, azimuth_deg: float) -> float:
    """Yield factor for tilt/azimuth away from the optimum."""
    tilt_penalty = 0.004 * abs(tilt_deg - OPTIMAL_TILT_DEG)
    azimuth_gap = abs((azimuth_deg - OPTIMAL_AZIMUTH_DEG + 180) % 360 - 180)
    azimuth_penalty = min(0.35, 0.002 * azimuth_gap)
    return max(0.40, 1.0 - tilt_penalty - azimuth_penalty)


def capacity_kwp(panel_count: int, panel_watt_peak: float) -> float:
    return panel_count * panel_watt_peak / 1000.0


def degraded_kwp(array: Row, on: str) -> float:
    """Nameplate capacity after yearly degradation to ``on``."""
    years = max(0.0, days_between(str(array["installed_on"]), on) / 365.25)
    factor: float = (
        1.0 - float(array["degradation_percent_per_year"]) / 100.0
    ) ** years
    return (
        capacity_kwp(int(array["panel_count"]), float(array["panel_watt_peak"]))
        * factor
    )


def expected_kwh(array: Row, start: str, end: str) -> float:
    """Expected generation between two dates, summed day by day."""
    if end <= start:
        return 0.0
    factor = orientation_factor(float(array["tilt_deg"]), float(array["azimuth_deg"]))
    total = 0.0
    day = date.fromisoformat(start)
    last = date.fromisoformat(end)
    while day < last:
        nxt = day + timedelta(days=1)
        if nxt.month == 1 and day.month == 12:
            month_days = 31
        else:
            month_end = (
                date(day.year, day.month % 12 + 1, 1)
                if day.month < 12
                else date(day.year + 1, 1, 1)
            )
            month_days = (month_end - date(day.year, day.month, 1)).days
        daily = SPECIFIC_YIELD[day.month] / month_days
        total += daily * factor * degraded_kwp(array, day.isoformat())
        day = nxt
    return round(total, 2)


def verdict_for_ratio(ratio: float) -> str:
    if ratio < FAULT_SUSPECT_RATIO:
        return "fault-suspect"
    if ratio < UNDERPERFORMING_RATIO:
        return "underperforming"
    if ratio > OVERPERFORMING_RATIO:
        return "overperforming"
    return "ok"


# -- arrays -------------------------------------------------------------------


def _array_row(store: Store, code: str) -> Row:
    code = validate_code(code, "solar array code")
    row = store.one("SELECT * FROM solar_arrays WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"solar array {code} does not exist", code="array_not_found"
        )
    return row


def _decorate_array(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = date_or_today(as_of, "as_of")
    row["capacity_kwp"] = round(
        capacity_kwp(int(row["panel_count"]), float(row["panel_watt_peak"])), 3
    )
    row["degraded_kwp"] = round(degraded_kwp(row, day), 3)
    row["dc_ac_ratio"] = round(
        float(row["capacity_kwp"]) / float(row["inverter_kw"]), 3
    )
    totals = store.one(
        "SELECT COALESCE(SUM(generation_kwh), 0) AS generation,"
        " COALESCE(SUM(exported_kwh), 0) AS exported,"
        " COALESCE(SUM(savings_cents), 0) AS savings,"
        " COALESCE(SUM(carbon_avoided_kg), 0) AS carbon,"
        " MAX(read_on) AS last_read"
        " FROM solar_readings WHERE array_code = ?",
        (row["code"],),
    )
    row["total_generation_kwh"] = (
        round(float(totals["generation"]), 2) if totals else 0.0
    )
    row["total_exported_kwh"] = round(float(totals["exported"]), 2) if totals else 0.0
    row["total_savings_cents"] = int(totals["savings"]) if totals else 0
    row["total_carbon_avoided_kg"] = (
        round(float(totals["carbon"]), 2) if totals else 0.0
    )
    row["last_read_on"] = totals["last_read"] if totals else None
    row["open_faults"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM solar_faults"
            " WHERE array_code = ? AND resolved_on IS NULL",
            (row["code"],),
        )
        or 0
    )
    row["payback_percent"] = percent(
        float(row["total_savings_cents"]), float(row["install_cost_cents"])
    )
    return row


def get_array(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_array(store, _array_row(store, code), as_of=as_of)


def list_arrays(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        status = validate_choice(status, ARRAY_STATUSES, "status")
        rows = store.all(
            "SELECT * FROM solar_arrays WHERE status = ? ORDER BY code", (status,)
        )
    else:
        rows = store.all("SELECT * FROM solar_arrays ORDER BY code")
    return [_decorate_array(store, row) for row in rows]


def create_array(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    location: str = "roof",
    panel_count: int,
    panel_watt_peak: float = 400.0,
    inverter_kw: float,
    tilt_deg: float = 35.0,
    azimuth_deg: float = 180.0,
    installed_on: str | None = None,
    install_cost: str | int = 0,
    degradation_percent_per_year: float = 0.5,
    export_tariff_cents_per_kwh: float = 0.0,
    meter_code: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "solar array code")
    name = validate_text(name, "name", max_len=120)
    location = validate_choice(location, ARRAY_LOCATIONS, "location")
    panel_count = validate_int(panel_count, "panel_count", minimum=1, maximum=100000)
    panel_watt_peak = validate_float(
        panel_watt_peak, "panel_watt_peak", minimum=50, maximum=1000
    )
    inverter_kw = validate_float(inverter_kw, "inverter_kw", minimum=0.1, maximum=10000)
    tilt_deg = validate_float(tilt_deg, "tilt_deg", minimum=0, maximum=90)
    azimuth_deg = validate_float(azimuth_deg, "azimuth_deg", minimum=0, maximum=360)
    installed = date_or_today(installed_on, "installed_on")
    install_cost_cents = parse_money_cents(str(install_cost), "install_cost")
    if install_cost_cents < 0:
        raise ValidationError("install cost cannot be negative", code="invalid_money")
    degradation = validate_float(
        degradation_percent_per_year,
        "degradation_percent_per_year",
        minimum=0,
        maximum=5,
    )
    export_tariff = validate_float(
        export_tariff_cents_per_kwh,
        "export_tariff_cents_per_kwh",
        minimum=0,
        maximum=1000,
    )
    kwp = capacity_kwp(panel_count, panel_watt_peak)
    if kwp / inverter_kw > 1.6:
        raise ValidationError(
            f"DC/AC ratio {kwp / inverter_kw:.2f} clips too much;"
            " the inverter is undersized for the array",
            code="inverter_undersized",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if meter_code is not None:
            meter_code = validate_code(meter_code, "meter code")
            meter = store.one(
                "SELECT * FROM utility_meters WHERE code = ?", (meter_code,)
            )
            if meter is None:
                raise NotFoundError(
                    f"utility meter {meter_code} does not exist",
                    code="meter_not_found",
                )
            if meter["kind"] != "electricity":
                raise ValidationError(
                    f"meter {meter_code} measures {meter['kind']};"
                    " solar links to an electricity meter",
                    code="meter_kind",
                )
        if conn.execute(
            "SELECT code FROM solar_arrays WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"solar array {code} already exists", code="array_exists"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO solar_arrays (code, name, location, panel_count,"
            " panel_watt_peak, inverter_kw, tilt_deg, azimuth_deg,"
            " installed_on, install_cost_cents,"
            " degradation_percent_per_year, export_tariff_cents_per_kwh,"
            " meter_code, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active',"
            " ?, ?, ?)",
            (
                code,
                name,
                location,
                panel_count,
                panel_watt_peak,
                inverter_kw,
                tilt_deg,
                azimuth_deg,
                installed,
                install_cost_cents,
                degradation,
                export_tariff,
                meter_code,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "solar_array_created",
            "solar_array",
            code,
            f"{name} ({location}): {panel_count} panels, {kwp:.2f} kWp,"
            f" {inverter_kw} kW inverter, installed {installed}",
        )
    return get_array(store, code)


def set_array_status(store: Store, actor: str, code: str, status: str) -> Row:
    status = validate_choice(status, ARRAY_STATUSES, "status")
    with store.mutate(actor) as conn:
        array = _array_row(store, code)
        if array["status"] == status:
            raise ConflictError(
                f"solar array {code} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE solar_arrays SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), array["code"]),
        )
        store.audit(
            conn,
            actor,
            "solar_array_status",
            "solar_array",
            str(array["code"]),
            f"{array['status']} -> {status}",
        )
    return get_array(store, code)


# -- readings -----------------------------------------------------------------


def _tariff_and_emission(store: Store, array: Row) -> tuple[float, float]:
    if array["meter_code"]:
        meter = store.one(
            "SELECT * FROM utility_meters WHERE code = ?", (array["meter_code"],)
        )
        if meter is not None:
            return (
                float(meter["tariff_cents_per_unit"]),
                float(meter["emission_kg_per_unit"]) or DEFAULT_EMISSION_KG_PER_KWH,
            )
    return 0.0, DEFAULT_EMISSION_KG_PER_KWH


def record_reading(
    store: Store,
    actor: str,
    array_code: str,
    *,
    read_on: str | None = None,
    cumulative_kwh: float,
    cumulative_exported_kwh: float | None = None,
) -> Row:
    day = date_or_today(read_on, "read_on")
    cumulative_kwh = validate_float(
        cumulative_kwh, "cumulative_kwh", minimum=0, maximum=1e12
    )
    if cumulative_exported_kwh is not None:
        cumulative_exported_kwh = validate_float(
            cumulative_exported_kwh,
            "cumulative_exported_kwh",
            minimum=0,
            maximum=1e12,
        )
    with store.mutate(actor) as conn:
        array = _array_row(store, array_code)
        if array["status"] == "retired":
            raise ConflictError(
                f"solar array {array['code']} is retired; it takes no readings",
                code="array_retired",
            )
        if day < str(array["installed_on"]):
            raise ValidationError(
                "a reading cannot precede installation", code="date_order"
            )
        previous = store.one(
            "SELECT * FROM solar_readings WHERE array_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (array["code"],),
        )
        if previous is None:
            period_start = str(array["installed_on"])
            generation = cumulative_kwh
            exported = cumulative_exported_kwh or 0.0
        else:
            if day <= str(previous["read_on"]):
                raise ValidationError(
                    f"read_on {day} must follow the last reading"
                    f" {previous['read_on']}",
                    code="date_order",
                )
            period_start = str(previous["read_on"])
            generation = cumulative_kwh - float(previous["cumulative_kwh"])
            if generation < 0:
                raise ValidationError(
                    "cumulative generation fell; a replaced meter needs"
                    " a fresh array record, not a smaller dial",
                    code="dial_fell",
                )
            if cumulative_exported_kwh is None:
                exported = 0.0
            else:
                exported = cumulative_exported_kwh - float(
                    previous["cumulative_exported_kwh"]
                )
                if exported < 0:
                    raise ValidationError("cumulative export fell", code="dial_fell")
        if exported > generation + 0.001:
            raise ValidationError(
                f"exported {exported:.2f} kWh exceeds generation"
                f" {generation:.2f} kWh in the period",
                code="export_exceeds_generation",
            )
        days = max(1, days_between(period_start, day))
        expected = expected_kwh(array, period_start, day)
        ratio = generation / expected if expected > 0 else 0.0
        verdict = verdict_for_ratio(ratio) if previous is not None else "baseline"
        kwp = capacity_kwp(int(array["panel_count"]), float(array["panel_watt_peak"]))
        capacity_factor = generation / (kwp * 24 * days) if kwp else 0.0
        tariff, emission = _tariff_and_emission(store, array)
        self_consumed = generation - exported
        savings = round(
            self_consumed * tariff
            + exported * float(array["export_tariff_cents_per_kwh"])
        )
        carbon = round(generation * emission, 3)
        cursor = conn.execute(
            "INSERT INTO solar_readings (array_code, read_on,"
            " cumulative_kwh, cumulative_exported_kwh, generation_kwh,"
            " exported_kwh, expected_kwh, performance_ratio, verdict,"
            " capacity_factor, savings_cents, carbon_avoided_kg,"
            " tariff_cents_per_kwh, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                array["code"],
                day,
                cumulative_kwh,
                cumulative_exported_kwh
                if cumulative_exported_kwh is not None
                else (float(previous["cumulative_exported_kwh"]) if previous else 0.0),
                round(generation, 3),
                round(exported, 3),
                expected,
                round(ratio, 4),
                verdict,
                round(capacity_factor, 4),
                savings,
                carbon,
                tariff,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "solar_reading",
            "solar_array",
            str(array["code"]),
            f"{generation:.1f} kWh over {days} days to {day},"
            f" {ratio:.0%} of expected ({verdict}),"
            f" saved {format_money(savings)}",
        )
    row = store.one("SELECT * FROM solar_readings WHERE id = ?", (reading_id,))
    return dict(row) if row else {}


def list_readings(store: Store, array_code: str) -> list[Row]:
    array = _array_row(store, array_code)
    return store.all(
        "SELECT * FROM solar_readings WHERE array_code = ?" " ORDER BY read_on, id",
        (array["code"],),
    )


# -- faults and cleaning ------------------------------------------------------


def open_fault(
    store: Store,
    actor: str,
    array_code: str,
    *,
    kind: str,
    opened_on: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, FAULT_KINDS, "kind")
    day = date_or_today(opened_on, "opened_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        array = _array_row(store, array_code)
        if array["status"] == "retired":
            raise ConflictError(
                f"solar array {array['code']} is retired", code="array_retired"
            )
        existing = store.one(
            "SELECT id FROM solar_faults WHERE array_code = ? AND kind = ?"
            " AND resolved_on IS NULL",
            (array["code"], kind),
        )
        if existing is not None:
            raise ConflictError(
                f"a {kind} fault is already open on {array['code']}"
                f" (fault {existing['id']})",
                code="fault_already_open",
            )
        cursor = conn.execute(
            "INSERT INTO solar_faults (array_code, kind, opened_on,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?)",
            (array["code"], kind, day, notes, now_iso()),
        )
        fault_id = int(cursor.lastrowid or 0)
        if kind in ("inverter-trip", "string-outage", "damage"):
            conn.execute(
                "UPDATE solar_arrays SET status = 'faulty', updated_at = ?"
                " WHERE code = ? AND status = 'active'",
                (now_iso(), array["code"]),
            )
        store.audit(
            conn,
            actor,
            "solar_fault_opened",
            "solar_array",
            str(array["code"]),
            f"{kind} fault {fault_id} opened {day}",
        )
    row = store.one("SELECT * FROM solar_faults WHERE id = ?", (fault_id,))
    return dict(row) if row else {}


def resolve_fault(
    store: Store,
    actor: str,
    fault_id: int,
    *,
    resolution: str,
    resolved_on: str | None = None,
    cost: str | int = 0,
) -> Row:
    fault_id = validate_int(fault_id, "fault_id", minimum=1)
    resolution = validate_text(resolution, "resolution", max_len=300)
    day = date_or_today(resolved_on, "resolved_on")
    cost_cents = parse_money_cents(str(cost), "cost")
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    with store.mutate(actor) as conn:
        fault = store.one("SELECT * FROM solar_faults WHERE id = ?", (fault_id,))
        if fault is None:
            raise NotFoundError(
                f"solar fault {fault_id} does not exist", code="fault_not_found"
            )
        if fault["resolved_on"] is not None:
            raise ConflictError(
                f"solar fault {fault_id} is already resolved",
                code="fault_resolved",
            )
        if day < str(fault["opened_on"]):
            raise ValidationError(
                "a fault cannot resolve before it opened", code="date_order"
            )
        conn.execute(
            "UPDATE solar_faults SET resolved_on = ?, resolution = ?,"
            " cost_cents = ? WHERE id = ?",
            (day, resolution, cost_cents, fault_id),
        )
        remaining = int(
            store.scalar(
                "SELECT COUNT(*) FROM solar_faults WHERE array_code = ?"
                " AND resolved_on IS NULL AND kind IN"
                " ('inverter-trip', 'string-outage', 'damage')",
                (fault["array_code"],),
            )
            or 0
        )
        if remaining == 0:
            conn.execute(
                "UPDATE solar_arrays SET status = 'active', updated_at = ?"
                " WHERE code = ? AND status = 'faulty'",
                (now_iso(), fault["array_code"]),
            )
        store.audit(
            conn,
            actor,
            "solar_fault_resolved",
            "solar_array",
            str(fault["array_code"]),
            f"{fault['kind']} fault {fault_id} resolved {day}:"
            f" {resolution} ({format_money(cost_cents)})",
        )
    row = store.one("SELECT * FROM solar_faults WHERE id = ?", (fault_id,))
    result = dict(row) if row else {}
    result["downtime_days"] = days_between(str(fault["opened_on"]), day)
    return result


def list_faults(store: Store, *, open_only: bool = False) -> list[Row]:
    if open_only:
        return store.all(
            "SELECT * FROM solar_faults WHERE resolved_on IS NULL"
            " ORDER BY opened_on, id"
        )
    return store.all("SELECT * FROM solar_faults ORDER BY opened_on, id")


def record_cleaning(
    store: Store,
    actor: str,
    array_code: str,
    *,
    cleaned_on: str | None = None,
    method: str = "manual-wash",
    cost: str | int = 0,
    notes: str = "",
) -> Row:
    method = validate_choice(method, CLEANING_METHODS, "method")
    day = date_or_today(cleaned_on, "cleaned_on")
    cost_cents = parse_money_cents(str(cost), "cost")
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        array = _array_row(store, array_code)
        cursor = conn.execute(
            "INSERT INTO solar_cleanings (array_code, cleaned_on, method,"
            " cost_cents, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (array["code"], day, method, cost_cents, notes, now_iso()),
        )
        cleaning_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "solar_cleaned",
            "solar_array",
            str(array["code"]),
            f"{method} clean on {day} ({format_money(cost_cents)})",
        )
    row = store.one("SELECT * FROM solar_cleanings WHERE id = ?", (cleaning_id,))
    return dict(row) if row else {}


# -- due and report -----------------------------------------------------------


def solar_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    readings_overdue = []
    underperforming = []
    cleaning_overdue = []
    for array in list_arrays(store):
        if array["status"] == "retired":
            continue
        last_read = array["last_read_on"] or array["installed_on"]
        if days_between(str(last_read), day) > READING_OVERDUE_DAYS:
            entry = dict(array)
            entry["days_since_reading"] = days_between(str(last_read), day)
            readings_overdue.append(entry)
        latest = store.one(
            "SELECT * FROM solar_readings WHERE array_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (array["code"],),
        )
        if latest is not None and latest["verdict"] in (
            "underperforming",
            "fault-suspect",
            "overperforming",
        ):
            entry = dict(array)
            entry["latest_verdict"] = latest["verdict"]
            entry["latest_performance_ratio"] = latest["performance_ratio"]
            underperforming.append(entry)
        last_clean = store.scalar(
            "SELECT MAX(cleaned_on) FROM solar_cleanings WHERE array_code = ?",
            (array["code"],),
        )
        clean_base = str(last_clean or array["installed_on"])
        if days_between(clean_base, day) > CLEANING_INTERVAL_DAYS:
            entry = dict(array)
            entry["days_since_cleaning"] = days_between(clean_base, day)
            cleaning_overdue.append(entry)
    stale_faults = []
    for fault in list_faults(store, open_only=True):
        age = days_between(str(fault["opened_on"]), day)
        if age > FAULT_ESCALATION_DAYS:
            entry = dict(fault)
            entry["days_open"] = age
            stale_faults.append(entry)
    return {
        "as_of": day,
        "readings_overdue": readings_overdue,
        "underperforming": underperforming,
        "cleaning_overdue": cleaning_overdue,
        "stale_faults": stale_faults,
        "due_count": len(readings_overdue)
        + len(underperforming)
        + len(cleaning_overdue)
        + len(stale_faults),
    }


def solar_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    arrays = list_arrays(store)
    readings = store.all("SELECT * FROM solar_readings ORDER BY read_on, id")
    generation = sum(float(r["generation_kwh"]) for r in readings)
    exported = sum(float(r["exported_kwh"]) for r in readings)
    savings = sum(int(r["savings_cents"]) for r in readings)
    carbon = sum(float(r["carbon_avoided_kg"]) for r in readings)
    install_cost = sum(int(a["install_cost_cents"]) for a in arrays)
    fault_cost = int(
        store.scalar("SELECT COALESCE(SUM(cost_cents), 0) FROM solar_faults") or 0
    )
    cleaning_cost = int(
        store.scalar("SELECT COALESCE(SUM(cost_cents), 0) FROM solar_cleanings") or 0
    )
    judged = [r for r in readings if r["verdict"] != "baseline"]
    verdicts = {
        verdict: sum(1 for r in judged if r["verdict"] == verdict)
        for verdict in ("ok", "underperforming", "fault-suspect", "overperforming")
    }
    recent_savings = sum(
        int(r["savings_cents"])
        for r in readings
        if days_between(str(r["read_on"]), day) <= 365
    )
    remaining = install_cost + fault_cost + cleaning_cost - savings
    payback_years = (
        round(remaining / recent_savings, 1)
        if remaining > 0 and recent_savings > 0
        else (0.0 if remaining <= 0 and install_cost else None)
    )
    return {
        "as_of": day,
        "arrays": len(arrays),
        "total_capacity_kwp": round(sum(float(a["capacity_kwp"]) for a in arrays), 2),
        "generation_kwh": round(generation, 2),
        "exported_kwh": round(exported, 2),
        "self_consumption_percent": percent(generation - exported, generation),
        "savings_cents": savings,
        "savings": format_money(savings),
        "carbon_avoided_kg": round(carbon, 2),
        "install_cost_cents": install_cost,
        "maintenance_cost_cents": fault_cost + cleaning_cost,
        "payback_percent": percent(
            float(savings), float(install_cost + fault_cost + cleaning_cost)
        ),
        "payback_years_remaining": payback_years,
        "reading_verdicts": verdicts,
        "open_faults": sum(int(a["open_faults"]) for a in arrays),
    }
