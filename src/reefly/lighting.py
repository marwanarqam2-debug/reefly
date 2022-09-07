"""Lighting: fixtures, photoperiod schedules, PAR and lamp life.

Light is life support for photosynthetic animals and a welfare input
for everything else, so this module treats it as arithmetic rather
than decoration:

* A schedule is a trapezoid -- ramp up, peak, ramp down -- so the
  effective full-power hours are ``peak * (photoperiod - ramp)`` and
  the daily light integral (DLI, mol/m2/day) is PAR times those
  effective seconds over a million.
* PAR attenuates with depth by Beer-Lambert; the audit estimates PAR
  at a reference depth from the summed, depreciation-adjusted output
  of the tank's active fixtures.
* Lamp output depreciates linearly to 70% at rated life, and hours
  are logged against the lamp so replacement is due on evidence, not
  on a calendar guess. Replacing a lamp resets the clock and keeps
  the cost history.
* Species light needs (PAR band, photoperiod band) are checked
  against the tank audit for every resident species, so a schedule
  change that would starve or scorch a coral is visible before the
  animals show it.
"""

from __future__ import annotations

import math
from datetime import date

from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_range,
    validate_text,
)

FIXTURE_KINDS = ("led", "metal-halide", "t5", "fluorescent", "plasma", "natural")
FIXTURE_STATUSES = ("active", "failed", "maintenance", "retired")
# Default rated lamp life per kind, hours; overridable per fixture.
DEFAULT_LAMP_LIFE_HOURS = {
    "led": 50_000.0,
    "metal-halide": 6_000.0,
    "t5": 12_000.0,
    "fluorescent": 10_000.0,
    "plasma": 30_000.0,
    "natural": 100_000.0,
}
REPLACEMENT_REASONS = ("scheduled", "failed", "spectrum-shift", "upgrade", "damage")
# Output fraction remaining at end of rated life.
END_OF_LIFE_OUTPUT = 0.70
# Beer-Lambert attenuation per metre by salinity class (clear water).
ATTENUATION_PER_METRE = {"fresh": 0.45, "brackish": 0.60, "marine": 0.35}
# A lamp is "due soon" inside this fraction of rated life.
DUE_SOON_FRACTION = 0.90
STATUS_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("failed", "maintenance", "retired"),
    "failed": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


# -- pure calculations ----------------------------------------------------


def photoperiod_hours(lights_on_minutes: int, lights_off_minutes: int) -> float:
    """Hours between lights-on and lights-off, wrapping past midnight."""
    span = (lights_off_minutes - lights_on_minutes) % (24 * 60)
    return span / 60.0


def effective_peak_hours(
    photoperiod: float, ramp_minutes: int, peak_percent: float
) -> float:
    """Full-power-equivalent hours under a trapezoidal schedule.

    The two ramps average half of peak, so together they cost one
    ramp's worth of peak time.
    """
    return max(0.0, photoperiod - ramp_minutes / 60.0) * peak_percent / 100.0


def daily_light_integral(par: float, effective_hours: float) -> float:
    """DLI in mol/m2/day from PAR (umol/m2/s) and effective hours."""
    return par * effective_hours * 3600.0 / 1_000_000.0


def par_at_depth(par_surface: float, depth_cm: float, salinity_class: str) -> float:
    """Beer-Lambert PAR at ``depth_cm`` for the tank's water class."""
    k = ATTENUATION_PER_METRE.get(salinity_class, 0.45)
    return par_surface * math.exp(-k * depth_cm / 100.0)


def depreciation_factor(hours_used: float, lamp_life_hours: float) -> float:
    """Output fraction left: 1.0 new, 0.70 at rated life, floor 0.50."""
    if lamp_life_hours <= 0:
        return END_OF_LIFE_OUTPUT
    fraction = min(hours_used / lamp_life_hours, 1.5)
    factor = 1.0 - (1.0 - END_OF_LIFE_OUTPUT) * fraction
    return max(0.50, factor)


def lamp_state(hours_used: float, lamp_life_hours: float) -> str:
    """``ok`` / ``due-soon`` / ``overdue`` for a lamp's logged hours."""
    if hours_used >= lamp_life_hours:
        return "overdue"
    if hours_used >= DUE_SOON_FRACTION * lamp_life_hours:
        return "due-soon"
    return "ok"


def seasonal_photoperiod(
    base_hours: float, on: str, *, amplitude: float = 1.5
) -> float:
    """Photoperiod with a sinusoidal seasonal swing around the base.

    Peaks at the June solstice (day 172), troughs at the December
    solstice; ``amplitude`` is the half-swing in hours.
    """
    day = date.fromisoformat(on).timetuple().tm_yday
    swing = amplitude * math.cos(2.0 * math.pi * (day - 172) / 365.25)
    return round(min(24.0, max(0.0, base_hours + swing)), 2)


# -- fixtures ---------------------------------------------------------------


def _enrich_fixture(row: Row) -> Row:
    row = dict(row)
    row["lamp_state"] = lamp_state(row["hours_used"], row["lamp_life_hours"])
    row["life_used_percent"] = percent(row["hours_used"], row["lamp_life_hours"])
    row["hours_remaining"] = round(row["lamp_life_hours"] - row["hours_used"], 1)
    row["output_factor"] = round(
        depreciation_factor(row["hours_used"], row["lamp_life_hours"]), 3
    )
    row["effective_par"] = round(row["par_at_surface"] * row["output_factor"], 1)
    return row


def get_fixture(store: Store, code: str) -> Row:
    code = validate_code(code, "fixture code")
    row = store.one("SELECT * FROM light_fixtures WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"light fixture {code} does not exist", code="fixture_not_found"
        )
    return _enrich_fixture(row)


def create_fixture(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    name: str,
    kind: str,
    wattage: float,
    par_at_surface: float,
    kelvin: int = 10000,
    installed_on: str | None = None,
    lamp_life_hours: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "fixture code")
    tank = tanks_mod.get_tank(store, tank_code)
    if tank["status"] == "decommissioned":
        raise ConflictError(
            f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
        )
    kind = validate_choice(kind, FIXTURE_KINDS, "kind")
    wattage = validate_float(wattage, "wattage", minimum=0.0)
    if wattage <= 0:
        raise ValidationError("wattage must be positive", code="invalid_number")
    par_at_surface = validate_float(par_at_surface, "par_at_surface", minimum=0.0)
    kelvin = validate_int(kelvin, "kelvin", minimum=1000, maximum=30000)
    life = (
        validate_float(lamp_life_hours, "lamp_life_hours", minimum=0.0)
        if lamp_life_hours is not None
        else DEFAULT_LAMP_LIFE_HOURS[kind]
    )
    if life <= 0:
        raise ValidationError("lamp_life_hours must be positive")
    installed = _date_or_today(installed_on, "installed_on")
    if installed > today_iso():
        raise ValidationError("installed_on cannot be in the future")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM light_fixtures WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"light fixture {code} already exists", code="fixture_exists"
            )
        conn.execute(
            "INSERT INTO light_fixtures (code, tank_code, name, kind, wattage,"
            " par_at_surface, kelvin, installed_on, lamp_life_hours, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                validate_text(name, "name"),
                kind,
                wattage,
                par_at_surface,
                kelvin,
                installed,
                life,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "light_fixture", code, tank["code"])
    return get_fixture(store, code)


def list_fixtures(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    lamp_due: bool = False,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, FIXTURE_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, FIXTURE_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM light_fixtures {where} ORDER BY tank_code, code",  # noqa: S608
        tuple(params),
    )
    enriched = [_enrich_fixture(r) for r in rows]
    if lamp_due:
        enriched = [
            r for r in enriched if r["status"] == "active" and r["lamp_state"] != "ok"
        ]
    return enriched


def set_fixture_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    fixture = get_fixture(store, code)
    status = validate_choice(status, FIXTURE_STATUSES, "status")
    if status == fixture["status"]:
        raise ConflictError(
            f"fixture {fixture['code']} is already {status}",
            code="invalid_transition",
        )
    if status not in STATUS_TRANSITIONS[fixture["status"]]:
        raise ConflictError(
            f"fixture cannot move {fixture['status']} -> {status}",
            code="invalid_transition",
        )
    if status == "retired" and not reason.strip():
        raise ValidationError("retiring a fixture needs a reason")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE light_fixtures SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), fixture["code"]),
        )
        store.audit(
            conn, actor, f"status:{status}", "light_fixture", fixture["code"], reason
        )
    return get_fixture(store, fixture["code"])


def log_fixture_hours(
    store: Store, actor: str, code: str, *, hours: float, on: str | None = None
) -> Row:
    """Add run-hours to a lamp (e.g. from the schedule or a meter)."""
    fixture = get_fixture(store, code)
    if fixture["status"] == "retired":
        raise ConflictError(
            f"fixture {fixture['code']} is retired", code="fixture_retired"
        )
    hours = validate_float(hours, "hours", minimum=0.0)
    if hours <= 0 or hours > 24 * 31:
        raise ValidationError("hours must be in (0, 744] per log entry")
    _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE light_fixtures SET hours_used = hours_used + ?,"
            " updated_at = ? WHERE code = ?",
            (hours, now_iso(), fixture["code"]),
        )
        store.audit(
            conn,
            actor,
            "log-hours",
            "light_fixture",
            fixture["code"],
            f"+{hours:g}h",
        )
    return get_fixture(store, fixture["code"])


def replace_lamp(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    reason: str = "scheduled",
    cost_cents: str | int = 0,
    notes: str = "",
) -> Row:
    """Fit a new lamp: reset the hour clock, keep the cost history."""
    fixture = get_fixture(store, code)
    if fixture["status"] == "retired":
        raise ConflictError(
            f"fixture {fixture['code']} is retired", code="fixture_retired"
        )
    reason = validate_choice(reason, REPLACEMENT_REASONS, "reason")
    cost_cents = (
        parse_money_cents(cost_cents, "cost")
        if isinstance(cost_cents, str)
        else validate_int(cost_cents, "cost_cents", minimum=0)
    )
    if cost_cents < 0:
        raise ValidationError("cost must not be negative", code="invalid_money")
    replaced_on = _date_or_today(on, "on")
    if replaced_on < fixture["installed_on"]:
        raise ValidationError("replacement cannot predate installation")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lamp_replacements (fixture_code, replaced_on,"
            " replaced_by, hours_at_replacement, reason, cost_cents, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                fixture["code"],
                replaced_on,
                actor,
                fixture["hours_used"],
                reason,
                cost_cents,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        conn.execute(
            "UPDATE light_fixtures SET hours_used = 0, status = 'active',"
            " installed_on = ?, updated_at = ? WHERE code = ?",
            (replaced_on, now_iso(), fixture["code"]),
        )
        store.audit(
            conn, actor, "replace-lamp", "light_fixture", fixture["code"], reason
        )
    result = get_fixture(store, fixture["code"])
    result["replaced_hours"] = fixture["hours_used"]
    result["replacement_cost_cents"] = cost_cents
    return result


def list_lamp_replacements(
    store: Store, *, fixture_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    if fixture_code is not None:
        get_fixture(store, fixture_code)
        return store.all(
            "SELECT * FROM lamp_replacements WHERE fixture_code = ?"
            " ORDER BY replaced_on DESC, id DESC LIMIT ?",
            (validate_code(fixture_code, "fixture code"), limit),
        )
    return store.all(
        "SELECT * FROM lamp_replacements ORDER BY replaced_on DESC, id DESC" " LIMIT ?",
        (limit,),
    )


# -- schedules --------------------------------------------------------------


def _enrich_schedule(row: Row) -> Row:
    row = dict(row)
    row["lights_on"] = format_minutes(row["lights_on_minutes"])
    row["lights_off"] = format_minutes(row["lights_off_minutes"])
    photo = photoperiod_hours(row["lights_on_minutes"], row["lights_off_minutes"])
    row["photoperiod_hours"] = round(photo, 2)
    row["effective_peak_hours"] = round(
        effective_peak_hours(photo, row["ramp_minutes"], row["peak_percent"]), 2
    )
    row["seasonal"] = bool(row["seasonal"])
    row["active"] = bool(row["active"])
    return row


def get_schedule(store: Store, schedule_id: int) -> Row:
    row = store.one("SELECT * FROM light_schedules WHERE id = ?", (schedule_id,))
    if row is None:
        raise NotFoundError(
            f"light schedule {schedule_id} does not exist",
            code="schedule_not_found",
        )
    return _enrich_schedule(row)


def active_schedule(store: Store, tank_code: str) -> Row | None:
    row = store.one(
        "SELECT * FROM light_schedules WHERE tank_code = ? AND active = 1"
        " ORDER BY id DESC LIMIT 1",
        (validate_code(tank_code, "tank code"),),
    )
    return _enrich_schedule(row) if row else None


def create_schedule(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    name: str,
    lights_on: str,
    lights_off: str,
    ramp_minutes: int = 30,
    peak_percent: float = 100.0,
    moonlight_percent: float = 0.0,
    seasonal: bool = False,
    activate: bool = True,
    effective_from: str | None = None,
    notes: str = "",
) -> Row:
    tank = tanks_mod.get_tank(store, tank_code)
    on_min = parse_time_minutes(lights_on, "lights_on")
    off_min = parse_time_minutes(lights_off, "lights_off")
    if on_min == off_min:
        raise ValidationError("lights_on and lights_off must differ")
    photo = photoperiod_hours(on_min, off_min)
    if photo < 1.0 or photo > 20.0:
        raise ValidationError(
            f"photoperiod {photo:g}h is outside the sane 1-20h band",
            code="photoperiod_out_of_band",
        )
    ramp_minutes = validate_int(ramp_minutes, "ramp_minutes", minimum=0, maximum=240)
    if ramp_minutes * 2 > photo * 60:
        raise ValidationError("ramp_minutes cannot exceed half the photoperiod")
    peak_percent = validate_float(peak_percent, "peak_percent", minimum=0.0)
    if peak_percent <= 0 or peak_percent > 100:
        raise ValidationError("peak_percent must be in (0, 100]")
    moonlight_percent = validate_float(
        moonlight_percent, "moonlight_percent", minimum=0.0, maximum=100.0
    )
    if moonlight_percent >= peak_percent:
        raise ValidationError("moonlight_percent must be below peak_percent")
    effective = _date_or_today(effective_from, "effective_from")
    now = now_iso()
    with store.mutate(actor) as conn:
        if activate:
            conn.execute(
                "UPDATE light_schedules SET active = 0, updated_at = ?"
                " WHERE tank_code = ? AND active = 1",
                (now, tank["code"]),
            )
        cur = conn.execute(
            "INSERT INTO light_schedules (tank_code, name, lights_on_minutes,"
            " lights_off_minutes, ramp_minutes, peak_percent,"
            " moonlight_percent, seasonal, active, effective_from, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                validate_text(name, "name"),
                on_min,
                off_min,
                ramp_minutes,
                peak_percent,
                moonlight_percent,
                1 if seasonal else 0,
                1 if activate else 0,
                effective,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        schedule_id = int(cur.lastrowid or 0)
        store.audit(
            conn, actor, "create", "light_schedule", str(schedule_id), tank["code"]
        )
    return get_schedule(store, schedule_id)


def list_schedules(
    store: Store, *, tank_code: str | None = None, active_only: bool = False
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if active_only:
        clauses.append("active = 1")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM light_schedules {where} ORDER BY tank_code, id",  # noqa: S608
        tuple(params),
    )
    return [_enrich_schedule(r) for r in rows]


def set_schedule_active(
    store: Store, actor: str, schedule_id: int, *, active: bool
) -> Row:
    schedule = get_schedule(store, schedule_id)
    if bool(schedule["active"]) == active:
        raise ConflictError(
            f"schedule {schedule_id} is already "
            f"{'active' if active else 'inactive'}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        if active:
            conn.execute(
                "UPDATE light_schedules SET active = 0, updated_at = ?"
                " WHERE tank_code = ? AND active = 1",
                (now_iso(), schedule["tank_code"]),
            )
        conn.execute(
            "UPDATE light_schedules SET active = ?, updated_at = ? WHERE id = ?",
            (1 if active else 0, now_iso(), schedule_id),
        )
        store.audit(
            conn,
            actor,
            "activate" if active else "deactivate",
            "light_schedule",
            str(schedule_id),
            schedule["tank_code"],
        )
    return get_schedule(store, schedule_id)


# -- readings and species needs ---------------------------------------------


def record_reading(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    par: float,
    fixture_code: str | None = None,
    depth_cm: float = 0.0,
    position: str = "",
    on: str | None = None,
    notes: str = "",
) -> Row:
    tank = tanks_mod.get_tank(store, tank_code)
    par = validate_float(par, "par", minimum=0.0, maximum=3000.0)
    depth_cm = validate_float(depth_cm, "depth_cm", minimum=0.0, maximum=2000.0)
    fixture = None
    if fixture_code is not None:
        fixture = get_fixture(store, fixture_code)
        if fixture["tank_code"] != tank["code"]:
            raise ConflictError(
                f"fixture {fixture['code']} is on tank "
                f"{fixture['tank_code']}, not {tank['code']}",
                code="fixture_tank_mismatch",
            )
    measured_on = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO light_readings (tank_code, fixture_code, measured_on,"
            " par, depth_cm, position, measured_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                fixture["code"] if fixture else None,
                measured_on,
                par,
                depth_cm,
                optional_text(position, "position", max_len=100),
                actor,
                optional_text(notes, "notes"),
                now_iso(),
            ),
        )
        reading_id = int(cur.lastrowid or 0)
        store.audit(
            conn, actor, "record", "light_reading", str(reading_id), tank["code"]
        )
    row = store.one("SELECT * FROM light_readings WHERE id = ?", (reading_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["par_at_surface_estimate"] = round(
        par
        / max(
            par_at_depth(1.0, depth_cm, tank["salinity_class"]),
            0.001,
        ),
        1,
    )
    return row


def list_readings(
    store: Store,
    *,
    tank_code: str | None = None,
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
    if date_from is not None:
        clauses.append("measured_on >= ?")
        params.append(parse_date(date_from, "date_from"))
    if date_to is not None:
        clauses.append("measured_on <= ?")
        params.append(parse_date(date_to, "date_to"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    return store.all(
        f"SELECT * FROM light_readings {where}"  # noqa: S608
        " ORDER BY measured_on DESC, id DESC LIMIT ?",
        tuple(params),
    )


def set_species_need(
    store: Store,
    actor: str,
    *,
    species_code: str,
    par_min: float,
    par_max: float,
    photoperiod_min_hours: float,
    photoperiod_max_hours: float,
    notes: str = "",
) -> Row:
    sp = species_mod.get_species(store, species_code)
    par_min = validate_float(par_min, "par_min", minimum=0.0, maximum=3000.0)
    par_max = validate_float(par_max, "par_max", minimum=0.0, maximum=3000.0)
    validate_range(par_min, par_max, "par", allow_equal=True)
    photo_min = validate_float(
        photoperiod_min_hours, "photoperiod_min_hours", minimum=0.0, maximum=24.0
    )
    photo_max = validate_float(
        photoperiod_max_hours, "photoperiod_max_hours", minimum=0.0, maximum=24.0
    )
    validate_range(photo_min, photo_max, "photoperiod", allow_equal=True)
    now = now_iso()
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO species_light_needs (species_code, par_min, par_max,"
            " photoperiod_min_hours, photoperiod_max_hours, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (species_code) DO UPDATE SET par_min = excluded.par_min,"
            " par_max = excluded.par_max,"
            " photoperiod_min_hours = excluded.photoperiod_min_hours,"
            " photoperiod_max_hours = excluded.photoperiod_max_hours,"
            " notes = excluded.notes, updated_at = excluded.updated_at",
            (
                sp["code"],
                par_min,
                par_max,
                photo_min,
                photo_max,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "set-need", "species_light_need", sp["code"])
    return get_species_need(store, sp["code"])


def get_species_need(store: Store, species_code: str) -> Row:
    code = validate_code(species_code, "species code")
    row = store.one("SELECT * FROM species_light_needs WHERE species_code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"species {code} has no light need recorded",
            code="light_need_not_found",
        )
    return row


def list_species_needs(store: Store) -> list[Row]:
    return store.all(
        "SELECT n.*, s.common_name FROM species_light_needs n"
        " JOIN species s ON s.code = n.species_code ORDER BY n.species_code"
    )


# -- audit and report ---------------------------------------------------------


def tank_light_audit(
    store: Store, tank_code: str, *, depth_cm: float = 50.0, on: str | None = None
) -> Row:
    """Estimate delivered light and check resident species against it."""
    tank = tanks_mod.get_tank(store, tank_code)
    depth_cm = validate_float(depth_cm, "depth_cm", minimum=0.0, maximum=2000.0)
    audit_on = _date_or_today(on, "on")
    fixtures = list_fixtures(store, tank_code=tank["code"])
    active = [f for f in fixtures if f["status"] == "active"]
    schedule = active_schedule(store, tank["code"])
    surface_par = round(sum(f["effective_par"] for f in active), 1)
    depth_par = round(par_at_depth(surface_par, depth_cm, tank["salinity_class"]), 1)
    warnings: list[str] = []
    if not active:
        warnings.append("no active light fixtures on this tank")
    for fixture in active:
        if fixture["lamp_state"] == "overdue":
            warnings.append(f"lamp {fixture['code']} is past rated life")
        elif fixture["lamp_state"] == "due-soon":
            warnings.append(f"lamp {fixture['code']} is due for replacement soon")
    failed = [f["code"] for f in fixtures if f["status"] == "failed"]
    if failed:
        warnings.append(f"failed fixtures: {', '.join(failed)}")
    photo = schedule["photoperiod_hours"] if schedule else 0.0
    effective = schedule["effective_peak_hours"] if schedule else 0.0
    if schedule is None:
        warnings.append("no active light schedule on this tank")
    elif schedule["seasonal"]:
        photo = seasonal_photoperiod(photo, audit_on)
        effective = round(
            effective_peak_hours(
                photo, schedule["ramp_minutes"], schedule["peak_percent"]
            ),
            2,
        )
    residents = store.all(
        "SELECT DISTINCT s.code, s.common_name FROM specimens sp"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE sp.tank_code = ? AND sp.status IN ('resident', 'quarantine')"
        " ORDER BY s.code",
        (tank["code"],),
    )
    species_checks: list[Row] = []
    for resident in residents:
        need = store.one(
            "SELECT * FROM species_light_needs WHERE species_code = ?",
            (resident["code"],),
        )
        if need is None:
            species_checks.append(
                {
                    "species_code": resident["code"],
                    "common_name": resident["common_name"],
                    "status": "unknown",
                    "detail": "no light need recorded",
                }
            )
            continue
        problems: list[str] = []
        if depth_par < need["par_min"]:
            problems.append(f"PAR {depth_par:g} below minimum {need['par_min']:g}")
        if depth_par > need["par_max"]:
            problems.append(f"PAR {depth_par:g} above maximum {need['par_max']:g}")
        if schedule is not None:
            if photo < need["photoperiod_min_hours"]:
                problems.append(
                    f"photoperiod {photo:g}h below minimum "
                    f"{need['photoperiod_min_hours']:g}h"
                )
            if photo > need["photoperiod_max_hours"]:
                problems.append(
                    f"photoperiod {photo:g}h above maximum "
                    f"{need['photoperiod_max_hours']:g}h"
                )
        species_checks.append(
            {
                "species_code": resident["code"],
                "common_name": resident["common_name"],
                "status": "problem" if problems else "ok",
                "detail": "; ".join(problems) if problems else "within band",
            }
        )
        warnings.extend(f"{resident['code']}: {problem}" for problem in problems)
    latest = store.one(
        "SELECT * FROM light_readings WHERE tank_code = ?"
        " ORDER BY measured_on DESC, id DESC LIMIT 1",
        (tank["code"],),
    )
    return {
        "tank_code": tank["code"],
        "audit_on": audit_on,
        "depth_cm": depth_cm,
        "active_fixtures": len(active),
        "total_wattage": round(sum(f["wattage"] for f in active), 1),
        "estimated_par_surface": surface_par,
        "estimated_par_at_depth": depth_par,
        "schedule_id": schedule["id"] if schedule else None,
        "photoperiod_hours": photo,
        "effective_peak_hours": effective,
        "daily_light_integral": round(daily_light_integral(depth_par, effective), 2),
        "latest_reading_par": latest["par"] if latest else None,
        "latest_reading_on": latest["measured_on"] if latest else None,
        "species_checks": species_checks,
        "warnings": warnings,
        "status": "warning" if warnings else "ok",
    }


def lighting_report(store: Store, *, as_of: str | None = None) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    fixtures = list_fixtures(store)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for fixture in fixtures:
        by_status[fixture["status"]] = by_status.get(fixture["status"], 0) + 1
        by_kind[fixture["kind"]] = by_kind.get(fixture["kind"], 0) + 1
    active = [f for f in fixtures if f["status"] == "active"]
    schedules = list_schedules(store, active_only=True)
    schedule_by_tank = {s["tank_code"]: s for s in schedules}
    # Estimated daily energy: wattage x effective peak hours, plus
    # moonlight draw approximated at its percent of wattage overnight.
    energy_kwh = 0.0
    for fixture in active:
        schedule = schedule_by_tank.get(fixture["tank_code"])
        if schedule is None:
            continue
        moon_hours = max(0.0, 24.0 - schedule["photoperiod_hours"])
        energy_kwh += (
            fixture["wattage"]
            * (
                schedule["effective_peak_hours"]
                + moon_hours * schedule["moonlight_percent"] / 100.0
            )
            / 1000.0
        )
    tanks = tanks_mod.list_tanks(store)
    lit_tanks = {f["tank_code"] for f in active}
    tanks_without_fixtures = [
        t["code"]
        for t in tanks
        if t["status"] == "active" and t["code"] not in lit_tanks
    ]
    tanks_without_schedule = [
        t["code"]
        for t in tanks
        if t["status"] == "active" and t["code"] not in schedule_by_tank
    ]
    replacements = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost"
        " FROM lamp_replacements"
    )
    assert replacements is not None  # noqa: S101 - aggregate always returns
    return {
        "as_of": as_of,
        "fixtures": len(fixtures),
        "fixtures_by_status": by_status,
        "fixtures_by_kind": by_kind,
        "active_wattage": round(sum(f["wattage"] for f in active), 1),
        "estimated_energy_kwh_per_day": round(energy_kwh, 2),
        "lamps_due": [f["code"] for f in active if f["lamp_state"] != "ok"],
        "lamps_overdue": [f["code"] for f in active if f["lamp_state"] == "overdue"],
        "active_schedules": len(schedules),
        "tanks_without_fixtures": tanks_without_fixtures,
        "tanks_without_schedule": tanks_without_schedule,
        "species_with_light_needs": store.scalar(
            "SELECT COUNT(*) FROM species_light_needs"
        ),
        "lamp_replacements": replacements["n"],
        "lamp_replacement_cost_cents": replacements["cost"],
    }
