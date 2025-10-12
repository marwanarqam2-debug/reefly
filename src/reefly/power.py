"""Backup power: generators, critical loads, exercise tests, outages.

When the grid fails, an aquarium has minutes to hours before
oxygen falls and temperature drifts, so backup power is managed
as a capacity-and-fuel problem, not as a machine in a shed:

* **Loads are classified before the outage.** Every load on a
  generator is critical (life support: pumps, aeration), essential
  or deferrable (shed first), optionally tied to the tank it keeps
  alive and flagged if a UPS bridges the transfer gap. Registering
  critical or essential load beyond the generator's derated
  capacity is refused -- the overload is caught on paper, not at
  3 a.m. during a storm.
* **Exercise tests judge the machine.** A test records start time,
  load, voltage, frequency, coolant temperature, oil pressure and
  fuel burned, and freezes load percent against derated capacity
  and a verdict. Slow starts, voltage or frequency out of band,
  overheating and low oil pressure fail the test, degrade the
  generator and open an incident; a diesel exercised under thirty
  percent load is marginal, because chronic underloading wet-stacks
  the exhaust. Recovery needs a service event plus a passing test.
* **Fuel is autonomy.** Test and outage fuel burn decrements the
  tank; the plan converts what is left into hours at critical-plus
  -essential load using the consumption rate, so "half a tank"
  becomes a number of hours the animals have. Diesel also ages:
  fuel polishing and battery replacement fall due on the calendar,
  service on accumulated run hours.
* **Outages are recorded against the promise.** Each outage logs
  duration, whether the generator started, load actually served
  and fuel used; the outcome is computed -- served, partial (less
  than critical load carried) or failed -- so reliability is
  measured from evidence.
* **The plan names the weak point.** Derated capacity, load by
  priority, headroom, fuel autonomy, UPS bridge minutes at the
  UPS-backed load, and the next exercise, service, polish or
  battery due. The due list names overdue exercises, low fuel,
  thin headroom and degraded machines.
"""

from __future__ import annotations

import sqlite3

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_text,
)

FUEL_TYPES = ("diesel", "natural-gas", "propane")
STATUSES = ("standby", "running", "degraded", "maintenance", "decommissioned")
PRIORITIES = ("critical", "essential", "deferrable")
EVENT_KINDS = (
    "service",
    "fuel-delivery",
    "fuel-polish",
    "battery-replacement",
    "load-bank-test",
)
OUTAGE_CAUSES = ("grid-failure", "planned", "equipment-fault", "storm")
#: Default fuel consumption, litres per kWh generated.
DEFAULT_CONSUMPTION = {"diesel": 0.27, "propane": 0.42, "natural-gas": 0.0}
#: Test verdict bands.
START_FAIL_SECONDS = 30.0
VOLTAGE_BAND_PERCENT = 10.0
FREQUENCY_BAND_HZ = 2.0
COOLANT_MAX_C = 105.0
OIL_PRESSURE_MIN_BAR = 1.5
WET_STACK_LOAD_PERCENT = 30.0
MIN_TEST_MINUTES = 30.0
EXERCISE_INTERVAL_DAYS = 30
SERVICE_INTERVAL_HOURS = 250.0
FUEL_POLISH_INTERVAL_DAYS = 365
BATTERY_INTERVAL_DAYS = 3 * 365
FUEL_LOW_PERCENT = 25.0
HEADROOM_LOW_PERCENT = 10.0
UPS_USABLE_FRACTION = 0.8

_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "standby": ("running", "maintenance", "decommissioned"),
    "running": ("standby", "maintenance", "decommissioned"),
    "degraded": ("decommissioned",),
    "maintenance": ("standby", "decommissioned"),
    "decommissioned": (),
}


def derated_capacity_kw(rated_kw: float, derating_percent: float) -> float:
    """Usable capacity after altitude/temperature derating."""
    return round(rated_kw * (1.0 - derating_percent / 100.0), 3)


def autonomy_hours(
    fuel_litres: float, load_kw: float, consumption_litres_per_kwh: float
) -> float | None:
    """Hours the fuel lasts at a load; None for mains gas."""
    if consumption_litres_per_kwh <= 0 or load_kw <= 0:
        return None
    return round(fuel_litres / (load_kw * consumption_litres_per_kwh), 2)


def ups_bridge_minutes(ups_kwh: float, ups_load_kw: float) -> float | None:
    """Minutes the UPS carries its load through the transfer gap."""
    if ups_load_kw <= 0:
        return None
    return round(ups_kwh * UPS_USABLE_FRACTION / ups_load_kw * 60.0, 2)


def _generator_row(store: Store, code: str) -> Row:
    code = validate_code(code, "generator code")
    row = store.one("SELECT * FROM generators WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"generator {code} does not exist", code="generator_not_found"
        )
    return row


def _load_totals(store: Store, generator_code: str) -> dict[str, float]:
    rows = store.all(
        "SELECT priority, COALESCE(SUM(kw), 0) AS kw,"
        " COALESCE(SUM(CASE WHEN on_ups = 1 THEN kw ELSE 0 END), 0)"
        " AS ups_kw FROM power_loads WHERE generator_code = ?"
        " GROUP BY priority",
        (generator_code,),
    )
    totals = {priority: 0.0 for priority in PRIORITIES}
    totals["ups"] = 0.0
    for row in rows:
        totals[str(row["priority"])] = float(row["kw"])
        totals["ups"] += float(row["ups_kw"])
    return totals


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    capacity = derated_capacity_kw(
        float(row["rated_kw"]), float(row["derating_percent"])
    )
    row["derated_capacity_kw"] = capacity
    totals = _load_totals(store, str(row["code"]))
    row["critical_kw"] = round(totals["critical"], 3)
    row["essential_kw"] = round(totals["essential"], 3)
    row["deferrable_kw"] = round(totals["deferrable"], 3)
    row["ups_load_kw"] = round(totals["ups"], 3)
    committed = totals["critical"] + totals["essential"]
    row["committed_kw"] = round(committed, 3)
    row["headroom_kw"] = round(capacity - committed, 3)
    row["headroom_percent"] = (
        round((capacity - committed) / capacity * 100.0, 2) if capacity > 0 else None
    )
    row["fuel_percent"] = (
        percent(float(row["fuel_level_litres"]), float(row["fuel_capacity_litres"]))
        if row["fuel_capacity_litres"]
        else None
    )
    row["autonomy_hours"] = autonomy_hours(
        float(row["fuel_level_litres"] or 0),
        committed,
        float(row["consumption_litres_per_kwh"]),
    )
    row["ups_bridge_minutes"] = ups_bridge_minutes(float(row["ups_kwh"]), totals["ups"])
    row["next_exercise_due_on"] = add_days(
        str(row["last_exercised_on"]), EXERCISE_INTERVAL_DAYS
    )
    row["service_hours_left"] = round(
        SERVICE_INTERVAL_HOURS
        - (float(row["run_hours"]) - float(row["last_service_run_hours"])),
        2,
    )
    row["next_fuel_polish_due_on"] = (
        add_days(str(row["last_fuel_polished_on"]), FUEL_POLISH_INTERVAL_DAYS)
        if row["fuel_type"] == "diesel"
        else None
    )
    row["next_battery_due_on"] = add_days(
        str(row["battery_installed_on"]), BATTERY_INTERVAL_DAYS
    )
    latest = store.one(
        "SELECT tested_on, verdict, load_percent FROM generator_tests"
        " WHERE generator_code = ? ORDER BY tested_on DESC, id DESC"
        " LIMIT 1",
        (row["code"],),
    )
    row["last_tested_on"] = latest["tested_on"] if latest else None
    row["last_test_verdict"] = latest["verdict"] if latest else None
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM power_incidents"
            " WHERE generator_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    _ = day
    return row


def get_generator(store: Store, code: str) -> Row:
    result = _decorate(store, _generator_row(store, code))
    result["loads"] = list_loads(store, generator_code=code)
    result["tests"] = list_tests(store, generator_code=code, limit=20)
    result["outages"] = list_outages(store, generator_code=code, limit=20)
    result["events"] = list_events(store, generator_code=code)
    result["incidents"] = list_incidents(store, generator_code=code)
    return result


def create_generator(
    store: Store,
    actor: str,
    *,
    code: str,
    fuel_type: str = "diesel",
    rated_kw: float,
    derating_percent: float = 0.0,
    nominal_voltage_v: float = 400.0,
    nominal_frequency_hz: float = 50.0,
    fuel_capacity_litres: float | None = None,
    fuel_level_litres: float | None = None,
    consumption_litres_per_kwh: float | None = None,
    ups_kwh: float = 0.0,
    run_hours: float = 0.0,
    installed_on: str | None = None,
    exercised_on: str | None = None,
    fuel_polished_on: str | None = None,
    battery_installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "generator code")
    fuel_type = validate_choice(fuel_type, FUEL_TYPES, "fuel_type")
    rated = validate_float(rated_kw, "rated_kw", minimum=1, maximum=100_000)
    derating = validate_float(
        derating_percent, "derating_percent", minimum=0, maximum=60
    )
    voltage = validate_float(
        nominal_voltage_v, "nominal_voltage_v", minimum=100, maximum=1000
    )
    frequency = validate_float(
        nominal_frequency_hz, "nominal_frequency_hz", minimum=45, maximum=65
    )
    capacity = (
        validate_float(
            fuel_capacity_litres,
            "fuel_capacity_litres",
            minimum=1,
            maximum=1_000_000,
        )
        if fuel_capacity_litres is not None
        else None
    )
    level = (
        validate_float(
            fuel_level_litres,
            "fuel_level_litres",
            minimum=0,
            maximum=1_000_000,
        )
        if fuel_level_litres is not None
        else capacity
    )
    if fuel_type in ("diesel", "propane") and capacity is None:
        raise ValidationError(
            f"a {fuel_type} generator needs a fuel tank capacity;"
            " autonomy is fuel divided by burn",
            code="fuel_capacity_required",
        )
    if capacity is not None and level is not None and level > capacity:
        raise ValidationError(
            f"fuel level {level:g} L exceeds the {capacity:g} L tank",
            code="fuel_over_capacity",
        )
    consumption = (
        validate_float(
            consumption_litres_per_kwh,
            "consumption_litres_per_kwh",
            minimum=0,
            maximum=2,
        )
        if consumption_litres_per_kwh is not None
        else DEFAULT_CONSUMPTION[fuel_type]
    )
    ups = validate_float(ups_kwh, "ups_kwh", minimum=0, maximum=100_000)
    hours = validate_float(run_hours, "run_hours", minimum=0, maximum=1_000_000)
    installed = date_or_today(installed_on, "installed_on")
    dates = {
        "last_exercised_on": date_or_today(exercised_on or installed, "exercised_on"),
        "last_fuel_polished_on": date_or_today(
            fuel_polished_on or installed, "fuel_polished_on"
        ),
        "battery_installed_on": date_or_today(
            battery_installed_on or installed, "battery_installed_on"
        ),
    }
    for label, day in [("installed_on", installed), *dates.items()]:
        if day > today_iso():
            raise ValidationError(
                f"{label} cannot be in the future", code="date_in_future"
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM generators WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"generator {code} already exists", code="generator_exists"
            )
        conn.execute(
            "INSERT INTO generators (code, fuel_type, rated_kw,"
            " derating_percent, nominal_voltage_v, nominal_frequency_hz,"
            " fuel_capacity_litres, fuel_level_litres,"
            " consumption_litres_per_kwh, ups_kwh, run_hours,"
            " last_service_run_hours, status, installed_on,"
            " last_exercised_on, last_fuel_polished_on,"
            " battery_installed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'standby',"
            " ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                fuel_type,
                rated,
                derating,
                voltage,
                frequency,
                capacity,
                level,
                consumption,
                ups,
                hours,
                hours,
                installed,
                dates["last_exercised_on"],
                dates["last_fuel_polished_on"],
                dates["battery_installed_on"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "generator_registered",
            "generator",
            code,
            f"{fuel_type} generator rated {rated:g} kW"
            f" ({derated_capacity_kw(rated, derating):g} kW derated),"
            f" fuel {level if level is not None else 'mains'}"
            f"{' L' if level is not None else ''}, UPS {ups:g} kWh",
        )
    return get_generator(store, code)


def list_generators(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM generators WHERE status = ? ORDER BY code",
            (validate_choice(status, STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM generators ORDER BY code")
    return [_decorate(store, row) for row in rows]


def set_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        generator = _generator_row(store, code)
        current = str(generator["status"])
        if status == current:
            raise ConflictError(
                f"generator {generator['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            hint = (
                "; a degraded generator recovers through service and"
                " a passing exercise test"
                if current == "degraded"
                else ""
            )
            raise ConflictError(
                f"a {current} generator cannot move to {status}" f" directly{hint}",
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE generators SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), generator["code"]),
        )
        store.audit(
            conn,
            actor,
            "generator_status",
            "generator",
            str(generator["code"]),
            f"{current} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_generator(store, code)


def add_load(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    code: str,
    name: str,
    kw: float,
    priority: str = "critical",
    tank_code: str | None = None,
    on_ups: bool = False,
    max_outage_minutes: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "load code")
    name = validate_text(name, "name")
    load_kw = validate_float(kw, "kw", minimum=0.01, maximum=100_000)
    priority = validate_choice(priority, PRIORITIES, "priority")
    max_outage = (
        validate_float(
            max_outage_minutes,
            "max_outage_minutes",
            minimum=0,
            maximum=100_000,
        )
        if max_outage_minutes is not None
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        generator = _generator_row(store, generator_code)
        if generator["status"] == "decommissioned":
            raise ConflictError(
                f"generator {generator['code']} is decommissioned",
                code="generator_decommissioned",
            )
        if tank_code is not None:
            tank_code = validate_code(tank_code, "tank code")
            if not store.one("SELECT code FROM tanks WHERE code = ?", (tank_code,)):
                raise NotFoundError(
                    f"tank {tank_code} does not exist", code="tank_not_found"
                )
        if conn.execute(
            "SELECT code FROM power_loads WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"load {code} already exists", code="load_exists")
        if priority in ("critical", "essential"):
            totals = _load_totals(store, str(generator["code"]))
            committed = totals["critical"] + totals["essential"] + load_kw
            capacity = derated_capacity_kw(
                float(generator["rated_kw"]),
                float(generator["derating_percent"]),
            )
            if committed > capacity:
                raise ValidationError(
                    f"adding {load_kw:g} kW of {priority} load takes"
                    f" committed load to {committed:g} kW, over the"
                    f" {capacity:g} kW derated capacity of"
                    f" {generator['code']}; shed it as deferrable or"
                    " uprate the generator",
                    code="generator_overloaded",
                )
        conn.execute(
            "INSERT INTO power_loads (code, generator_code, tank_code,"
            " name, kw, priority, on_ups, max_outage_minutes, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                generator["code"],
                tank_code,
                name,
                load_kw,
                priority,
                1 if on_ups else 0,
                max_outage,
                notes,
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "power_load_added",
            "generator",
            str(generator["code"]),
            f"load {code} ({name}) {load_kw:g} kW {priority}"
            + (f" for tank {tank_code}" if tank_code else "")
            + (" on UPS" if on_ups else ""),
        )
        result = store.one("SELECT * FROM power_loads WHERE code = ?", (code,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    return result


def list_loads(
    store: Store,
    *,
    generator_code: str | None = None,
    priority: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if generator_code is not None:
        _generator_row(store, generator_code)
        clauses.append("generator_code = ?")
        params.append(validate_code(generator_code, "generator code"))
    if priority is not None:
        clauses.append("priority = ?")
        params.append(validate_choice(priority, PRIORITIES, "priority"))
    sql = "SELECT * FROM power_loads"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY generator_code, priority, code"
    return store.all(sql, tuple(params))


def _open_incident(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    generator: Row,
    *,
    kind: str,
    on: str,
    cause: str,
    test_id: int | None,
) -> None:
    conn.execute(
        "UPDATE generators SET status = 'degraded', updated_at = ?" " WHERE code = ?",
        (now_iso(), generator["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO power_incidents (generator_code, kind, opened_on,"
        " cause, test_id, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (generator["code"], kind, on, cause, test_id, now_iso(), now_iso()),
    )
    store.audit(
        conn,
        actor,
        "power_incident_opened",
        "generator",
        str(generator["code"]),
        f"incident {int(cursor.lastrowid or 0)} ({kind}): {cause}",
    )


def record_test(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    duration_minutes: float,
    load_kw: float,
    start_seconds: float,
    voltage_v: float,
    frequency_hz: float,
    coolant_temp_c: float | None = None,
    oil_pressure_bar: float | None = None,
    fuel_used_litres: float | None = None,
    tested_on: str | None = None,
    notes: str = "",
) -> Row:
    duration = validate_float(
        duration_minutes, "duration_minutes", minimum=0.1, maximum=10_000
    )
    load = validate_float(load_kw, "load_kw", minimum=0, maximum=100_000)
    start = validate_float(start_seconds, "start_seconds", minimum=0, maximum=3600)
    voltage = validate_float(voltage_v, "voltage_v", minimum=0, maximum=2000)
    frequency = validate_float(frequency_hz, "frequency_hz", minimum=0, maximum=100)
    coolant = (
        validate_float(coolant_temp_c, "coolant_temp_c", minimum=0, maximum=200)
        if coolant_temp_c is not None
        else None
    )
    oil = (
        validate_float(oil_pressure_bar, "oil_pressure_bar", minimum=0, maximum=20)
        if oil_pressure_bar is not None
        else None
    )
    fuel_used = (
        validate_float(
            fuel_used_litres, "fuel_used_litres", minimum=0, maximum=1_000_000
        )
        if fuel_used_litres is not None
        else None
    )
    day = date_or_today(tested_on, "tested_on")
    if day > today_iso():
        raise ValidationError(
            "tested_on cannot be in the future", code="date_in_future"
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        generator = _generator_row(store, generator_code)
        if generator["status"] == "decommissioned":
            raise ConflictError(
                f"generator {generator['code']} is decommissioned",
                code="generator_decommissioned",
            )
        if day < str(generator["installed_on"]):
            raise ValidationError(
                f"tested_on {day} predates installation"
                f" on {generator['installed_on']}",
                code="date_before_installed",
            )
        capacity = derated_capacity_kw(
            float(generator["rated_kw"]), float(generator["derating_percent"])
        )
        load_percent = percent(load, capacity)
        if fuel_used is None:
            fuel_used = round(
                load
                * (duration / 60.0)
                * float(generator["consumption_litres_per_kwh"]),
                3,
            )
        nominal_v = float(generator["nominal_voltage_v"])
        nominal_f = float(generator["nominal_frequency_hz"])
        failures: list[str] = []
        if start > START_FAIL_SECONDS:
            failures.append(
                f"started in {start:g}s, over the" f" {START_FAIL_SECONDS:g}s limit"
            )
        if abs(voltage - nominal_v) > nominal_v * VOLTAGE_BAND_PERCENT / 100:
            failures.append(
                f"voltage {voltage:g} V outside ±{VOLTAGE_BAND_PERCENT:g}%"
                f" of {nominal_v:g} V"
            )
        if abs(frequency - nominal_f) > FREQUENCY_BAND_HZ:
            failures.append(
                f"frequency {frequency:g} Hz outside"
                f" {nominal_f:g}±{FREQUENCY_BAND_HZ:g} Hz"
            )
        if coolant is not None and coolant > COOLANT_MAX_C:
            failures.append(f"coolant {coolant:g} C over {COOLANT_MAX_C:g} C")
        if oil is not None and oil < OIL_PRESSURE_MIN_BAR:
            failures.append(
                f"oil pressure {oil:g} bar under" f" {OIL_PRESSURE_MIN_BAR:g} bar"
            )
        if load > capacity:
            failures.append(
                f"test load {load:g} kW over derated capacity" f" {capacity:g} kW"
            )
        if failures:
            verdict = "fail"
            cause = "; ".join(failures)
        elif (
            generator["fuel_type"] == "diesel" and load_percent < WET_STACK_LOAD_PERCENT
        ) or duration < MIN_TEST_MINUTES:
            verdict = "marginal"
            cause = ""
        else:
            verdict = "pass"
            cause = ""
        cursor = conn.execute(
            "INSERT INTO generator_tests (generator_code, tested_on,"
            " tested_by, duration_minutes, load_kw, load_percent,"
            " start_seconds, voltage_v, frequency_hz, coolant_temp_c,"
            " oil_pressure_bar, fuel_used_litres, verdict, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?)",
            (
                generator["code"],
                day,
                actor,
                duration,
                load,
                round(load_percent, 2),
                start,
                voltage,
                frequency,
                coolant,
                oil,
                fuel_used,
                verdict,
                notes,
                now_iso(),
            ),
        )
        test_id = int(cursor.lastrowid or 0)
        fuel_level = generator["fuel_level_litres"]
        new_level = (
            max(0.0, float(fuel_level) - fuel_used) if fuel_level is not None else None
        )
        conn.execute(
            "UPDATE generators SET fuel_level_litres = ?,"
            " run_hours = run_hours + ?, last_exercised_on = ?,"
            " updated_at = ? WHERE code = ?",
            (new_level, duration / 60.0, day, now_iso(), generator["code"]),
        )
        store.audit(
            conn,
            actor,
            "generator_test",
            "generator",
            str(generator["code"]),
            f"exercise {duration:g} min at {load:g} kW"
            f" ({load_percent:.0f}% of derated), start {start:g}s,"
            f" verdict {verdict}",
        )
        if verdict == "fail":
            open_row = store.one(
                "SELECT id FROM power_incidents WHERE generator_code = ?"
                " AND status = 'open'",
                (generator["code"],),
            )
            if open_row is None:
                _open_incident(
                    conn,
                    store,
                    actor,
                    generator,
                    kind="test-failure",
                    on=day,
                    cause=cause,
                    test_id=test_id,
                )
            else:
                conn.execute(
                    "UPDATE power_incidents SET cause = ?, test_id = ?,"
                    " updated_at = ? WHERE id = ?",
                    (cause, test_id, now_iso(), open_row["id"]),
                )
        elif verdict == "pass" and generator["status"] == "degraded":
            _try_recover(conn, store, actor, generator, on=day, test_id=test_id)
        result = store.one("SELECT * FROM generator_tests WHERE id = ?", (test_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    result["generator_status"] = _generator_row(store, generator_code)["status"]
    return result


def _try_recover(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    generator: Row,
    *,
    on: str,
    test_id: int,
) -> None:
    incident = store.one(
        "SELECT * FROM power_incidents WHERE generator_code = ?" " AND status = 'open'",
        (generator["code"],),
    )
    if incident is None:
        return
    evidence = store.one(
        "SELECT id FROM power_events WHERE generator_code = ?"
        " AND kind IN ('service', 'battery-replacement')"
        " AND event_on >= ? ORDER BY event_on, id LIMIT 1",
        (generator["code"], incident["opened_on"]),
    )
    if evidence is None:
        return
    conn.execute(
        "UPDATE power_incidents SET status = 'closed', resolution = ?,"
        " resolved_on = ?, updated_at = ? WHERE id = ?",
        (
            f"service event {evidence['id']} followed by passing" f" test {test_id}",
            on,
            now_iso(),
            incident["id"],
        ),
    )
    conn.execute(
        "UPDATE generators SET status = 'standby', updated_at = ?" " WHERE code = ?",
        (now_iso(), generator["code"]),
    )
    store.audit(
        conn,
        actor,
        "generator_recovered",
        "generator",
        str(generator["code"]),
        f"incident {incident['id']} closed by passing test {test_id}"
        f" after service event {evidence['id']}",
    )


def list_tests(
    store: Store, *, generator_code: str | None = None, limit: int = 100
) -> list[Row]:
    if generator_code is not None:
        _generator_row(store, generator_code)
        return store.all(
            "SELECT * FROM generator_tests WHERE generator_code = ?"
            " ORDER BY tested_on DESC, id DESC LIMIT ?",
            (validate_code(generator_code, "generator code"), limit),
        )
    return store.all(
        "SELECT * FROM generator_tests" " ORDER BY tested_on DESC, id DESC LIMIT ?",
        (limit,),
    )


def record_outage(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    started_on: str,
    duration_minutes: float,
    cause: str = "grid-failure",
    generator_started: bool = True,
    load_served_kw: float = 0.0,
    fuel_used_litres: float | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(started_on, "started_on")
    if day > today_iso():
        raise ValidationError(
            "started_on cannot be in the future", code="date_in_future"
        )
    duration = validate_float(
        duration_minutes, "duration_minutes", minimum=0.1, maximum=100_000
    )
    cause = validate_choice(cause, OUTAGE_CAUSES, "cause")
    served = validate_float(
        load_served_kw, "load_served_kw", minimum=0, maximum=100_000
    )
    fuel_used = (
        validate_float(
            fuel_used_litres, "fuel_used_litres", minimum=0, maximum=1_000_000
        )
        if fuel_used_litres is not None
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        generator = _generator_row(store, generator_code)
        if day < str(generator["installed_on"]):
            raise ValidationError(
                f"started_on {day} predates installation"
                f" on {generator['installed_on']}",
                code="date_before_installed",
            )
        capacity = derated_capacity_kw(
            float(generator["rated_kw"]), float(generator["derating_percent"])
        )
        if generator_started and served > capacity:
            raise ValidationError(
                f"load served {served:g} kW exceeds derated capacity"
                f" {capacity:g} kW; the machine cannot have carried it",
                code="served_over_capacity",
            )
        totals = _load_totals(store, str(generator["code"]))
        if not generator_started:
            outcome = "failed"
            served = 0.0
        elif served < totals["critical"]:
            outcome = "partial"
        else:
            outcome = "served"
        if fuel_used is None:
            fuel_used = round(
                served
                * (duration / 60.0)
                * float(generator["consumption_litres_per_kwh"]),
                3,
            )
        cursor = conn.execute(
            "INSERT INTO power_outages (generator_code, started_on,"
            " duration_minutes, cause, generator_started, load_served_kw,"
            " critical_kw, fuel_used_litres, outcome, recorded_by,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                generator["code"],
                day,
                duration,
                cause,
                1 if generator_started else 0,
                served,
                round(totals["critical"], 3),
                fuel_used,
                outcome,
                actor,
                notes,
                now_iso(),
            ),
        )
        outage_id = int(cursor.lastrowid or 0)
        fuel_level = generator["fuel_level_litres"]
        new_level = (
            max(0.0, float(fuel_level) - fuel_used) if fuel_level is not None else None
        )
        conn.execute(
            "UPDATE generators SET fuel_level_litres = ?,"
            " run_hours = run_hours + ?, updated_at = ? WHERE code = ?",
            (
                new_level,
                duration / 60.0 if generator_started else 0.0,
                now_iso(),
                generator["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "power_outage",
            "generator",
            str(generator["code"]),
            f"outage {duration:g} min ({cause}), generator"
            f" {'started' if generator_started else 'FAILED to start'},"
            f" served {served:g} kW of {totals['critical']:g} kW"
            f" critical: {outcome}",
        )
        if outcome == "failed" and generator["status"] != "decommissioned":
            open_row = store.one(
                "SELECT id FROM power_incidents WHERE generator_code = ?"
                " AND status = 'open'",
                (generator["code"],),
            )
            if open_row is None:
                _open_incident(
                    conn,
                    store,
                    actor,
                    generator,
                    kind="failed-start",
                    on=day,
                    cause=f"generator failed to start in a"
                    f" {duration:g}-minute {cause} outage",
                    test_id=None,
                )
        result = store.one("SELECT * FROM power_outages WHERE id = ?", (outage_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    result["generator_status"] = _generator_row(store, generator_code)["status"]
    return result


def list_outages(
    store: Store, *, generator_code: str | None = None, limit: int = 100
) -> list[Row]:
    if generator_code is not None:
        _generator_row(store, generator_code)
        return store.all(
            "SELECT * FROM power_outages WHERE generator_code = ?"
            " ORDER BY started_on DESC, id DESC LIMIT ?",
            (validate_code(generator_code, "generator code"), limit),
        )
    return store.all(
        "SELECT * FROM power_outages" " ORDER BY started_on DESC, id DESC LIMIT ?",
        (limit,),
    )


def _record_event(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    kind: str,
    event_on: str | None,
    amount_litres: float | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(event_on, "event_on")
    if day > today_iso():
        raise ValidationError("event_on cannot be in the future", code="date_in_future")
    notes = optional_text(notes, "notes")
    amount = (
        validate_float(amount_litres, "amount_litres", minimum=0.1, maximum=1_000_000)
        if amount_litres is not None
        else None
    )
    if kind == "fuel-delivery" and amount is None:
        raise ValidationError(
            "a fuel delivery must state the litres delivered",
            code="amount_required",
        )
    with store.mutate(actor) as conn:
        generator = _generator_row(store, generator_code)
        if generator["status"] == "decommissioned":
            raise ConflictError(
                f"generator {generator['code']} is decommissioned",
                code="generator_decommissioned",
            )
        if kind in ("fuel-delivery", "fuel-polish") and (
            generator["fuel_capacity_litres"] is None
        ):
            raise ValidationError(
                "a mains-gas generator has no fuel tank to fill or polish",
                code="no_fuel_tank",
            )
        if day < str(generator["installed_on"]):
            raise ValidationError(
                f"event_on {day} predates installation"
                f" on {generator['installed_on']}",
                code="date_before_installed",
            )
        level_before = generator["fuel_level_litres"]
        if kind == "fuel-delivery" and amount is not None:
            if float(level_before or 0) + amount > float(
                generator["fuel_capacity_litres"]
            ):
                raise ValidationError(
                    f"delivery of {amount:g} L overfills the"
                    f" {float(generator['fuel_capacity_litres']):g} L"
                    f" tank (holding {float(level_before or 0):g} L)",
                    code="delivery_overfills",
                )
        cursor = conn.execute(
            "INSERT INTO power_events (generator_code, kind, event_on,"
            " event_by, amount_litres, fuel_level_before,"
            " run_hours_at_event, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                generator["code"],
                kind,
                day,
                actor,
                amount,
                level_before,
                generator["run_hours"],
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        if kind == "fuel-delivery" and amount is not None:
            conn.execute(
                "UPDATE generators SET fuel_level_litres = ?,"
                " updated_at = ? WHERE code = ?",
                (
                    round(float(level_before or 0) + amount, 3),
                    now_iso(),
                    generator["code"],
                ),
            )
        elif kind == "fuel-polish":
            conn.execute(
                "UPDATE generators SET last_fuel_polished_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), generator["code"]),
            )
        elif kind == "battery-replacement":
            conn.execute(
                "UPDATE generators SET battery_installed_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), generator["code"]),
            )
        elif kind == "service":
            conn.execute(
                "UPDATE generators SET last_service_run_hours ="
                " run_hours, updated_at = ? WHERE code = ?",
                (now_iso(), generator["code"]),
            )
        store.audit(
            conn,
            actor,
            "power_event",
            "generator",
            str(generator["code"]),
            f"{kind} on {day}"
            + (f", +{amount:g} L fuel" if kind == "fuel-delivery" and amount else ""),
        )
        result = store.one("SELECT * FROM power_events WHERE id = ?", (event_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    return result


def service(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    serviced_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, generator_code, kind="service", event_on=serviced_on, notes=notes
    )


def deliver_fuel(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    amount_litres: float,
    delivered_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        generator_code,
        kind="fuel-delivery",
        event_on=delivered_on,
        amount_litres=amount_litres,
        notes=notes,
    )


def polish_fuel(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    polished_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        generator_code,
        kind="fuel-polish",
        event_on=polished_on,
        notes=notes,
    )


def replace_battery(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    replaced_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        generator_code,
        kind="battery-replacement",
        event_on=replaced_on,
        notes=notes,
    )


def load_bank_test(
    store: Store,
    actor: str,
    generator_code: str,
    *,
    tested_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        generator_code,
        kind="load-bank-test",
        event_on=tested_on,
        notes=notes,
    )


def list_events(
    store: Store, *, generator_code: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if generator_code is not None:
        _generator_row(store, generator_code)
        clauses.append("generator_code = ?")
        params.append(validate_code(generator_code, "generator code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EVENT_KINDS, "kind"))
    sql = "SELECT * FROM power_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_on DESC, id DESC"
    return store.all(sql, tuple(params))


def list_incidents(
    store: Store, *, generator_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if generator_code is not None:
        _generator_row(store, generator_code)
        clauses.append("generator_code = ?")
        params.append(validate_code(generator_code, "generator code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM power_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on DESC, id DESC"
    return store.all(sql, tuple(params))


def power_plan(store: Store, generator_code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    generator = _decorate(store, _generator_row(store, generator_code), as_of=day)
    plan: Row = {
        "generator_code": generator["code"],
        "fuel_type": generator["fuel_type"],
        "status": generator["status"],
        "as_of": day,
        "rated_kw": generator["rated_kw"],
        "derated_capacity_kw": generator["derated_capacity_kw"],
        "critical_kw": generator["critical_kw"],
        "essential_kw": generator["essential_kw"],
        "deferrable_kw": generator["deferrable_kw"],
        "committed_kw": generator["committed_kw"],
        "headroom_kw": generator["headroom_kw"],
        "headroom_percent": generator["headroom_percent"],
        "fuel_level_litres": generator["fuel_level_litres"],
        "fuel_capacity_litres": generator["fuel_capacity_litres"],
        "fuel_percent": generator["fuel_percent"],
        "autonomy_hours": generator["autonomy_hours"],
        "autonomy_hours_critical_only": autonomy_hours(
            float(generator["fuel_level_litres"] or 0),
            float(generator["critical_kw"]),
            float(generator["consumption_litres_per_kwh"]),
        ),
        "ups_kwh": generator["ups_kwh"],
        "ups_load_kw": generator["ups_load_kw"],
        "ups_bridge_minutes": generator["ups_bridge_minutes"],
        "run_hours": generator["run_hours"],
        "service_hours_left": generator["service_hours_left"],
        "last_test_verdict": generator["last_test_verdict"],
        "next_exercise_due_on": generator["next_exercise_due_on"],
        "next_fuel_polish_due_on": generator["next_fuel_polish_due_on"],
        "next_battery_due_on": generator["next_battery_due_on"],
    }
    dues = [
        ("exercise", str(generator["next_exercise_due_on"])),
        ("battery-replacement", str(generator["next_battery_due_on"])),
    ]
    if generator["next_fuel_polish_due_on"]:
        dues.append(("fuel-polish", str(generator["next_fuel_polish_due_on"])))
    plan["next_due"] = min(dues, key=lambda item: item[1])[0]
    plan["next_due_on"] = min(dues, key=lambda item: item[1])[1]
    return plan


def power_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    items: list[Row] = []
    for generator in list_generators(store):
        if generator["status"] == "decommissioned":
            continue
        code = str(generator["code"])
        if generator["status"] == "degraded":
            items.append(
                {
                    "generator_code": code,
                    "kind": "degraded",
                    "detail": "open incident needs service and a passing"
                    " exercise test",
                }
            )
        if str(generator["next_exercise_due_on"]) < day:
            items.append(
                {
                    "generator_code": code,
                    "kind": "exercise-overdue",
                    "detail": f"was due {generator['next_exercise_due_on']}",
                }
            )
        fuel_percent = generator["fuel_percent"]
        if fuel_percent is not None and float(fuel_percent) < FUEL_LOW_PERCENT:
            items.append(
                {
                    "generator_code": code,
                    "kind": "fuel-low",
                    "detail": f"fuel {float(fuel_percent):.0f}%"
                    f" ({generator['fuel_level_litres']:g} L), autonomy"
                    f" {generator['autonomy_hours']} h at committed load",
                }
            )
        headroom = generator["headroom_percent"]
        if headroom is not None and float(headroom) < HEADROOM_LOW_PERCENT:
            items.append(
                {
                    "generator_code": code,
                    "kind": "headroom-thin",
                    "detail": f"headroom {float(headroom):.0f}% of derated" " capacity",
                }
            )
        if float(generator["service_hours_left"]) <= 0:
            items.append(
                {
                    "generator_code": code,
                    "kind": "service-overdue",
                    "detail": f"{-float(generator['service_hours_left']):g}"
                    " run hours past the service interval",
                }
            )
        polish = generator["next_fuel_polish_due_on"]
        if polish and str(polish) < day:
            items.append(
                {
                    "generator_code": code,
                    "kind": "fuel-polish-overdue",
                    "detail": f"was due {polish}",
                }
            )
        if str(generator["next_battery_due_on"]) < day:
            items.append(
                {
                    "generator_code": code,
                    "kind": "battery-overdue",
                    "detail": f"was due {generator['next_battery_due_on']}",
                }
            )
    return {"as_of": day, "due": items, "count": len(items)}


def power_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    generators = list_generators(store)
    by_status: dict[str, int] = {}
    for generator in generators:
        by_status[str(generator["status"])] = (
            by_status.get(str(generator["status"]), 0) + 1
        )
    outages = store.one(
        "SELECT COUNT(*) AS n,"
        " COALESCE(SUM(duration_minutes), 0) AS minutes,"
        " COALESCE(SUM(CASE WHEN outcome = 'failed' THEN 1 ELSE 0 END),"
        " 0) AS failed,"
        " COALESCE(SUM(CASE WHEN outcome = 'partial' THEN 1 ELSE 0 END),"
        " 0) AS partial FROM power_outages"
        " WHERE started_on > ? AND started_on <= ?",
        (add_days(day, -90), day),
    )
    tests = store.all(
        "SELECT verdict, COUNT(*) AS n FROM generator_tests"
        " WHERE tested_on > ? AND tested_on <= ? GROUP BY verdict",
        (add_days(day, -90), day),
    )
    autonomies = [
        float(g["autonomy_hours"])
        for g in generators
        if g["autonomy_hours"] is not None
    ]
    return {
        "as_of": day,
        "generators": len(generators),
        "by_status": by_status,
        "degraded": [str(g["code"]) for g in generators if g["status"] == "degraded"],
        "outages_90d": int(outages["n"]) if outages else 0,
        "outage_minutes_90d": (round(float(outages["minutes"]), 1) if outages else 0.0),
        "outages_failed_90d": int(outages["failed"]) if outages else 0,
        "outages_partial_90d": int(outages["partial"]) if outages else 0,
        "tests_90d": {str(t["verdict"]): int(t["n"]) for t in tests},
        "min_autonomy_hours": min(autonomies) if autonomies else None,
        "open_incidents": int(
            store.scalar("SELECT COUNT(*) FROM power_incidents WHERE status = 'open'")
            or 0
        ),
    }
