"""Water chemistry tests and out-of-range alerting.

Each recorded test is checked two ways:

* **Generic husbandry thresholds** -- ammonia and nitrite should be
  undetectable in a cycled system; nitrate, alkalinity, calcium and
  dissolved oxygen have warning/critical bands per salinity class.
* **Resident species ranges** -- temperature, pH and salinity are
  compared with every resident species profile, so a value that is
  fine for one animal still alerts when it endangers another.

Alerts are deduplicated while open (same tank, parameter and species),
can be acknowledged by a keeper, and auto-resolve when a later test
shows the parameter back in range. Manual resolution requires a note.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_float,
    validate_int,
)

# parameter -> (column, physical min, physical max, unit)
PARAMETERS: dict[str, tuple[str, float, float, str]] = {
    "temperature": ("temperature_c", -2, 40, "C"),
    "ph": ("ph", 0, 14, ""),
    "ammonia": ("ammonia_mg_l", 0, 50, "mg/L"),
    "nitrite": ("nitrite_mg_l", 0, 50, "mg/L"),
    "nitrate": ("nitrate_mg_l", 0, 500, "mg/L"),
    "salinity": ("salinity_ppt", 0, 60, "ppt"),
    "alkalinity": ("alkalinity_dkh", 0, 30, "dKH"),
    "calcium": ("calcium_mg_l", 0, 1000, "mg/L"),
    "dissolved_oxygen": ("dissolved_oxygen_mg_l", 0, 20, "mg/L"),
}

# Generic bands: parameter -> (warning above, critical above) or
# (warning below, critical below) for the *_LOW table.
HIGH_BANDS: dict[str, tuple[float, float]] = {
    "ammonia": (0.02, 0.1),
    "nitrite": (0.05, 0.25),
    "nitrate": (40.0, 100.0),
}
LOW_BANDS: dict[str, tuple[float, float]] = {
    "dissolved_oxygen": (5.0, 3.5),
}
# Marine-only chemistry bands (reef systems): (low warn, low crit,
# high warn, high crit).
MARINE_BANDS: dict[str, tuple[float, float, float, float]] = {
    "alkalinity": (7.0, 6.0, 12.0, 14.0),
    "calcium": (380.0, 340.0, 480.0, 520.0),
}

ALERT_STATUSES = ("open", "acknowledged", "resolved")


def _validate_readings(readings: dict[str, float | None]) -> dict[str, float]:
    clean: dict[str, float] = {}
    for name, value in readings.items():
        if value is None:
            continue
        if name not in PARAMETERS:
            raise ValidationError(f"unknown water parameter {name!r}")
        _, low, high, _ = PARAMETERS[name]
        clean[name] = validate_float(value, name, minimum=low, maximum=high)
    if not clean:
        raise ValidationError(
            "a water test needs at least one measured parameter",
            code="empty_test",
        )
    return clean


def _alert_candidates(
    store: Store, tank: Row, readings: dict[str, float]
) -> list[tuple[str, float, str, str | None, str]]:
    """(parameter, value, severity, species_code, message) tuples."""
    found: list[tuple[str, float, str, str | None, str]] = []
    for name, (warn, crit) in HIGH_BANDS.items():
        if name in readings and readings[name] > warn:
            severity = "critical" if readings[name] > crit else "warning"
            found.append(
                (
                    name,
                    readings[name],
                    severity,
                    None,
                    f"{name} {readings[name]:g} {PARAMETERS[name][3]} exceeds"
                    f" {warn:g} in {tank['code']}",
                )
            )
    for name, (warn, crit) in LOW_BANDS.items():
        if name in readings and readings[name] < warn:
            severity = "critical" if readings[name] < crit else "warning"
            found.append(
                (
                    name,
                    readings[name],
                    severity,
                    None,
                    f"{name} {readings[name]:g} {PARAMETERS[name][3]} below"
                    f" {warn:g} in {tank['code']}",
                )
            )
    if tank["salinity_class"] == "marine":
        for name, (low_warn, low_crit, high_warn, high_crit) in MARINE_BANDS.items():
            if name not in readings:
                continue
            value = readings[name]
            if value < low_warn:
                severity = "critical" if value < low_crit else "warning"
                found.append(
                    (
                        name,
                        value,
                        severity,
                        None,
                        f"{name} {value:g} {PARAMETERS[name][3]} below reef"
                        f" band {low_warn:g}-{high_warn:g} in {tank['code']}",
                    )
                )
            elif value > high_warn:
                severity = "critical" if value > high_crit else "warning"
                found.append(
                    (
                        name,
                        value,
                        severity,
                        None,
                        f"{name} {value:g} {PARAMETERS[name][3]} above reef"
                        f" band {low_warn:g}-{high_warn:g} in {tank['code']}",
                    )
                )
    residents = store.all(
        "SELECT DISTINCT s.* FROM specimens sp"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE sp.tank_code = ? AND sp.status IN ('resident', 'quarantine')",
        (tank["code"],),
    )
    checks = (
        ("temperature", "temp_min_c", "temp_max_c"),
        ("ph", "ph_min", "ph_max"),
        ("salinity", "salinity_min_ppt", "salinity_max_ppt"),
    )
    for species in residents:
        for name, low_key, high_key in checks:
            if name not in readings:
                continue
            value = readings[name]
            low, high = float(species[low_key]), float(species[high_key])
            if value < low or value > high:
                span = high - low
                distance = (low - value) if value < low else (value - high)
                severity = "critical" if span and distance > 0.25 * span else "warning"
                found.append(
                    (
                        name,
                        value,
                        severity,
                        str(species["code"]),
                        f"{name} {value:g} {PARAMETERS[name][3]} outside"
                        f" {species['code']} range {low:g}-{high:g}"
                        f" in {tank['code']}",
                    )
                )
    return found


def _auto_resolve(
    store: Store,
    conn: sqlite3.Connection,
    tank: Row,
    readings: dict[str, float],
    candidates: list[tuple[str, float, str, str | None, str]],
) -> int:
    """Resolve open alerts whose parameter is measured back in range."""
    still_bad = {(c[0], c[3]) for c in candidates}
    resolved = 0
    open_alerts = store.all(
        "SELECT * FROM water_alerts WHERE tank_code = ?"
        " AND status IN ('open', 'acknowledged')",
        (tank["code"],),
    )
    for alert in open_alerts:
        parameter = str(alert["parameter"])
        if parameter not in readings:
            continue
        if (parameter, alert["species_code"]) in still_bad:
            continue
        conn.execute(
            "UPDATE water_alerts SET status = 'resolved',"
            " resolved_by = 'auto', resolved_at = ?,"
            " resolution = 'later test back in range' WHERE id = ?",
            (now_iso(), alert["id"]),
        )
        resolved += 1
    return resolved


def record_test(
    store: Store,
    actor: str,
    tank_code: str,
    *,
    tested_on: str | None = None,
    notes: str = "",
    **readings: float | None,
) -> Row:
    clean = _validate_readings(readings)
    tested = parse_date(tested_on, "tested_on") if tested_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned; no water to test",
                code="tank_decommissioned",
            )
        columns = [PARAMETERS[name][0] for name in clean]
        placeholders = ", ".join("?" for _ in columns)
        # Column names come only from the fixed PARAMETERS map above.
        cursor = conn.execute(
            "INSERT INTO water_tests (tank_code, tested_at, tester,"  # noqa: S608
            f" {', '.join(columns)}, notes, created_at)"
            f" VALUES (?, ?, ?, {placeholders}, ?, ?)",
            (tank["code"], tested, actor, *clean.values(), notes, now_iso()),
        )
        test_id = int(cursor.lastrowid or 0)
        candidates = _alert_candidates(store, tank, clean)
        auto_resolved = _auto_resolve(store, conn, tank, clean, candidates)
        created = 0
        for parameter, value, severity, species_code, message in candidates:
            existing = conn.execute(
                "SELECT id FROM water_alerts WHERE tank_code = ?"
                " AND parameter = ? AND status IN ('open', 'acknowledged')"
                " AND species_code IS ?",
                (tank["code"], parameter, species_code),
            ).fetchone()
            if existing:
                continue
            conn.execute(
                "INSERT INTO water_alerts (test_id, tank_code, parameter,"
                " value, severity, species_code, message, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
                (
                    test_id,
                    tank["code"],
                    parameter,
                    value,
                    severity,
                    species_code,
                    message,
                    now_iso(),
                ),
            )
            created += 1
        store.audit(
            conn,
            actor,
            "water_test",
            "tank",
            str(tank["code"]),
            f"test #{test_id} on {tested}: {created} new alert(s),"
            f" {auto_resolved} auto-resolved",
        )
    row = store.one("SELECT * FROM water_tests WHERE id = ?", (test_id,)) or {}
    row["alerts_created"] = created
    row["alerts_auto_resolved"] = auto_resolved
    row["alerts"] = store.all(
        "SELECT * FROM water_alerts WHERE test_id = ? ORDER BY id", (test_id,)
    )
    return row


def list_tests(store: Store, tank_code: str, *, limit: int = 20) -> list[Row]:
    tank = tanks_mod.get_tank(store, tank_code)
    limit = validate_int(limit, "limit", minimum=1, maximum=500)
    return store.all(
        "SELECT * FROM water_tests WHERE tank_code = ?"
        " ORDER BY tested_at DESC, id DESC LIMIT ?",
        (tank["code"], limit),
    )


def list_alerts(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ALERT_STATUSES, "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, ("warning", "critical"), "severity"))
    sql = "SELECT * FROM water_alerts"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, id"
    return store.all(sql, tuple(params))


def _get_alert(store: Store, alert_id: int) -> Row:
    row = store.one("SELECT * FROM water_alerts WHERE id = ?", (alert_id,))
    if row is None:
        raise NotFoundError(
            f"water alert {alert_id} does not exist", code="alert_not_found"
        )
    return row


def acknowledge_alert(store: Store, actor: str, alert_id: int) -> Row:
    with store.mutate(actor) as conn:
        alert = _get_alert(store, alert_id)
        if alert["status"] != "open":
            raise ConflictError(
                f"alert {alert_id} is {alert['status']}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE water_alerts SET status = 'acknowledged',"
            " acknowledged_by = ?, acknowledged_at = ? WHERE id = ?",
            (actor, now_iso(), alert_id),
        )
        store.audit(
            conn,
            actor,
            "alert_ack",
            "tank",
            str(alert["tank_code"]),
            f"alert #{alert_id} {alert['parameter']}",
        )
    return _get_alert(store, alert_id)


def resolve_alert(store: Store, actor: str, alert_id: int, *, resolution: str) -> Row:
    resolution = optional_text(resolution, "resolution", max_len=300)
    if not resolution:
        raise ValidationError(
            "manual resolution needs a note saying what was done",
            code="resolution_required",
        )
    with store.mutate(actor) as conn:
        alert = _get_alert(store, alert_id)
        if alert["status"] == "resolved":
            raise ConflictError(
                f"alert {alert_id} is already resolved", code="no_change"
            )
        conn.execute(
            "UPDATE water_alerts SET status = 'resolved', resolved_by = ?,"
            " resolved_at = ?, resolution = ? WHERE id = ?",
            (actor, now_iso(), resolution, alert_id),
        )
        store.audit(
            conn,
            actor,
            "alert_resolve",
            "tank",
            str(alert["tank_code"]),
            f"alert #{alert_id}: {resolution}",
        )
    return _get_alert(store, alert_id)


def trend(store: Store, tank_code: str, parameter: str, *, days: int = 30) -> Row:
    if parameter not in PARAMETERS:
        raise ValidationError(
            f"parameter must be one of {', '.join(PARAMETERS)}",
            code="invalid_choice",
        )
    days = validate_int(days, "days", minimum=1, maximum=3650)
    tank = tanks_mod.get_tank(store, tank_code)
    column = PARAMETERS[parameter][0]
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = store.all(
        f"SELECT tested_at, {column} AS value FROM water_tests"  # noqa: S608
        " WHERE tank_code = ? AND tested_at >= ?"
        f" AND {column} IS NOT NULL ORDER BY tested_at, id",
        (tank["code"], since),
    )
    values = [float(r["value"]) for r in rows]
    result: Row = {
        "tank_code": tank["code"],
        "parameter": parameter,
        "unit": PARAMETERS[parameter][3],
        "days": days,
        "readings": len(values),
        "series": rows,
    }
    if values:
        result["min"] = min(values)
        result["max"] = max(values)
        result["average"] = round(sum(values) / len(values), 4)
        result["latest"] = values[-1]
        result["change"] = round(values[-1] - values[0], 4)
    return result


def due_tests(store: Store, *, on: str | None = None) -> list[Row]:
    """Tanks whose water testing is overdue.

    Quarantine tanks are tested daily, active exhibit tanks weekly,
    maintenance tanks monthly. Decommissioned tanks are skipped.
    """
    reference = date.fromisoformat(on or today_iso())
    intervals = {"quarantine": 1, "active": 7, "maintenance": 30}
    due: list[Row] = []
    for tank in tanks_mod.list_tanks(store):
        interval = intervals.get(str(tank["status"]))
        if interval is None:
            continue
        latest = store.scalar(
            "SELECT MAX(tested_at) FROM water_tests WHERE tank_code = ?",
            (tank["code"],),
        )
        if latest is None:
            due.append(
                {
                    "tank_code": tank["code"],
                    "status": tank["status"],
                    "last_tested_on": None,
                    "days_since_test": None,
                    "interval_days": interval,
                }
            )
            continue
        days_since = (reference - date.fromisoformat(str(latest))).days
        if days_since >= interval:
            due.append(
                {
                    "tank_code": tank["code"],
                    "status": tank["status"],
                    "last_tested_on": latest,
                    "days_since_test": days_since,
                    "interval_days": interval,
                }
            )
    return due
