"""Acoustics: underwater noise budgets, sensors and exceedances.

Pumps, chillers, skimmers and visitor crowds make a tank loud, and
sound is a welfare input for fish and invertebrates just as chemistry
is. This module treats noise as a budgeted quantity:

* Each species may carry an acoustic profile: a sensitivity class and
  the loudest sustained (RMS) and peak levels it should live with, in
  dB re 1 uPa. The sensitivity class caps the numbers, so a very-high
  sensitivity species cannot be profiled with a loud budget by typo.
* A tank's noise budget is derived, never typed in: it is the minimum
  RMS and peak across the profiles of the species actually resident
  in the tank, and the limiting species are named. Residents without
  a profile are counted and reported, and a tank with no profiled
  residents falls back to a documented default budget.
* Hydrophones (and accelerometers / air microphones) sit in tanks on
  a check interval with a calibration due date. Readings are
  attributed to a keeper, chronological per sensor, and snapshot the
  budget they were judged against, so a later change of residents
  never rewrites history.
* A non-compliant reading opens an exceedance for the sensor (or
  extends the unresolved one, tracking the worst levels). Ten dB over
  the RMS budget -- a tenfold intensity increase -- or fifteen over
  the peak budget is critical. Mitigation actions (isolation mounts,
  pump service, barriers, schedule changes) are owned and dated; a
  critical exceedance cannot resolve without a completed mitigation,
  and no exceedance resolves without a later compliant reading
  proving the tank actually got quieter.
* Tanks holding residents with no active sensor are unmonitored and
  surface in the due list next to overdue checks and calibrations.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers
from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

SENSITIVITIES = ("low", "moderate", "high", "very-high")
# Loudest sustained level each sensitivity class may be profiled with.
SENSITIVITY_RMS_CAPS: dict[str, float] = {
    "very-high": 115.0,
    "high": 125.0,
    "moderate": 135.0,
    "low": 145.0,
}
# Peak headroom allowed above the class RMS cap.
PEAK_HEADROOM_DB = 35.0
# Budget for a tank with no profiled residents.
DEFAULT_BUDGET_RMS_DB = 130.0
DEFAULT_BUDGET_PEAK_DB = 160.0
SENSOR_KINDS = ("hydrophone", "accelerometer", "air-microphone")
SENSOR_STATUSES = ("active", "maintenance", "decommissioned")
SENSOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "decommissioned"),
    "maintenance": ("active", "decommissioned"),
    "decommissioned": (),
}
DOMINANT_SOURCES = (
    "pump",
    "filter",
    "chiller",
    "visitor",
    "construction",
    "feeding",
    "other",
    "unknown",
)
EXCEEDANCE_STATUSES = ("open", "acknowledged", "resolved")
MITIGATION_KINDS = (
    "isolation-mount",
    "pump-service",
    "barrier",
    "schedule-change",
    "equipment-replace",
    "other",
)
# Over-budget margins that turn a warning into a critical exceedance.
CRITICAL_RMS_OVER_DB = 10.0
CRITICAL_PEAK_OVER_DB = 15.0


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


# -- species profiles -----------------------------------------------------------


def set_profile(
    store: Store,
    actor: str,
    *,
    species_code: str,
    sensitivity: str,
    max_rms_db: float,
    max_peak_db: float,
    notes: str = "",
) -> Row:
    """Create or replace a species' acoustic profile."""
    species_row = species_mod.get_species(store, species_code)
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    max_rms_db = validate_float(max_rms_db, "max_rms_db", minimum=70.0, maximum=170.0)
    max_peak_db = validate_float(
        max_peak_db, "max_peak_db", minimum=80.0, maximum=200.0
    )
    if max_peak_db < max_rms_db:
        raise ValidationError(
            "max_peak_db must be at least max_rms_db",
            code="invalid_range",
        )
    cap = SENSITIVITY_RMS_CAPS[sensitivity]
    if max_rms_db > cap:
        raise ValidationError(
            f"a {sensitivity} sensitivity species may not be profiled"
            f" above {cap:g} dB RMS; got {max_rms_db:g}",
            code="sensitivity_cap",
        )
    if max_peak_db > cap + PEAK_HEADROOM_DB:
        raise ValidationError(
            f"a {sensitivity} sensitivity species may not be profiled"
            f" above {cap + PEAK_HEADROOM_DB:g} dB peak;"
            f" got {max_peak_db:g}",
            code="sensitivity_cap",
        )
    notes = optional_text(notes, "notes")
    existing = store.one(
        "SELECT species_code FROM species_acoustic_profiles" " WHERE species_code = ?",
        (species_row["code"],),
    )
    with store.mutate(actor) as conn:
        if existing is None:
            conn.execute(
                "INSERT INTO species_acoustic_profiles (species_code,"
                " sensitivity, max_rms_db, max_peak_db, notes,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    species_row["code"],
                    sensitivity,
                    max_rms_db,
                    max_peak_db,
                    notes,
                    now_iso(),
                    now_iso(),
                ),
            )
            action = "acoustic_profile.create"
        else:
            conn.execute(
                "UPDATE species_acoustic_profiles SET sensitivity = ?,"
                " max_rms_db = ?, max_peak_db = ?, notes = ?,"
                " updated_at = ? WHERE species_code = ?",
                (
                    sensitivity,
                    max_rms_db,
                    max_peak_db,
                    notes,
                    now_iso(),
                    species_row["code"],
                ),
            )
            action = "acoustic_profile.update"
        store.audit(
            conn,
            actor,
            action,
            "species_acoustic_profile",
            str(species_row["code"]),
            f"{sensitivity} rms<={max_rms_db:g} peak<={max_peak_db:g}",
        )
    return get_profile(store, str(species_row["code"]))


def get_profile(store: Store, species_code: str) -> Row:
    species_row = species_mod.get_species(store, species_code)
    row = store.one(
        "SELECT p.*, s.common_name FROM species_acoustic_profiles p"
        " JOIN species s ON s.code = p.species_code"
        " WHERE p.species_code = ?",
        (species_row["code"],),
    )
    if row is None:
        raise NotFoundError(
            f"species {species_row['code']} has no acoustic profile",
            code="acoustic_profile_not_found",
        )
    return row


def list_profiles(store: Store, *, sensitivity: str | None = None) -> list[Row]:
    sql = (
        "SELECT p.*, s.common_name FROM species_acoustic_profiles p"
        " JOIN species s ON s.code = p.species_code"
    )
    params: tuple[object, ...] = ()
    if sensitivity is not None:
        sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
        sql += " WHERE p.sensitivity = ?"
        params = (sensitivity,)
    sql += " ORDER BY p.max_rms_db, p.species_code"
    return store.all(sql, params)


def unprofiled_species(store: Store) -> list[Row]:
    """Resident species with no acoustic profile (budget blind spots)."""
    return store.all(
        "SELECT s.code AS species_code, s.common_name,"
        " COUNT(DISTINCT sp.tank_code) AS tanks,"
        " SUM(sp.quantity) AS animals"
        " FROM specimens sp JOIN species s ON s.code = sp.species_code"
        " LEFT JOIN species_acoustic_profiles p"
        "   ON p.species_code = s.code"
        " WHERE sp.status = 'resident' AND p.species_code IS NULL"
        " GROUP BY s.code, s.common_name ORDER BY s.code"
    )


# -- tank budget ------------------------------------------------------------------


def tank_budget(store: Store, tank_code: str) -> Row:
    """Derive a tank's noise budget from its resident species."""
    tank = tanks_mod.get_tank(store, tank_code)
    residents = store.all(
        "SELECT DISTINCT sp.species_code, p.sensitivity,"
        " p.max_rms_db, p.max_peak_db"
        " FROM specimens sp"
        " LEFT JOIN species_acoustic_profiles p"
        "   ON p.species_code = sp.species_code"
        " WHERE sp.tank_code = ? AND sp.status = 'resident'"
        " ORDER BY sp.species_code",
        (tank["code"],),
    )
    profiled = [r for r in residents if r["max_rms_db"] is not None]
    unprofiled = [r["species_code"] for r in residents if r not in profiled]
    if profiled:
        budget_rms = min(float(r["max_rms_db"]) for r in profiled)
        budget_peak = min(float(r["max_peak_db"]) for r in profiled)
        basis = "residents"
    else:
        budget_rms = DEFAULT_BUDGET_RMS_DB
        budget_peak = DEFAULT_BUDGET_PEAK_DB
        basis = "default"
    limiting = [
        r["species_code"]
        for r in profiled
        if float(r["max_rms_db"]) == budget_rms
        or float(r["max_peak_db"]) == budget_peak
    ]
    return {
        "tank_code": tank["code"],
        "budget_rms_db": budget_rms,
        "budget_peak_db": budget_peak,
        "basis": basis,
        "resident_species": len(residents),
        "profiled_species": len(profiled),
        "unprofiled_species": unprofiled,
        "limiting_species": limiting,
    }


# -- sensors ------------------------------------------------------------------------


def _sensor_row(store: Store, code: str) -> Row:
    code = validate_code(code, "sensor code")
    row = store.one("SELECT * FROM acoustic_sensors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"acoustic sensor {code} does not exist",
            code="acoustic_sensor_not_found",
        )
    return row


def _enrich_sensor(store: Store, sensor: Row, as_of: str) -> Row:
    latest = store.one(
        "SELECT * FROM acoustic_readings WHERE sensor_code = ?"
        " ORDER BY read_on DESC, read_minutes DESC, id DESC LIMIT 1",
        (sensor["code"],),
    )
    sensor["last_reading_on"] = latest["read_on"] if latest else None
    sensor["last_rms_db"] = latest["rms_db"] if latest else None
    sensor["last_peak_db"] = latest["peak_db"] if latest else None
    sensor["last_compliant"] = bool(latest["compliant"]) if latest else None
    last_check = str(latest["read_on"]) if latest else str(sensor["installed_on"])
    sensor["check_due_on"] = add_days(last_check, int(sensor["check_interval_days"]))
    sensor["check_overdue"] = bool(
        sensor["status"] == "active" and sensor["check_due_on"] < as_of
    )
    sensor["calibration_overdue"] = bool(
        sensor["status"] != "decommissioned"
        and str(sensor["next_calibration_due_on"]) < as_of
    )
    sensor["open_exceedances"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM acoustic_exceedances"
            " WHERE sensor_code = ? AND status != 'resolved'",
            (sensor["code"],),
        )
        or 0
    )
    return sensor


def create_sensor(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    name: str,
    kind: str = "hydrophone",
    position: str = "",
    check_interval_days: int = 7,
    calibration_interval_days: int = 365,
    installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "sensor code")
    tank = tanks_mod.get_tank(store, tank_code)
    name = validate_text(name, "name")
    kind = validate_choice(kind, SENSOR_KINDS, "kind")
    position = optional_text(position, "position", max_len=200)
    check_interval_days = validate_int(
        check_interval_days, "check_interval_days", minimum=1, maximum=365
    )
    calibration_interval_days = validate_int(
        calibration_interval_days,
        "calibration_interval_days",
        minimum=30,
        maximum=1825,
    )
    installed = date_or_today(installed_on, "installed_on")
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM acoustic_sensors WHERE code = ?", (code,)):
        raise ConflictError(
            f"acoustic sensor {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO acoustic_sensors (code, tank_code, name, kind,"
            " position, check_interval_days, calibration_interval_days,"
            " installed_on, next_calibration_due_on, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                name,
                kind,
                position,
                check_interval_days,
                calibration_interval_days,
                installed,
                add_days(installed, calibration_interval_days),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "acoustic_sensor.create",
            "acoustic_sensor",
            code,
            f"{kind} in {tank['code']}",
        )
    return get_sensor(store, code, as_of=installed)


def get_sensor(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_sensor(store, _sensor_row(store, code), day)


def list_sensors(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        tank = tanks_mod.get_tank(store, tank_code)
        clauses.append("tank_code = ?")
        params.append(tank["code"])
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SENSOR_STATUSES, "status"))
    sql = "SELECT * FROM acoustic_sensors"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tank_code, code"
    return [_enrich_sensor(store, row, day) for row in store.all(sql, tuple(params))]


def set_sensor_status(
    store: Store,
    actor: str,
    code: str,
    new_status: str,
    *,
    reason: str = "",
) -> Row:
    sensor = _sensor_row(store, code)
    new_status = validate_choice(new_status, SENSOR_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=200)
    current = str(sensor["status"])
    if new_status == current:
        raise ConflictError(
            f"sensor {sensor['code']} is already {current}",
            code="invalid_transition",
        )
    if new_status not in SENSOR_TRANSITIONS[current]:
        raise ConflictError(
            f"sensor cannot move {current} -> {new_status}",
            code="invalid_transition",
        )
    if new_status == "decommissioned":
        open_count = int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_exceedances"
                " WHERE sensor_code = ? AND status != 'resolved'",
                (sensor["code"],),
            )
            or 0
        )
        if open_count:
            raise ConflictError(
                f"sensor {sensor['code']} has {open_count} unresolved"
                " exceedance(s); resolve them before decommissioning",
                code="open_exceedance",
            )
        if not reason:
            raise ValidationError(
                "decommissioning a sensor requires a reason",
                code="reason_required",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_sensors SET status = ?, status_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (new_status, reason, now_iso(), sensor["code"]),
        )
        store.audit(
            conn,
            actor,
            "acoustic_sensor.status",
            "acoustic_sensor",
            str(sensor["code"]),
            f"{current} -> {new_status} {reason}",
        )
    return get_sensor(store, str(sensor["code"]))


def record_calibration(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    calibrated_on: str | None = None,
    notes: str = "",
) -> Row:
    sensor = _sensor_row(store, code)
    if sensor["status"] == "decommissioned":
        raise ConflictError(
            f"sensor {sensor['code']} is decommissioned",
            code="sensor_not_active",
        )
    keeper = _require_active_keeper(store, keeper_code, "calibrate sensors")
    day = date_or_today(calibrated_on, "calibrated_on")
    require_not_before(
        day, str(sensor["installed_on"]), "calibrated_on", "installed_on"
    )
    if sensor["last_calibrated_on"]:
        require_not_before(
            day,
            str(sensor["last_calibrated_on"]),
            "calibrated_on",
            "last_calibrated_on",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_sensors SET last_calibrated_on = ?,"
            " next_calibration_due_on = ?, updated_at = ? WHERE code = ?",
            (
                day,
                add_days(day, int(sensor["calibration_interval_days"])),
                now_iso(),
                sensor["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "acoustic_sensor.calibrate",
            "acoustic_sensor",
            str(sensor["code"]),
            f"by {keeper['code']} on {day} {notes}",
        )
    return get_sensor(store, str(sensor["code"]), as_of=day)


# -- readings and exceedances -----------------------------------------------------


def _severity(rms_db: float, peak_db: float, budget: Row) -> str:
    if (
        rms_db - float(budget["budget_rms_db"]) >= CRITICAL_RMS_OVER_DB
        or peak_db - float(budget["budget_peak_db"]) >= CRITICAL_PEAK_OVER_DB
    ):
        return "critical"
    return "warning"


def _open_or_extend_exceedance(
    conn: sqlite3.Connection,
    store: Store,
    sensor: Row,
    *,
    read_on: str,
    rms_db: float,
    peak_db: float,
    budget: Row,
) -> int:
    severity = _severity(rms_db, peak_db, budget)
    existing = store.one(
        "SELECT * FROM acoustic_exceedances WHERE sensor_code = ?"
        " AND status != 'resolved' ORDER BY id LIMIT 1",
        (sensor["code"],),
    )
    if existing is None:
        cursor = conn.execute(
            "INSERT INTO acoustic_exceedances (sensor_code, tank_code,"
            " severity, opened_on, last_reading_on, worst_rms_db,"
            " worst_peak_db, budget_rms_db, budget_peak_db, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sensor["code"],
                sensor["tank_code"],
                severity,
                read_on,
                read_on,
                rms_db,
                peak_db,
                budget["budget_rms_db"],
                budget["budget_peak_db"],
                now_iso(),
                now_iso(),
            ),
        )
        return int(require_row(cursor.lastrowid, "exceedance id"))
    new_severity = (
        "critical" if "critical" in (severity, existing["severity"]) else "warning"
    )
    conn.execute(
        "UPDATE acoustic_exceedances SET severity = ?,"
        " last_reading_on = ?, worst_rms_db = MAX(worst_rms_db, ?),"
        " worst_peak_db = MAX(worst_peak_db, ?),"
        " reading_count = reading_count + 1, updated_at = ?"
        " WHERE id = ?",
        (new_severity, read_on, rms_db, peak_db, now_iso(), existing["id"]),
    )
    return int(existing["id"])


def record_reading(
    store: Store,
    actor: str,
    *,
    sensor_code: str,
    keeper_code: str,
    rms_db: float,
    peak_db: float,
    read_on: str | None = None,
    read_time: str = "09:00",
    dominant_source: str = "unknown",
    equipment_code: str | None = None,
    notes: str = "",
) -> Row:
    sensor = _sensor_row(store, sensor_code)
    if sensor["status"] != "active":
        raise ConflictError(
            f"sensor {sensor['code']} is {sensor['status']} and cannot"
            " take readings",
            code="sensor_not_active",
        )
    keeper = _require_active_keeper(store, keeper_code, "record readings")
    rms_db = validate_float(rms_db, "rms_db", minimum=40.0, maximum=200.0)
    peak_db = validate_float(peak_db, "peak_db", minimum=40.0, maximum=220.0)
    if peak_db < rms_db:
        raise ValidationError("peak_db must be at least rms_db", code="invalid_range")
    day = date_or_today(read_on, "read_on")
    require_not_before(day, str(sensor["installed_on"]), "read_on", "installed_on")
    minutes = parse_time_minutes(read_time, "read_time")
    dominant_source = validate_choice(
        dominant_source, DOMINANT_SOURCES, "dominant_source"
    )
    notes = optional_text(notes, "notes")
    equipment_row: Row | None = None
    if equipment_code is not None:
        equipment_row = store.one(
            "SELECT * FROM equipment WHERE code = ?",
            (validate_code(equipment_code, "equipment code"),),
        )
        if equipment_row is None:
            raise NotFoundError(
                f"equipment {equipment_code} does not exist",
                code="equipment_not_found",
            )
        tank = tanks_mod.get_tank(store, str(sensor["tank_code"]))
        if equipment_row["tank_code"] not in (None, sensor["tank_code"]) or (
            equipment_row["tank_code"] is None
            and equipment_row["exhibit_code"] != tank["exhibit_code"]
        ):
            raise ConflictError(
                f"equipment {equipment_row['code']} does not serve tank"
                f" {sensor['tank_code']}, so it cannot be its noise"
                " source",
                code="equipment_not_in_tank",
            )
    latest = store.one(
        "SELECT read_on, read_minutes FROM acoustic_readings"
        " WHERE sensor_code = ?"
        " ORDER BY read_on DESC, read_minutes DESC, id DESC LIMIT 1",
        (sensor["code"],),
    )
    if latest and (day, minutes) < (
        str(latest["read_on"]),
        int(latest["read_minutes"]),
    ):
        raise ValidationError(
            f"reading at {day} {format_minutes(minutes)} predates the"
            f" sensor's last reading at {latest['read_on']}"
            f" {format_minutes(int(latest['read_minutes']))}",
            code="date_order",
        )
    budget = tank_budget(store, str(sensor["tank_code"]))
    compliant = rms_db <= float(budget["budget_rms_db"]) and peak_db <= float(
        budget["budget_peak_db"]
    )
    with store.mutate(actor) as conn:
        exceedance_id: int | None = None
        if not compliant:
            exceedance_id = _open_or_extend_exceedance(
                conn,
                store,
                sensor,
                read_on=day,
                rms_db=rms_db,
                peak_db=peak_db,
                budget=budget,
            )
        cursor = conn.execute(
            "INSERT INTO acoustic_readings (sensor_code, keeper_code,"
            " read_on, read_minutes, rms_db, peak_db, dominant_source,"
            " equipment_code, budget_rms_db, budget_peak_db, compliant,"
            " exceedance_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sensor["code"],
                keeper["code"],
                day,
                minutes,
                rms_db,
                peak_db,
                dominant_source,
                equipment_row["code"] if equipment_row else None,
                budget["budget_rms_db"],
                budget["budget_peak_db"],
                1 if compliant else 0,
                exceedance_id,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(require_row(cursor.lastrowid, "reading id"))
        store.audit(
            conn,
            actor,
            "acoustic_reading.record",
            "acoustic_sensor",
            str(sensor["code"]),
            f"rms {rms_db:g} peak {peak_db:g} budget"
            f" {budget['budget_rms_db']:g}/{budget['budget_peak_db']:g}"
            f" {'compliant' if compliant else 'EXCEEDANCE'}",
        )
    return get_reading(store, reading_id)


def get_reading(store: Store, reading_id: int) -> Row:
    row = store.one(
        "SELECT r.*, s.tank_code FROM acoustic_readings r"
        " JOIN acoustic_sensors s ON s.code = r.sensor_code"
        " WHERE r.id = ?",
        (validate_int(reading_id, "reading_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"acoustic reading {reading_id} does not exist",
            code="acoustic_reading_not_found",
        )
    row["read_time"] = format_minutes(int(row["read_minutes"]))
    row["compliant"] = bool(row["compliant"])
    return row


def list_readings(
    store: Store,
    *,
    sensor_code: str | None = None,
    tank_code: str | None = None,
    compliant: bool | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=500)
    clauses: list[str] = []
    params: list[object] = []
    if sensor_code is not None:
        sensor = _sensor_row(store, sensor_code)
        clauses.append("r.sensor_code = ?")
        params.append(sensor["code"])
    if tank_code is not None:
        tank = tanks_mod.get_tank(store, tank_code)
        clauses.append("s.tank_code = ?")
        params.append(tank["code"])
    if compliant is not None:
        clauses.append("r.compliant = ?")
        params.append(1 if compliant else 0)
    sql = (
        "SELECT r.*, s.tank_code FROM acoustic_readings r"
        " JOIN acoustic_sensors s ON s.code = r.sensor_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY r.read_on DESC, r.read_minutes DESC, r.id DESC"
    sql += " LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["read_time"] = format_minutes(int(row["read_minutes"]))
        row["compliant"] = bool(row["compliant"])
    return rows


def _exceedance_row(store: Store, exceedance_id: int) -> Row:
    row = store.one(
        "SELECT * FROM acoustic_exceedances WHERE id = ?",
        (validate_int(exceedance_id, "exceedance_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"acoustic exceedance {exceedance_id} does not exist",
            code="acoustic_exceedance_not_found",
        )
    return row


def _enrich_exceedance(store: Store, row: Row, as_of: str) -> Row:
    row["age_days"] = days_between(str(row["opened_on"]), as_of)
    row["rms_over_db"] = round(
        float(row["worst_rms_db"]) - float(row["budget_rms_db"]), 1
    )
    row["peak_over_db"] = round(
        float(row["worst_peak_db"]) - float(row["budget_peak_db"]), 1
    )
    counts = require_row(
        store.one(
            "SELECT SUM(status = 'open') AS open_actions,"
            " SUM(status = 'done') AS done_actions"
            " FROM acoustic_mitigations WHERE exceedance_id = ?",
            (row["id"],),
        ),
        "mitigation counts",
    )
    row["open_mitigations"] = int(counts["open_actions"] or 0)
    row["done_mitigations"] = int(counts["done_actions"] or 0)
    return row


def get_exceedance(
    store: Store, exceedance_id: int, *, as_of: str | None = None
) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_exceedance(store, _exceedance_row(store, exceedance_id), day)


def list_exceedances(
    store: Store,
    *,
    sensor_code: str | None = None,
    tank_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if sensor_code is not None:
        sensor = _sensor_row(store, sensor_code)
        clauses.append("sensor_code = ?")
        params.append(sensor["code"])
    if tank_code is not None:
        tank = tanks_mod.get_tank(store, tank_code)
        clauses.append("tank_code = ?")
        params.append(tank["code"])
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, EXCEEDANCE_STATUSES, "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, ("warning", "critical"), "severity"))
    sql = "SELECT * FROM acoustic_exceedances"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY (status = 'resolved'), severity DESC, opened_on, id"
    return [
        _enrich_exceedance(store, row, day) for row in store.all(sql, tuple(params))
    ]


def acknowledge_exceedance(
    store: Store,
    actor: str,
    exceedance_id: int,
    *,
    keeper_code: str,
    acknowledged_on: str | None = None,
) -> Row:
    exceedance = _exceedance_row(store, exceedance_id)
    if exceedance["status"] != "open":
        raise ConflictError(
            f"exceedance {exceedance_id} is {exceedance['status']}," " not open",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "acknowledge exceedances")
    day = date_or_today(acknowledged_on, "acknowledged_on")
    require_not_before(
        day, str(exceedance["opened_on"]), "acknowledged_on", "opened_on"
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_exceedances SET status = 'acknowledged',"
            " acknowledged_by = ?, acknowledged_on = ?, updated_at = ?"
            " WHERE id = ?",
            (keeper["code"], day, now_iso(), exceedance_id),
        )
        store.audit(
            conn,
            actor,
            "acoustic_exceedance.acknowledge",
            "acoustic_exceedance",
            str(exceedance_id),
            f"by {keeper['code']}",
        )
    return get_exceedance(store, exceedance_id, as_of=day)


def add_mitigation(
    store: Store,
    actor: str,
    exceedance_id: int,
    *,
    kind: str,
    description: str,
    owner_code: str,
    due_on: str,
    cost_cents: int | None = None,
    notes: str = "",
) -> Row:
    exceedance = _exceedance_row(store, exceedance_id)
    if exceedance["status"] == "resolved":
        raise ConflictError(
            f"exceedance {exceedance_id} is resolved; mitigations are" " closed",
            code="invalid_transition",
        )
    kind = validate_choice(kind, MITIGATION_KINDS, "kind")
    description = validate_text(description, "description", max_len=500)
    owner = _require_active_keeper(store, owner_code, "own mitigations")
    due = parse_date(due_on, "due_on")
    require_not_before(due, str(exceedance["opened_on"]), "due_on", "opened_on")
    if cost_cents is not None:
        cost_cents = validate_int(cost_cents, "cost_cents", minimum=0)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO acoustic_mitigations (exceedance_id, kind,"
            " description, owner_code, due_on, cost_cents, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                exceedance_id,
                kind,
                description,
                owner["code"],
                due,
                cost_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        mitigation_id = int(require_row(cursor.lastrowid, "mitigation id"))
        store.audit(
            conn,
            actor,
            "acoustic_mitigation.add",
            "acoustic_exceedance",
            str(exceedance_id),
            f"{kind}: {description}",
        )
    return get_mitigation(store, mitigation_id)


def get_mitigation(
    store: Store, mitigation_id: int, *, as_of: str | None = None
) -> Row:
    day = date_or_today(as_of, "as_of")
    row = store.one(
        "SELECT m.*, e.sensor_code, e.tank_code"
        " FROM acoustic_mitigations m"
        " JOIN acoustic_exceedances e ON e.id = m.exceedance_id"
        " WHERE m.id = ?",
        (validate_int(mitigation_id, "mitigation_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"acoustic mitigation {mitigation_id} does not exist",
            code="acoustic_mitigation_not_found",
        )
    row["overdue"] = bool(row["status"] == "open" and row["due_on"] < day)
    return row


def list_mitigations(
    store: Store,
    *,
    exceedance_id: int | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if exceedance_id is not None:
        _exceedance_row(store, exceedance_id)
        clauses.append("m.exceedance_id = ?")
        params.append(exceedance_id)
    if status is not None:
        clauses.append("m.status = ?")
        params.append(validate_choice(status, ("open", "done", "cancelled"), "status"))
    sql = (
        "SELECT m.*, e.sensor_code, e.tank_code"
        " FROM acoustic_mitigations m"
        " JOIN acoustic_exceedances e ON e.id = m.exceedance_id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY (m.status != 'open'), m.due_on, m.id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["overdue"] = bool(row["status"] == "open" and row["due_on"] < day)
    return rows


def complete_mitigation(
    store: Store,
    actor: str,
    mitigation_id: int,
    *,
    keeper_code: str,
    completed_on: str | None = None,
    cost_cents: int | None = None,
    notes: str = "",
) -> Row:
    mitigation = get_mitigation(store, mitigation_id)
    if mitigation["status"] != "open":
        raise ConflictError(
            f"mitigation {mitigation_id} is {mitigation['status']}," " not open",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "complete mitigations")
    day = date_or_today(completed_on, "completed_on")
    exceedance = _exceedance_row(store, int(mitigation["exceedance_id"]))
    require_not_before(day, str(exceedance["opened_on"]), "completed_on", "opened_on")
    if cost_cents is not None:
        cost_cents = validate_int(cost_cents, "cost_cents", minimum=0)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_mitigations SET status = 'done',"
            " completed_by = ?, completed_on = ?,"
            " cost_cents = COALESCE(?, cost_cents),"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (
                keeper["code"],
                day,
                cost_cents,
                notes,
                notes,
                now_iso(),
                mitigation_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "acoustic_mitigation.complete",
            "acoustic_exceedance",
            str(mitigation["exceedance_id"]),
            f"mitigation {mitigation_id} by {keeper['code']}",
        )
    return get_mitigation(store, mitigation_id, as_of=day)


def cancel_mitigation(
    store: Store, actor: str, mitigation_id: int, *, reason: str
) -> Row:
    mitigation = get_mitigation(store, mitigation_id)
    if mitigation["status"] != "open":
        raise ConflictError(
            f"mitigation {mitigation_id} is {mitigation['status']}," " not open",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=500)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_mitigations SET status = 'cancelled',"
            " notes = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), mitigation_id),
        )
        store.audit(
            conn,
            actor,
            "acoustic_mitigation.cancel",
            "acoustic_exceedance",
            str(mitigation["exceedance_id"]),
            f"mitigation {mitigation_id}: {reason}",
        )
    return get_mitigation(store, mitigation_id)


def resolve_exceedance(
    store: Store,
    actor: str,
    exceedance_id: int,
    *,
    keeper_code: str,
    mitigation: str,
    resolved_on: str | None = None,
) -> Row:
    exceedance = _exceedance_row(store, exceedance_id)
    if exceedance["status"] == "resolved":
        raise ConflictError(
            f"exceedance {exceedance_id} is already resolved",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "resolve exceedances")
    mitigation = validate_text(mitigation, "mitigation", max_len=500)
    day = date_or_today(resolved_on, "resolved_on")
    require_not_before(
        day,
        str(exceedance["last_reading_on"]),
        "resolved_on",
        "last_reading_on",
    )
    if exceedance["severity"] == "critical":
        done = int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_mitigations"
                " WHERE exceedance_id = ? AND status = 'done'",
                (exceedance_id,),
            )
            or 0
        )
        if not done:
            raise ConflictError(
                "a critical exceedance needs at least one completed"
                " mitigation action before it can resolve",
                code="mitigation_required",
            )
    # The tank must have proved quieter: a compliant reading after the
    # last non-compliant one on this sensor.
    last_bad = store.one(
        "SELECT read_on, read_minutes FROM acoustic_readings"
        " WHERE exceedance_id = ?"
        " ORDER BY read_on DESC, read_minutes DESC, id DESC LIMIT 1",
        (exceedance_id,),
    )
    proof = None
    if last_bad is not None:
        proof = store.one(
            "SELECT id FROM acoustic_readings WHERE sensor_code = ?"
            " AND compliant = 1 AND (read_on > ?"
            " OR (read_on = ? AND read_minutes > ?))"
            " ORDER BY read_on, read_minutes, id LIMIT 1",
            (
                exceedance["sensor_code"],
                last_bad["read_on"],
                last_bad["read_on"],
                last_bad["read_minutes"],
            ),
        )
    if proof is None:
        raise ConflictError(
            "no compliant reading after the last exceedance reading;"
            " measure the tank quiet again before resolving",
            code="recovery_unproven",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE acoustic_exceedances SET status = 'resolved',"
            " resolved_by = ?, resolved_on = ?, mitigation = ?,"
            " updated_at = ? WHERE id = ?",
            (keeper["code"], day, mitigation, now_iso(), exceedance_id),
        )
        store.audit(
            conn,
            actor,
            "acoustic_exceedance.resolve",
            "acoustic_exceedance",
            str(exceedance_id),
            f"by {keeper['code']}: {mitigation}",
        )
    return get_exceedance(store, exceedance_id, as_of=day)


# -- due list and report ------------------------------------------------------------


def due_checks(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Overdue sensor checks/calibrations and unmonitored tanks."""
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []
    for sensor in list_sensors(store, as_of=day):
        reasons = []
        if sensor["check_overdue"]:
            reasons.append(f"check overdue since {sensor['check_due_on']}")
        if sensor["calibration_overdue"]:
            reasons.append(
                "calibration overdue since" f" {sensor['next_calibration_due_on']}"
            )
        if reasons:
            rows.append(
                {
                    "code": sensor["code"],
                    "tank_code": sensor["tank_code"],
                    "kind": sensor["kind"],
                    "last_reading_on": sensor["last_reading_on"],
                    "check_due_on": sensor["check_due_on"],
                    "calibration_due_on": sensor["next_calibration_due_on"],
                    "reason": "; ".join(reasons),
                }
            )
    unmonitored = store.all(
        "SELECT t.code AS tank_code, COUNT(DISTINCT sp.species_code)"
        " AS resident_species, SUM(sp.quantity) AS animals"
        " FROM tanks t JOIN specimens sp ON sp.tank_code = t.code"
        " AND sp.status = 'resident'"
        " WHERE NOT EXISTS (SELECT 1 FROM acoustic_sensors s"
        "   WHERE s.tank_code = t.code AND s.status = 'active')"
        " GROUP BY t.code ORDER BY t.code"
    )
    for tank in unmonitored:
        rows.append(
            {
                "code": tank["tank_code"],
                "tank_code": tank["tank_code"],
                "kind": "unmonitored-tank",
                "last_reading_on": None,
                "check_due_on": None,
                "calibration_due_on": None,
                "reason": (
                    f"{tank['animals']} resident animal(s) of"
                    f" {tank['resident_species']} species with no"
                    " active acoustic sensor"
                ),
            }
        )
    return rows


def acoustic_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    since = add_days(day, -days + 1)
    tanks = store.all(
        "SELECT t.code AS tank_code,"
        " COUNT(r.id) AS readings,"
        " SUM(r.compliant) AS compliant_readings,"
        " AVG(r.rms_db) AS avg_rms_db, MAX(r.rms_db) AS max_rms_db,"
        " MAX(r.peak_db) AS max_peak_db"
        " FROM tanks t"
        " LEFT JOIN acoustic_sensors s ON s.tank_code = t.code"
        " LEFT JOIN acoustic_readings r ON r.sensor_code = s.code"
        "   AND r.read_on BETWEEN ? AND ?"
        " GROUP BY t.code ORDER BY t.code",
        (since, day),
    )
    tank_rows: list[Row] = []
    for tank in tanks:
        budget = tank_budget(store, str(tank["tank_code"]))
        readings = int(tank["readings"] or 0)
        compliant = int(tank["compliant_readings"] or 0)
        open_exceedances = int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_exceedances"
                " WHERE tank_code = ? AND status != 'resolved'",
                (tank["tank_code"],),
            )
            or 0
        )
        tank_rows.append(
            {
                "tank_code": tank["tank_code"],
                "budget_rms_db": budget["budget_rms_db"],
                "budget_peak_db": budget["budget_peak_db"],
                "budget_basis": budget["basis"],
                "limiting_species": budget["limiting_species"],
                "unprofiled_species": budget["unprofiled_species"],
                "readings": readings,
                "compliant_percent": percent(compliant, readings),
                "avg_rms_db": (
                    round(float(tank["avg_rms_db"]), 1)
                    if tank["avg_rms_db"] is not None
                    else None
                ),
                "max_rms_db": tank["max_rms_db"],
                "max_peak_db": tank["max_peak_db"],
                "open_exceedances": open_exceedances,
            }
        )
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS readings, SUM(compliant) AS compliant"
            " FROM acoustic_readings WHERE read_on BETWEEN ? AND ?",
            (since, day),
        ),
        "acoustic totals",
    )
    sources = store.all(
        "SELECT dominant_source, COUNT(*) AS readings"
        " FROM acoustic_readings WHERE compliant = 0"
        " AND read_on BETWEEN ? AND ?"
        " GROUP BY dominant_source ORDER BY readings DESC, dominant_source",
        (since, day),
    )
    return {
        "as_of": day,
        "days": days,
        "since": since,
        "sensors": int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_sensors" " WHERE status = 'active'"
            )
            or 0
        ),
        "readings": int(totals["readings"] or 0),
        "compliant_percent": percent(
            int(totals["compliant"] or 0), int(totals["readings"] or 0)
        ),
        "open_exceedances": int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_exceedances"
                " WHERE status != 'resolved'"
            )
            or 0
        ),
        "critical_exceedances": int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_exceedances"
                " WHERE status != 'resolved' AND severity = 'critical'"
            )
            or 0
        ),
        "overdue_mitigations": int(
            store.scalar(
                "SELECT COUNT(*) FROM acoustic_mitigations"
                " WHERE status = 'open' AND due_on < ?",
                (day,),
            )
            or 0
        ),
        "mitigation_cost_cents": int(
            store.scalar(
                "SELECT COALESCE(SUM(cost_cents), 0)"
                " FROM acoustic_mitigations WHERE status = 'done'"
            )
            or 0
        ),
        "exceedance_sources": sources,
        "unprofiled_species": unprofiled_species(store),
        "tanks": tank_rows,
    }
