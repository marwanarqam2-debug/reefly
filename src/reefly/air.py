"""Air and ventilation: zones, air-handling units and indoor climate.

A public aquarium is a humid building wrapped around cold glass.
Warm wet air that meets a chilled tank condenses on it, corrodes
steel, feeds mould and fogs the viewing panels, so indoor climate
is managed with the same seriousness as the water:

* Each air zone (gallery, quarantine room, life-support plant room)
  carries temperature, relative-humidity, CO2 and ammonia bands.
  Readings are scored against those bands and out-of-band values
  raise alerts with a severity, exactly like water tests.
* Dew point and absolute humidity are computed from temperature and
  relative humidity (Magnus formula) and frozen onto the reading.
  The dew point is then compared with the coldest tank water in the
  zone's exhibit: air whose dew point reaches the glass temperature
  will condense on it, so that comparison raises its own alert
  before visitors see fogged panels.
* Air-handling units deliver a rated airflow; a zone audit compares
  the summed airflow of running units with the air-changes-per-hour
  target for the zone volume, and tracks filter age against each
  unit's filter interval.
"""

from __future__ import annotations

import math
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
    validate_range,
    validate_text,
)

ZONE_KINDS = ("gallery", "quarantine", "life-support", "office", "retail")
ZONE_STATUSES = ("active", "maintenance", "closed")
UNIT_KINDS = ("ahu", "dehumidifier", "heater", "chiller", "fan", "exhaust")
UNIT_STATUSES = ("active", "failed", "maintenance", "retired")
ALERT_STATUSES = ("open", "acknowledged", "resolved")
# Defaults when a zone does not specify its own bands.
DEFAULT_CO2_MAX_PPM = 1000.0
DEFAULT_AMMONIA_MAX_PPM = 25.0
# Dew point this close to the coldest tank water warns of condensation.
CONDENSATION_WATCH_MARGIN_C = 2.0
STALE_READING_DAYS = 7


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


# -- pure calculations --------------------------------------------------------


def dew_point_c(temperature_c: float, rh_pct: float) -> float:
    """Dew point from air temperature and relative humidity (Magnus)."""
    if rh_pct <= 0:
        raise ValidationError("rh_pct must be above 0 to compute a dew point")
    a, b = 17.27, 237.7
    alpha = (a * temperature_c) / (b + temperature_c) + math.log(rh_pct / 100.0)
    return round((b * alpha) / (a - alpha), 2)


def absolute_humidity_g_m3(temperature_c: float, rh_pct: float) -> float:
    """Water vapour mass per cubic metre of air."""
    saturation = 6.112 * math.exp((17.67 * temperature_c) / (temperature_c + 243.5))
    vapour = rh_pct / 100.0 * saturation
    return round(216.7 * (vapour / (temperature_c + 273.15)), 2)


def condensation_risk(dew_point: float, surface_c: float) -> str:
    """``high`` when air will condense on a surface at ``surface_c``."""
    if dew_point >= surface_c:
        return "high"
    if dew_point >= surface_c - CONDENSATION_WATCH_MARGIN_C:
        return "watch"
    return "none"


def required_airflow_m3h(volume_m3: float, ach_target: float) -> float:
    """Airflow needed to hit an air-changes-per-hour target."""
    return round(volume_m3 * ach_target, 1)


def delivered_ach(airflow_m3h: float, volume_m3: float) -> float:
    if volume_m3 <= 0:
        return 0.0
    return round(airflow_m3h / volume_m3, 2)


def filter_state(installed_on: str, interval_days: int, as_of: str) -> Row:
    """Age and due state of a unit filter on a given date."""
    age = (date.fromisoformat(as_of) - date.fromisoformat(installed_on)).days
    due_on = (
        date.fromisoformat(installed_on) + timedelta(days=interval_days)
    ).isoformat()
    if age > interval_days:
        state = "overdue"
    elif interval_days - age <= 14:
        state = "due-soon"
    else:
        state = "ok"
    return {"age_days": age, "due_on": due_on, "state": state}


# -- zones ----------------------------------------------------------------------


def get_zone(store: Store, code: str) -> Row:
    code = validate_code(code, "zone code")
    row = store.one("SELECT * FROM air_zones WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"air zone {code} does not exist", code="zone_not_found")
    row = dict(row)
    latest = store.one(
        "SELECT * FROM air_readings WHERE zone_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (code,),
    )
    row["latest_reading"] = latest
    row["open_alerts"] = store.scalar(
        "SELECT COUNT(*) FROM air_alerts WHERE zone_code = ? AND status = 'open'",
        (code,),
    )
    row["unit_count"] = store.scalar(
        "SELECT COUNT(*) FROM air_units WHERE zone_code = ? AND status != 'retired'",
        (code,),
    )
    return row


def create_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "gallery",
    exhibit_code: str | None = None,
    volume_m3: float = 1000.0,
    temp_min_c: float = 20.0,
    temp_max_c: float = 26.0,
    rh_min_pct: float = 40.0,
    rh_max_pct: float = 65.0,
    co2_max_ppm: float = DEFAULT_CO2_MAX_PPM,
    ammonia_max_ppm: float = DEFAULT_AMMONIA_MAX_PPM,
    ach_target: float = 6.0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "zone code")
    kind = validate_choice(kind, ZONE_KINDS, "kind")
    exhibit = exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
    volume = validate_float(volume_m3, "volume_m3", minimum=1.0)
    temp_min, temp_max = validate_range(
        validate_float(temp_min_c, "temp_min_c", minimum=-10.0, maximum=45.0),
        validate_float(temp_max_c, "temp_max_c", minimum=-10.0, maximum=45.0),
        "temperature",
    )
    rh_min, rh_max = validate_range(
        validate_float(rh_min_pct, "rh_min_pct", minimum=1.0, maximum=100.0),
        validate_float(rh_max_pct, "rh_max_pct", minimum=1.0, maximum=100.0),
        "relative humidity",
    )
    co2_max = validate_float(co2_max_ppm, "co2_max_ppm", minimum=350.0, maximum=10000.0)
    ammonia_max = validate_float(
        ammonia_max_ppm, "ammonia_max_ppm", minimum=0.1, maximum=500.0
    )
    ach = validate_float(ach_target, "ach_target", minimum=0.1, maximum=60.0)
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM air_zones WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"air zone {code} already exists", code="zone_exists")
        conn.execute(
            "INSERT INTO air_zones (code, name, kind, exhibit_code, volume_m3,"
            " temp_min_c, temp_max_c, rh_min_pct, rh_max_pct, co2_max_ppm,"
            " ammonia_max_ppm, ach_target, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                exhibit["code"] if exhibit else None,
                volume,
                temp_min,
                temp_max,
                rh_min,
                rh_max,
                co2_max,
                ammonia_max,
                ach,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "air_zone", code, kind)
    return get_zone(store, code)


def list_zones(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM air_zones WHERE 1 = 1"
    params: list[object] = []
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, ZONE_KINDS, "kind"))
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, ZONE_STATUSES, "status"))
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["open_alerts"] = store.scalar(
            "SELECT COUNT(*) FROM air_alerts WHERE zone_code = ? AND status = 'open'",
            (row["code"],),
        )
    return rows


def set_zone_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    zone = get_zone(store, code)
    status = validate_choice(status, ZONE_STATUSES, "status")
    if zone["status"] == status:
        raise ConflictError(
            f"air zone {zone['code']} is already {status}", code="zone_status_same"
        )
    if status == "closed" and zone["open_alerts"]:
        raise ConflictError(
            f"air zone {zone['code']} has {zone['open_alerts']} open alert(s);"
            " resolve them before closing the zone",
            code="zone_open_alerts",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE air_zones SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), zone["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "air_zone",
            zone["code"],
            f"{zone['status']}->{status} {reason}".strip(),
        )
    return get_zone(store, zone["code"])


# -- units ----------------------------------------------------------------------


def get_unit(store: Store, code: str) -> Row:
    code = validate_code(code, "unit code")
    row = store.one("SELECT * FROM air_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"air unit {code} does not exist", code="unit_not_found")
    row = dict(row)
    row["filter"] = filter_state(
        row["filter_installed_on"], row["filter_interval_days"], today_iso()
    )
    return row


def create_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    name: str,
    kind: str = "ahu",
    airflow_m3h: float = 0.0,
    capacity_kw: float = 0.0,
    filter_grade: str = "G4",
    filter_interval_days: int = 90,
    installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "unit code")
    zone = get_zone(store, zone_code)
    kind = validate_choice(kind, UNIT_KINDS, "kind")
    airflow = validate_float(airflow_m3h, "airflow_m3h", minimum=0.0)
    if kind in ("ahu", "fan", "exhaust") and airflow <= 0:
        raise ValidationError(
            f"a {kind} unit needs a rated airflow_m3h above 0",
            code="airflow_required",
        )
    capacity = validate_float(capacity_kw, "capacity_kw", minimum=0.0)
    interval = validate_int(filter_interval_days, "filter_interval_days", minimum=7)
    installed = _date_or_today(installed_on, "installed_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM air_units WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"air unit {code} already exists", code="unit_exists")
        conn.execute(
            "INSERT INTO air_units (code, zone_code, name, kind, airflow_m3h,"
            " capacity_kw, filter_grade, filter_interval_days, installed_on,"
            " filter_installed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                zone["code"],
                validate_text(name, "name"),
                kind,
                airflow,
                capacity,
                validate_text(filter_grade, "filter_grade", max_len=20),
                interval,
                installed,
                installed,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "air_unit", code, zone["code"])
    return get_unit(store, code)


def list_units(
    store: Store, *, zone_code: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM air_units WHERE 1 = 1"
    params: list[object] = []
    if zone_code:
        sql += " AND zone_code = ?"
        params.append(get_zone(store, zone_code)["code"])
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, UNIT_STATUSES, "status"))
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["filter"] = filter_state(
            row["filter_installed_on"], row["filter_interval_days"], today_iso()
        )
    return rows


def set_unit_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    unit = get_unit(store, code)
    status = validate_choice(status, UNIT_STATUSES, "status")
    if unit["status"] == "retired":
        raise ConflictError(
            f"air unit {unit['code']} is retired and cannot change status",
            code="unit_retired",
        )
    if unit["status"] == status:
        raise ConflictError(
            f"air unit {unit['code']} is already {status}", code="unit_status_same"
        )
    if status == "retired" and not reason.strip():
        raise ValidationError(
            "retiring an air unit needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE air_units SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "air_unit",
            unit["code"],
            f"{unit['status']}->{status} {reason}".strip(),
        )
    return get_unit(store, unit["code"])


def change_filter(
    store: Store,
    actor: str,
    code: str,
    *,
    changed_on: str | None = None,
    cost: str | None = None,
    notes: str = "",
) -> Row:
    unit = get_unit(store, code)
    if unit["status"] == "retired":
        raise ConflictError(
            f"air unit {unit['code']} is retired; its filter is not changed",
            code="unit_retired",
        )
    changed = _date_or_today(changed_on, "changed_on")
    if changed < unit["filter_installed_on"]:
        raise ValidationError(
            "changed_on is before the current filter was installed"
            f" ({unit['filter_installed_on']})",
            code="filter_date_order",
        )
    cost_cents = parse_money_cents(cost, "cost") if cost else 0
    if cost_cents < 0:
        raise ValidationError("cost must not be negative", code="invalid_money")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO air_filter_changes (unit_code, changed_on, cost_cents,"
            " changed_by, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                changed,
                cost_cents,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        conn.execute(
            "UPDATE air_units SET filter_installed_on = ?, updated_at = ?"
            " WHERE code = ?",
            (changed, now, unit["code"]),
        )
        store.audit(conn, actor, "filter-change", "air_unit", unit["code"], changed)
        change_id = cur.lastrowid
    row = store.one("SELECT * FROM air_filter_changes WHERE id = ?", (change_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["unit"] = get_unit(store, unit["code"])
    return row


def filters_due(
    store: Store, *, as_of: str | None = None, within_days: int = 14
) -> list[Row]:
    as_of = _date_or_today(as_of, "as_of")
    within = validate_int(within_days, "within_days", minimum=0)
    rows = store.all("SELECT * FROM air_units WHERE status != 'retired' ORDER BY code")
    due: list[Row] = []
    for row in rows:
        state = filter_state(
            row["filter_installed_on"], row["filter_interval_days"], as_of
        )
        days_left = (
            date.fromisoformat(state["due_on"]) - date.fromisoformat(as_of)
        ).days
        if days_left <= within:
            row = dict(row)
            row["filter"] = state
            row["days_left"] = days_left
            due.append(row)
    due.sort(key=lambda r: r["days_left"])
    return due


# -- readings and alerts ----------------------------------------------------------


def _coldest_tank_c(store: Store, exhibit_code: str | None) -> Row | None:
    if not exhibit_code:
        return None
    return store.one(
        "SELECT code, temp_min_c FROM tanks WHERE exhibit_code = ?"
        " AND status = 'active' ORDER BY temp_min_c, code LIMIT 1",
        (exhibit_code,),
    )


def _reading_alerts(zone: Row, values: Row, coldest: Row | None) -> list[Row]:
    """Score one reading against the zone bands; pure and testable."""
    alerts: list[Row] = []

    def add(
        parameter: str, value: float, limit: float, severity: str, msg: str
    ) -> None:
        alerts.append(
            {
                "parameter": parameter,
                "value": value,
                "limit_value": limit,
                "severity": severity,
                "message": msg,
            }
        )

    temp = values["temperature_c"]
    if temp is not None:
        if temp < zone["temp_min_c"] or temp > zone["temp_max_c"]:
            beyond = max(zone["temp_min_c"] - temp, temp - zone["temp_max_c"])
            add(
                "temperature",
                temp,
                zone["temp_min_c"] if temp < zone["temp_min_c"] else zone["temp_max_c"],
                "critical" if beyond >= 2.0 else "warning",
                f"air temperature {temp}C outside"
                f" {zone['temp_min_c']}..{zone['temp_max_c']}C",
            )
    rh = values["rh_pct"]
    if rh is not None and (rh < zone["rh_min_pct"] or rh > zone["rh_max_pct"]):
        beyond = max(zone["rh_min_pct"] - rh, rh - zone["rh_max_pct"])
        add(
            "humidity",
            rh,
            zone["rh_min_pct"] if rh < zone["rh_min_pct"] else zone["rh_max_pct"],
            "critical" if beyond >= 10.0 else "warning",
            f"relative humidity {rh}% outside"
            f" {zone['rh_min_pct']}..{zone['rh_max_pct']}%",
        )
    co2 = values["co2_ppm"]
    if co2 is not None and co2 > zone["co2_max_ppm"]:
        add(
            "co2",
            co2,
            zone["co2_max_ppm"],
            "critical" if co2 >= 1.5 * zone["co2_max_ppm"] else "warning",
            f"CO2 {co2} ppm above {zone['co2_max_ppm']} ppm;"
            " ventilation is not keeping up with occupancy",
        )
    ammonia = values["ammonia_ppm"]
    if ammonia is not None and ammonia > zone["ammonia_max_ppm"]:
        add(
            "ammonia",
            ammonia,
            zone["ammonia_max_ppm"],
            "critical",
            f"ammonia {ammonia} ppm above {zone['ammonia_max_ppm']} ppm;"
            " check quarantine and life-support areas",
        )
    dew = values["dew_point_c"]
    if dew is not None and coldest is not None:
        risk = condensation_risk(dew, coldest["temp_min_c"])
        if risk != "none":
            add(
                "condensation",
                dew,
                coldest["temp_min_c"],
                "critical" if risk == "high" else "warning",
                f"dew point {dew}C against coldest tank {coldest['code']}"
                f" at {coldest['temp_min_c']}C: condensation risk {risk}",
            )
    return alerts


def record_reading(
    store: Store,
    actor: str,
    zone_code: str,
    *,
    temperature_c: float | None = None,
    rh_pct: float | None = None,
    co2_ppm: float | None = None,
    ammonia_ppm: float | None = None,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    zone = get_zone(store, zone_code)
    if zone["status"] == "closed":
        raise ConflictError(
            f"air zone {zone['code']} is closed; readings are not recorded",
            code="zone_closed",
        )
    if (
        temperature_c is None
        and rh_pct is None
        and co2_ppm is None
        and ammonia_ppm is None
    ):
        raise ValidationError(
            "a reading needs at least one measured value", code="reading_empty"
        )
    temp = (
        validate_float(temperature_c, "temperature_c", minimum=-10.0, maximum=50.0)
        if temperature_c is not None
        else None
    )
    rh = (
        validate_float(rh_pct, "rh_pct", minimum=1.0, maximum=100.0)
        if rh_pct is not None
        else None
    )
    co2 = (
        validate_float(co2_ppm, "co2_ppm", minimum=0.0, maximum=20000.0)
        if co2_ppm is not None
        else None
    )
    ammonia = (
        validate_float(ammonia_ppm, "ammonia_ppm", minimum=0.0, maximum=1000.0)
        if ammonia_ppm is not None
        else None
    )
    read = _date_or_today(read_on, "read_on")
    dew = dew_point_c(temp, rh) if temp is not None and rh is not None else None
    absolute = (
        absolute_humidity_g_m3(temp, rh)
        if temp is not None and rh is not None
        else None
    )
    values: Row = {
        "temperature_c": temp,
        "rh_pct": rh,
        "co2_ppm": co2,
        "ammonia_ppm": ammonia,
        "dew_point_c": dew,
    }
    coldest = _coldest_tank_c(store, zone["exhibit_code"])
    alerts = _reading_alerts(zone, values, coldest)
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM air_readings WHERE zone_code = ? AND read_on = ?",
            (zone["code"], read),
        ).fetchone():
            raise ConflictError(
                f"air zone {zone['code']} already has a reading on {read}",
                code="reading_exists",
            )
        cur = conn.execute(
            "INSERT INTO air_readings (zone_code, read_on, temperature_c, rh_pct,"
            " co2_ppm, ammonia_ppm, dew_point_c, absolute_humidity_g_m3,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"],
                read,
                temp,
                rh,
                co2,
                ammonia,
                dew,
                absolute,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        reading_id = cur.lastrowid
        for alert in alerts:
            conn.execute(
                "INSERT INTO air_alerts (reading_id, zone_code, parameter, value,"
                " limit_value, severity, message, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    reading_id,
                    zone["code"],
                    alert["parameter"],
                    alert["value"],
                    alert["limit_value"],
                    alert["severity"],
                    alert["message"],
                    now,
                ),
            )
        store.audit(
            conn,
            actor,
            "reading",
            "air_zone",
            zone["code"],
            f"{read} alerts={len(alerts)}",
        )
    row = store.one("SELECT * FROM air_readings WHERE id = ?", (reading_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["alerts"] = store.all(
        "SELECT * FROM air_alerts WHERE reading_id = ? ORDER BY id", (reading_id,)
    )
    return row


def list_readings(
    store: Store,
    *,
    zone_code: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    sql = "SELECT * FROM air_readings WHERE 1 = 1"
    params: list[object] = []
    if zone_code:
        sql += " AND zone_code = ?"
        params.append(get_zone(store, zone_code)["code"])
    if date_from:
        sql += " AND read_on >= ?"
        params.append(parse_date(date_from, "from"))
    if date_to:
        sql += " AND read_on <= ?"
        params.append(parse_date(date_to, "to"))
    sql += " ORDER BY read_on DESC, id DESC LIMIT ?"
    params.append(validate_int(limit, "limit", minimum=1, maximum=1000))
    return store.all(sql, tuple(params))


def list_alerts(
    store: Store, *, zone_code: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM air_alerts WHERE 1 = 1"
    params: list[object] = []
    if zone_code:
        sql += " AND zone_code = ?"
        params.append(get_zone(store, zone_code)["code"])
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, ALERT_STATUSES, "status"))
    sql += " ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, id DESC"
    return store.all(sql, tuple(params))


def _get_alert(store: Store, alert_id: int) -> Row:
    row = store.one("SELECT * FROM air_alerts WHERE id = ?", (alert_id,))
    if row is None:
        raise NotFoundError(
            f"air alert {alert_id} does not exist", code="alert_not_found"
        )
    return row


def acknowledge_alert(store: Store, actor: str, alert_id: int) -> Row:
    alert = _get_alert(store, alert_id)
    if alert["status"] != "open":
        raise ConflictError(
            f"air alert {alert_id} is {alert['status']}, not open",
            code="alert_not_open",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE air_alerts SET status = 'acknowledged', acknowledged_by = ?,"
            " acknowledged_at = ? WHERE id = ?",
            (actor, now_iso(), alert_id),
        )
        store.audit(
            conn, actor, "acknowledge", "air_alert", str(alert_id), alert["parameter"]
        )
    return _get_alert(store, alert_id)


def resolve_alert(store: Store, actor: str, alert_id: int, *, resolution: str) -> Row:
    alert = _get_alert(store, alert_id)
    if alert["status"] == "resolved":
        raise ConflictError(
            f"air alert {alert_id} is already resolved", code="alert_resolved"
        )
    resolution = validate_text(resolution, "resolution", max_len=500)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE air_alerts SET status = 'resolved', resolved_by = ?,"
            " resolved_at = ?, resolution = ? WHERE id = ?",
            (actor, now_iso(), resolution, alert_id),
        )
        store.audit(conn, actor, "resolve", "air_alert", str(alert_id), resolution)
    return _get_alert(store, alert_id)


# -- audit and report -------------------------------------------------------------


def zone_audit(store: Store, code: str, *, as_of: str | None = None) -> Row:
    """Ventilation adequacy, filter state and condensation for one zone."""
    zone = get_zone(store, code)
    as_of = _date_or_today(as_of, "as_of")
    units = list_units(store, zone_code=zone["code"])
    running = [u for u in units if u["status"] == "active"]
    airflow = round(sum(u["airflow_m3h"] for u in running), 1)
    required = required_airflow_m3h(zone["volume_m3"], zone["ach_target"])
    ach = delivered_ach(airflow, zone["volume_m3"])
    latest = zone["latest_reading"]
    coldest = _coldest_tank_c(store, zone["exhibit_code"])
    risk = "unknown"
    if latest and latest["dew_point_c"] is not None and coldest is not None:
        risk = condensation_risk(latest["dew_point_c"], coldest["temp_min_c"])
    overdue_filters = [
        u["code"]
        for u in units
        if u["status"] != "retired"
        and filter_state(u["filter_installed_on"], u["filter_interval_days"], as_of)[
            "state"
        ]
        == "overdue"
    ]
    problems: list[str] = []
    if airflow < required:
        problems.append(
            f"airflow {airflow} m3/h below required {required} m3/h"
            f" ({ach} of {zone['ach_target']} ACH)"
        )
    if risk == "high":
        problems.append("dew point at or above coldest tank water: condensation")
    elif risk == "watch":
        problems.append("dew point within 2C of coldest tank water")
    if overdue_filters:
        problems.append(f"filters overdue: {', '.join(overdue_filters)}")
    if zone["open_alerts"]:
        problems.append(f"{zone['open_alerts']} open alert(s)")
    stale = (
        latest is None
        or (date.fromisoformat(as_of) - date.fromisoformat(latest["read_on"])).days
        > STALE_READING_DAYS
    )
    if stale:
        problems.append("no reading in the last 7 days")
    critical = risk == "high" or (
        latest is not None
        and store.scalar(
            "SELECT COUNT(*) FROM air_alerts WHERE zone_code = ?"
            " AND status = 'open' AND severity = 'critical'",
            (zone["code"],),
        )
        > 0
    )
    return {
        "zone_code": zone["code"],
        "kind": zone["kind"],
        "exhibit_code": zone["exhibit_code"],
        "volume_m3": zone["volume_m3"],
        "ach_target": zone["ach_target"],
        "required_airflow_m3h": required,
        "delivered_airflow_m3h": airflow,
        "delivered_ach": ach,
        "airflow_percent_of_required": percent(airflow, required),
        "running_units": [u["code"] for u in running],
        "failed_units": [u["code"] for u in units if u["status"] == "failed"],
        "overdue_filters": overdue_filters,
        "latest_reading": latest,
        "coldest_tank": coldest,
        "condensation_risk": risk,
        "open_alerts": zone["open_alerts"],
        "stale_reading": stale,
        "problems": problems,
        "verdict": "critical" if critical else "attention" if problems else "ok",
    }


def air_report(store: Store, *, as_of: str | None = None, days: int = 30) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=366)
    start = (date.fromisoformat(as_of) - timedelta(days=days - 1)).isoformat()
    zones = list_zones(store)
    audits = [zone_audit(store, z["code"], as_of=as_of) for z in zones]
    alerts = store.all(
        "SELECT parameter, severity, COUNT(*) AS n FROM air_alerts a"
        " JOIN air_readings r ON r.id = a.reading_id"
        " WHERE r.read_on BETWEEN ? AND ? GROUP BY parameter, severity"
        " ORDER BY parameter, severity",
        (start, as_of),
    )
    readings = store.scalar(
        "SELECT COUNT(*) FROM air_readings WHERE read_on BETWEEN ? AND ?",
        (start, as_of),
    )
    filter_cost = store.scalar(
        "SELECT COALESCE(SUM(cost_cents), 0) FROM air_filter_changes"
        " WHERE changed_on BETWEEN ? AND ?",
        (start, as_of),
    )
    return {
        "as_of": as_of,
        "days": days,
        "from": start,
        "zone_count": len(zones),
        "zones_by_verdict": {
            verdict: sum(1 for a in audits if a["verdict"] == verdict)
            for verdict in ("ok", "attention", "critical")
        },
        "readings_in_window": readings,
        "alerts_in_window": alerts,
        "open_alerts": sum(z["open_alerts"] for z in zones),
        "stale_zones": [a["zone_code"] for a in audits if a["stale_reading"]],
        "condensation_watch": [
            a["zone_code"]
            for a in audits
            if a["condensation_risk"] in ("watch", "high")
        ],
        "under_ventilated_zones": [
            a["zone_code"]
            for a in audits
            if a["delivered_airflow_m3h"] < a["required_airflow_m3h"]
        ],
        "filters_overdue": [
            r["code"] for r in filters_due(store, as_of=as_of, within_days=0)
        ],
        "filter_cost_cents_in_window": filter_cost,
        "audits": audits,
    }
