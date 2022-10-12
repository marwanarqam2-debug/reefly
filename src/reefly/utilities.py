"""Utilities: meters, consumption, tariffs, budgets and emissions.

An aquarium is a small water-and-power plant, so consumption is
accounted like money:

* Readings are cumulative dial values; consumption, cost (integer
  cents) and CO2e are computed against the previous reading at
  record time and frozen onto the row, so a later tariff change
  never rewrites history. Dial rollover is handled from the meter's
  digit count; a falling dial that cannot be rollover is rejected
  unless the reading is marked a fresh baseline (meter replaced).
* Tariffs change through a recorded change with old and new values.
* Monthly budgets per utility kind compare actual cost and units
  against budget; the anomaly check compares the latest period's
  daily rate with the median of earlier periods, which is how a
  slow leak or a stuck heater shows up before the bill does.
"""

from __future__ import annotations

import re
import statistics
from datetime import date, timedelta

from reefly import exhibits as exhibits_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

METER_KINDS = ("electricity", "water", "gas")
METER_STATUSES = ("active", "faulty", "retired")
DEFAULT_UNITS = {"electricity": "kWh", "water": "m3", "gas": "therm"}
# Typical grid/supply emission factors, kg CO2e per unit; overridable.
DEFAULT_EMISSION_KG = {"electricity": 0.42, "water": 0.34, "gas": 5.3}
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# Latest daily rate this many times the median flags an anomaly.
ANOMALY_RATIO = 1.5
MIN_PERIODS_FOR_ANOMALY = 3


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _validate_month(value: str) -> str:
    value = value.strip()
    if not MONTH_RE.match(value):
        raise ValidationError(
            f"year_month must be YYYY-MM; got {value!r}", code="invalid_month"
        )
    return value


def month_bounds(year_month: str) -> tuple[str, str]:
    """First and last ISO dates of a YYYY-MM month."""
    year_month = _validate_month(year_month)
    year, month = int(year_month[:4]), int(year_month[5:7])
    first = date(year, month, 1)
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first.isoformat(), (nxt - timedelta(days=1)).isoformat()


# -- pure calculations --------------------------------------------------------


def consumption_between(
    previous: float, current: float, dial_digits: int = 0
) -> float | None:
    """Units used between two cumulative readings.

    Returns ``None`` when the dial fell and rollover cannot explain
    it (no digit count, or the wrapped value is implausible).
    """
    if current >= previous:
        return round(current - previous, 3)
    if dial_digits <= 0:
        return None
    modulus = 10.0**dial_digits
    if previous >= modulus or current >= modulus:
        return None
    return round((modulus - previous) + current, 3)


def reading_cost_cents(consumption: float, tariff_cents_per_unit: float) -> int:
    return round(consumption * tariff_cents_per_unit)


def daily_rate(consumption: float, days: int) -> float:
    if days <= 0:
        return 0.0
    return round(consumption / days, 3)


# -- meters ---------------------------------------------------------------------


def get_meter(store: Store, code: str) -> Row:
    code = validate_code(code, "meter code")
    row = store.one("SELECT * FROM utility_meters WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"utility meter {code} does not exist", code="meter_not_found"
        )
    row = dict(row)
    latest = store.one(
        "SELECT * FROM utility_readings WHERE meter_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (code,),
    )
    row["last_reading_on"] = latest["read_on"] if latest else None
    row["last_reading_value"] = latest["value"] if latest else None
    return row


def create_meter(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    unit: str | None = None,
    exhibit_code: str | None = None,
    tariff_cents_per_unit: float = 0.0,
    emission_kg_per_unit: float | None = None,
    dial_digits: int = 0,
    installed_on: str | None = None,
    initial_reading: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "meter code")
    kind = validate_choice(kind, METER_KINDS, "kind")
    exhibit = exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
    tariff = validate_float(tariff_cents_per_unit, "tariff_cents_per_unit", minimum=0.0)
    emission = (
        validate_float(emission_kg_per_unit, "emission_kg_per_unit", minimum=0.0)
        if emission_kg_per_unit is not None
        else DEFAULT_EMISSION_KG[kind]
    )
    dial_digits = validate_int(dial_digits, "dial_digits", minimum=0, maximum=12)
    installed = _date_or_today(installed_on, "installed_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM utility_meters WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"utility meter {code} already exists", code="meter_exists"
            )
        conn.execute(
            "INSERT INTO utility_meters (code, name, kind, unit, exhibit_code,"
            " tariff_cents_per_unit, emission_kg_per_unit, dial_digits,"
            " installed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                validate_text(unit, "unit", max_len=20)
                if unit
                else DEFAULT_UNITS[kind],
                exhibit["code"] if exhibit else None,
                tariff,
                emission,
                dial_digits,
                installed,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        if initial_reading is not None:
            value = validate_float(initial_reading, "initial_reading", minimum=0.0)
            conn.execute(
                "INSERT INTO utility_readings (meter_code, read_on, value,"
                " baseline, read_by, notes, created_at)"
                " VALUES (?, ?, ?, 1, ?, 'initial reading', ?)",
                (code, installed, value, actor, now),
            )
        store.audit(conn, actor, "create", "utility_meter", code, kind)
    return get_meter(store, code)


def list_meters(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, METER_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, METER_STATUSES, "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT code FROM utility_meters {where} ORDER BY kind, code",  # noqa: S608
        tuple(params),
    )
    return [get_meter(store, r["code"]) for r in rows]


def set_meter_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    meter = get_meter(store, code)
    status = validate_choice(status, METER_STATUSES, "status")
    if status == meter["status"]:
        raise ConflictError(
            f"meter {meter['code']} is already {status}",
            code="invalid_transition",
        )
    if meter["status"] == "retired":
        raise ConflictError(
            "a retired meter cannot return to service",
            code="invalid_transition",
        )
    if status == "retired" and not reason.strip():
        raise ValidationError("retiring a meter needs a reason")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE utility_meters SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), meter["code"]),
        )
        store.audit(
            conn, actor, f"status:{status}", "utility_meter", meter["code"], reason
        )
    return get_meter(store, meter["code"])


def set_tariff(
    store: Store,
    actor: str,
    code: str,
    *,
    tariff_cents_per_unit: float,
    on: str | None = None,
    notes: str = "",
) -> Row:
    meter = get_meter(store, code)
    new_tariff = validate_float(
        tariff_cents_per_unit, "tariff_cents_per_unit", minimum=0.0
    )
    changed_on = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO utility_tariff_changes (meter_code, changed_on,"
            " old_tariff_cents, new_tariff_cents, changed_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                meter["code"],
                changed_on,
                meter["tariff_cents_per_unit"],
                new_tariff,
                actor,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        conn.execute(
            "UPDATE utility_meters SET tariff_cents_per_unit = ?,"
            " updated_at = ? WHERE code = ?",
            (new_tariff, now_iso(), meter["code"]),
        )
        store.audit(conn, actor, "tariff", "utility_meter", meter["code"])
    return get_meter(store, meter["code"])


# -- readings ---------------------------------------------------------------------


def record_reading(
    store: Store,
    actor: str,
    *,
    meter_code: str,
    value: float,
    on: str | None = None,
    estimated: bool = False,
    baseline: bool = False,
    notes: str = "",
) -> Row:
    """Record a cumulative reading; consumption/cost/CO2 freeze here."""
    meter = get_meter(store, meter_code)
    if meter["status"] == "retired":
        raise ConflictError(f"meter {meter['code']} is retired", code="meter_retired")
    value = validate_float(value, "value", minimum=0.0)
    if meter["dial_digits"] and value >= 10.0 ** meter["dial_digits"]:
        raise ValidationError(
            f"value {value:g} exceeds a {meter['dial_digits']}-digit dial"
        )
    read_on = _date_or_today(on, "on")
    if read_on < meter["installed_on"]:
        raise ValidationError("reading cannot predate meter installation")
    previous = store.one(
        "SELECT * FROM utility_readings WHERE meter_code = ? AND read_on < ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (meter["code"], read_on),
    )
    consumption: float | None = None
    days: int | None = None
    cost: int | None = None
    co2: float | None = None
    if previous is not None and not baseline:
        consumption = consumption_between(
            previous["value"], value, meter["dial_digits"]
        )
        if consumption is None:
            raise ConflictError(
                f"dial fell from {previous['value']:g} to {value:g} and"
                " rollover cannot explain it; mark --baseline if the meter"
                " was replaced",
                code="dial_went_backwards",
            )
        days = (
            date.fromisoformat(read_on) - date.fromisoformat(previous["read_on"])
        ).days
        cost = reading_cost_cents(consumption, meter["tariff_cents_per_unit"])
        co2 = round(consumption * meter["emission_kg_per_unit"], 2)
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM utility_readings WHERE meter_code = ? AND read_on = ?",
            (meter["code"], read_on),
        ).fetchone():
            raise ConflictError(
                f"meter {meter['code']} already has a reading on {read_on}",
                code="reading_exists",
            )
        cur = conn.execute(
            "INSERT INTO utility_readings (meter_code, read_on, value,"
            " estimated, baseline, consumption, days, cost_cents, co2_kg,"
            " read_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meter["code"],
                read_on,
                value,
                1 if estimated else 0,
                1 if baseline or previous is None else 0,
                consumption,
                days,
                cost,
                co2,
                actor,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        reading_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "reading",
            "utility_reading",
            str(reading_id),
            meter["code"],
        )
    row = store.one("SELECT * FROM utility_readings WHERE id = ?", (reading_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["kind"] = meter["kind"]
    row["unit"] = meter["unit"]
    row["daily_rate"] = (
        daily_rate(consumption, days) if consumption is not None and days else None
    )
    return row


def list_readings(
    store: Store,
    *,
    meter_code: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if meter_code is not None:
        clauses.append("r.meter_code = ?")
        params.append(validate_code(meter_code, "meter code"))
    if date_from is not None:
        clauses.append("r.read_on >= ?")
        params.append(parse_date(date_from, "date_from"))
    if date_to is not None:
        clauses.append("r.read_on <= ?")
        params.append(parse_date(date_to, "date_to"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return store.all(
        "SELECT r.*, m.kind, m.unit FROM utility_readings r"  # noqa: S608
        f" JOIN utility_meters m ON m.code = r.meter_code {where}"
        " ORDER BY r.read_on DESC, r.id DESC LIMIT ?",
        tuple(params),
    )


def anomaly_check(store: Store, meter_code: str) -> Row:
    """Latest period's daily rate against the median of earlier ones."""
    meter = get_meter(store, meter_code)
    periods = store.all(
        "SELECT read_on, consumption, days FROM utility_readings"
        " WHERE meter_code = ? AND consumption IS NOT NULL AND days > 0"
        " ORDER BY read_on",
        (meter["code"],),
    )
    rates = [daily_rate(p["consumption"], p["days"]) for p in periods]
    result: Row = {
        "meter_code": meter["code"],
        "kind": meter["kind"],
        "unit": meter["unit"],
        "periods": len(periods),
        "latest_daily_rate": rates[-1] if rates else None,
        "median_daily_rate": None,
        "ratio": None,
        "status": "insufficient-data",
        "detail": f"need at least {MIN_PERIODS_FOR_ANOMALY + 1} periods",
    }
    if len(rates) > MIN_PERIODS_FOR_ANOMALY:
        median = statistics.median(rates[:-1])
        result["median_daily_rate"] = round(median, 3)
        if median > 0:
            ratio = rates[-1] / median
            result["ratio"] = round(ratio, 2)
            if ratio >= ANOMALY_RATIO:
                result["status"] = "anomaly"
                result["detail"] = (
                    f"latest daily rate {rates[-1]:g} {meter['unit']}/day is"
                    f" {ratio:.2f}x the median {median:g}; check for leaks"
                    " or stuck equipment"
                )
            elif ratio <= 1.0 / ANOMALY_RATIO:
                result["status"] = "anomaly"
                result["detail"] = (
                    f"latest daily rate {rates[-1]:g} {meter['unit']}/day is"
                    f" only {ratio:.2f}x the median {median:g}; check the"
                    " meter or a shutdown"
                )
            else:
                result["status"] = "ok"
                result["detail"] = "latest daily rate within normal band"
    return result


# -- budgets and reports ------------------------------------------------------------


def set_budget(
    store: Store,
    actor: str,
    *,
    kind: str,
    year_month: str,
    budget_cents: str | int,
    budget_units: float | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, METER_KINDS, "kind")
    year_month = _validate_month(year_month)
    budget_cents = (
        parse_money_cents(budget_cents, "budget")
        if isinstance(budget_cents, str)
        else validate_int(budget_cents, "budget_cents", minimum=0)
    )
    if budget_cents < 0:
        raise ValidationError("budget must not be negative", code="invalid_money")
    units = (
        validate_float(budget_units, "budget_units", minimum=0.0)
        if budget_units is not None
        else None
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO utility_budgets (kind, year_month, budget_cents,"
            " budget_units, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (kind, year_month) DO UPDATE SET"
            " budget_cents = excluded.budget_cents,"
            " budget_units = excluded.budget_units,"
            " notes = excluded.notes, updated_at = excluded.updated_at",
            (
                kind,
                year_month,
                budget_cents,
                units,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "budget", "utility_budget", f"{kind}:{year_month}")
    row = store.one(
        "SELECT * FROM utility_budgets WHERE kind = ? AND year_month = ?",
        (kind, year_month),
    )
    assert row is not None  # noqa: S101 - just upserted
    return row


def _kind_totals(store: Store, date_from: str, date_to: str) -> list[Row]:
    return store.all(
        "SELECT m.kind, m.unit, COUNT(DISTINCT m.code) AS meters,"
        " COALESCE(SUM(r.consumption), 0) AS consumption,"
        " COALESCE(SUM(r.cost_cents), 0) AS cost_cents,"
        " COALESCE(SUM(r.co2_kg), 0) AS co2_kg,"
        " SUM(CASE WHEN r.estimated = 1 THEN 1 ELSE 0 END) AS estimated_readings"
        " FROM utility_readings r"
        " JOIN utility_meters m ON m.code = r.meter_code"
        " WHERE r.read_on BETWEEN ? AND ? AND r.consumption IS NOT NULL"
        " GROUP BY m.kind, m.unit ORDER BY m.kind",
        (date_from, date_to),
    )


def budget_status(store: Store, year_month: str) -> Row:
    year_month = _validate_month(year_month)
    first, last = month_bounds(year_month)
    totals = {t["kind"]: t for t in _kind_totals(store, first, last)}
    budgets = store.all(
        "SELECT * FROM utility_budgets WHERE year_month = ?", (year_month,)
    )
    lines: list[Row] = []
    for budget in budgets:
        actual = totals.get(budget["kind"], {})
        cost = int(actual.get("cost_cents", 0))
        units = float(actual.get("consumption", 0.0))
        lines.append(
            {
                "kind": budget["kind"],
                "year_month": year_month,
                "budget_cents": budget["budget_cents"],
                "actual_cost_cents": cost,
                "cost_percent_of_budget": percent(cost, budget["budget_cents"]),
                "budget_units": budget["budget_units"],
                "actual_units": round(units, 2),
                "units_percent_of_budget": (
                    percent(units, budget["budget_units"])
                    if budget["budget_units"]
                    else None
                ),
                "over_budget": cost > budget["budget_cents"],
            }
        )
    return {"year_month": year_month, "budgets": lines}


def consumption_report(store: Store, *, date_from: str, date_to: str) -> Row:
    date_from = parse_date(date_from, "date_from")
    date_to = parse_date(date_to, "date_to")
    if date_from > date_to:
        raise ValidationError("date_from must not be after date_to")
    by_kind = _kind_totals(store, date_from, date_to)
    for row in by_kind:
        row["consumption"] = round(row["consumption"], 2)
        row["co2_kg"] = round(row["co2_kg"], 2)
    by_exhibit = store.all(
        "SELECT COALESCE(m.exhibit_code, '(site)') AS exhibit_code, m.kind,"
        " COALESCE(SUM(r.consumption), 0) AS consumption,"
        " COALESCE(SUM(r.cost_cents), 0) AS cost_cents"
        " FROM utility_readings r"
        " JOIN utility_meters m ON m.code = r.meter_code"
        " WHERE r.read_on BETWEEN ? AND ? AND r.consumption IS NOT NULL"
        " GROUP BY exhibit_code, m.kind ORDER BY exhibit_code, m.kind",
        (date_from, date_to),
    )
    for row in by_exhibit:
        row["consumption"] = round(row["consumption"], 2)
    return {
        "date_from": date_from,
        "date_to": date_to,
        "by_kind": by_kind,
        "by_exhibit": by_exhibit,
        "total_cost_cents": sum(int(r["cost_cents"]) for r in by_kind),
        "total_co2_kg": round(sum(r["co2_kg"] for r in by_kind), 2),
    }


def utilities_report(store: Store, *, year_month: str | None = None) -> Row:
    if year_month is None:
        year_month = today_iso()[:7]
    year_month = _validate_month(year_month)
    first, last = month_bounds(year_month)
    report = consumption_report(store, date_from=first, date_to=last)
    meters = list_meters(store, status="active")
    anomalies = [
        a
        for a in (anomaly_check(store, m["code"]) for m in meters)
        if a["status"] == "anomaly"
    ]
    stale = [
        m["code"]
        for m in meters
        if m["last_reading_on"] is None or m["last_reading_on"] < first
    ]
    return {
        "year_month": year_month,
        "by_kind": report["by_kind"],
        "by_exhibit": report["by_exhibit"],
        "total_cost_cents": report["total_cost_cents"],
        "total_co2_kg": report["total_co2_kg"],
        "budgets": budget_status(store, year_month)["budgets"],
        "anomalies": anomalies,
        "meters_without_reading_this_month": stale,
        "active_meters": len(meters),
    }
