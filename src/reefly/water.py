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

Response is time-boxed. Each severity carries an acknowledgement and
a resolution deadline in days from the alert date (critical: same
day / two days; warning: two / seven days). An alert can be assigned
to an active keeper -- only that keeper may then acknowledge it --
and escalated up to three levels, manually with a reason, by the
``escalate-overdue`` sweep when a deadline is breached, or
automatically when a retest still finds the parameter out of range
past its deadline. A critical alert escalated twice or more needs a
senior assignee and a resolver other than its acknowledger. The
report measures acknowledgement/resolution deadline compliance and
median response times, so a tank that keeps breaching is visible.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly import cycling as cycling_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import require_active_keeper
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    median,
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_float,
    validate_int,
    validate_text,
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
# Response deadlines in days from the alert date, by severity.
ACK_SLA_DAYS = {"critical": 0, "warning": 2}
RESOLVE_SLA_DAYS = {"critical": 2, "warning": 7}
MAX_ESCALATION_LEVEL = 3
# Who may own a critical alert escalated to level 2 or beyond.
ESCALATED_OWNER_ROLES = ("senior-keeper", "manager", "vet-tech")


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
    # While a nitrogen cycle is being established, ammonia and
    # nitrite readings are the process working, not an emergency:
    # suppress those two generic bands for that tank. Nitrate and
    # resident-species ranges still alert.
    cycling = cycling_mod.open_cycle_for_tank(store, str(tank["code"]))
    for name, (warn, crit) in HIGH_BANDS.items():
        if cycling is not None and name in ("ammonia", "nitrite"):
            continue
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
        escalated = 0
        for parameter, value, severity, species_code, message in candidates:
            existing_row = conn.execute(
                "SELECT * FROM water_alerts WHERE tank_code = ?"
                " AND parameter = ? AND status IN ('open', 'acknowledged')"
                " AND species_code IS ?",
                (tank["code"], parameter, species_code),
            ).fetchone()
            if existing_row:
                existing = dict(existing_row)
                if _breached(existing, tested) and _escalate_row(
                    store,
                    conn,
                    actor,
                    existing,
                    reason=f"still out of range on retest {tested}",
                    on=tested,
                ):
                    escalated += 1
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
            f" {auto_resolved} auto-resolved, {escalated} escalated",
        )
    row = store.one("SELECT * FROM water_tests WHERE id = ?", (test_id,)) or {}
    row["alerts_created"] = created
    row["alerts_auto_resolved"] = auto_resolved
    row["alerts_escalated"] = escalated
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
    as_of: str | None = None,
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
    reference = date_or_today(as_of, "as_of")
    return [_decorate(row, reference) for row in store.all(sql, tuple(params))]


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
        assigned = alert.get("assigned_keeper_code")
        if assigned and actor.strip().upper() != str(assigned).upper():
            raise ConflictError(
                f"alert {alert_id} is assigned to {assigned}; only the"
                " assignee may acknowledge it (pass --actor"
                f" {assigned} or reassign it first)",
                code="alert_assigned",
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
        if (
            alert["severity"] == "critical"
            and int(alert.get("escalation_level") or 0) >= 2
            and alert.get("acknowledged_by")
            and actor.strip().upper() == str(alert["acknowledged_by"]).upper()
        ):
            raise ConflictError(
                f"alert {alert_id} is a critical alert escalated to"
                f" level {alert['escalation_level']}; it must be"
                " resolved by someone other than its acknowledger"
                f" {alert['acknowledged_by']} (four eyes)",
                code="four_eyes_required",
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


# -- alert response: assignment, deadlines, escalation ------------------------


def _alert_date(alert: Row) -> str:
    return str(alert["created_at"])[:10]


def ack_due_on(alert: Row) -> str:
    return add_days(_alert_date(alert), ACK_SLA_DAYS[str(alert["severity"])])


def resolve_due_on(alert: Row) -> str:
    return add_days(_alert_date(alert), RESOLVE_SLA_DAYS[str(alert["severity"])])


def _breached(alert: Row, as_of: str) -> str | None:
    """Which deadline a live alert has breached by ``as_of``, if any."""
    if alert["status"] == "open" and as_of > ack_due_on(alert):
        return "acknowledge"
    if alert["status"] == "acknowledged" and as_of > resolve_due_on(alert):
        return "resolve"
    return None


def _decorate(alert: Row, as_of: str) -> Row:
    alert["ack_due_on"] = ack_due_on(alert)
    alert["resolve_due_on"] = resolve_due_on(alert)
    end = (
        str(alert["resolved_at"])[:10]
        if alert["status"] == "resolved" and alert.get("resolved_at")
        else as_of
    )
    alert["days_open"] = max(0, days_between(_alert_date(alert), end))
    breach = _breached(alert, as_of)
    alert["sla_breach"] = breach
    if breach == "acknowledge":
        alert["days_overdue"] = days_between(ack_due_on(alert), as_of)
    elif breach == "resolve":
        alert["days_overdue"] = days_between(resolve_due_on(alert), as_of)
    else:
        alert["days_overdue"] = 0
    return alert


def _escalate_row(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    alert: Row,
    *,
    reason: str,
    on: str,
) -> bool:
    """Raise one live alert a level; False when already at the cap or
    already escalated on/after ``on`` (one level per day at most)."""
    level = int(alert.get("escalation_level") or 0)
    if alert["status"] == "resolved" or level >= MAX_ESCALATION_LEVEL:
        return False
    last = alert.get("escalated_at")
    if last and str(last)[:10] >= on:
        return False
    conn.execute(
        "UPDATE water_alerts SET escalation_level = ?, escalated_at = ?,"
        " escalation_reason = ? WHERE id = ?",
        (level + 1, on, reason, alert["id"]),
    )
    store.audit(
        conn,
        actor,
        "alert_escalate",
        "tank",
        str(alert["tank_code"]),
        f"alert #{alert['id']} {alert['parameter']}"
        f" escalated to level {level + 1}: {reason}",
    )
    return True


def assign_alert(store: Store, actor: str, alert_id: int, *, keeper_code: str) -> Row:
    """Give a live alert an owner; only they may acknowledge it."""
    with store.mutate(actor) as conn:
        alert = _get_alert(store, alert_id)
        if alert["status"] == "resolved":
            raise ConflictError(
                f"alert {alert_id} is resolved; nothing to assign",
                code="invalid_transition",
            )
        keeper = require_active_keeper(store, keeper_code, "own a water alert")
        if (
            alert["severity"] == "critical"
            and int(alert.get("escalation_level") or 0) >= 2
            and keeper["role"] not in ESCALATED_OWNER_ROLES
        ):
            raise ConflictError(
                f"alert {alert_id} is critical and escalated to level"
                f" {alert['escalation_level']}; its owner must be one"
                f" of {', '.join(ESCALATED_OWNER_ROLES)}, not a"
                f" {keeper['role']}",
                code="escalation_senior_required",
            )
        previous = alert.get("assigned_keeper_code")
        conn.execute(
            "UPDATE water_alerts SET assigned_keeper_code = ? WHERE id = ?",
            (keeper["code"], alert_id),
        )
        store.audit(
            conn,
            actor,
            "alert_assign",
            "tank",
            str(alert["tank_code"]),
            f"alert #{alert_id} {alert['parameter']} assigned to"
            f" {keeper['code']}" + (f" (was {previous})" if previous else ""),
        )
    return _decorate(_get_alert(store, alert_id), today_iso())


def escalate_alert(
    store: Store,
    actor: str,
    alert_id: int,
    *,
    reason: str,
    escalated_on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    on = date_or_today(escalated_on, "escalated_on")
    with store.mutate(actor) as conn:
        alert = _get_alert(store, alert_id)
        if alert["status"] == "resolved":
            raise ConflictError(
                f"alert {alert_id} is resolved; escalation is over",
                code="invalid_transition",
            )
        if int(alert.get("escalation_level") or 0) >= MAX_ESCALATION_LEVEL:
            raise ConflictError(
                f"alert {alert_id} is already at escalation level"
                f" {MAX_ESCALATION_LEVEL}",
                code="escalation_max",
            )
        if not _escalate_row(store, conn, actor, alert, reason=reason, on=on):
            raise ConflictError(
                f"alert {alert_id} was already escalated on"
                f" {str(alert.get('escalated_at'))[:10]}; one level"
                " per day at most",
                code="escalation_too_soon",
            )
    return _decorate(_get_alert(store, alert_id), on)


def escalate_overdue(
    store: Store, actor: str, *, as_of: str | None = None
) -> list[Row]:
    """Sweep: escalate every live alert past its response deadline."""
    reference = date_or_today(as_of, "as_of")
    escalated: list[Row] = []
    with store.mutate(actor) as conn:
        live = store.all(
            "SELECT * FROM water_alerts"
            " WHERE status IN ('open', 'acknowledged') ORDER BY id"
        )
        for alert in live:
            breach = _breached(alert, reference)
            if breach is None:
                continue
            due = (
                ack_due_on(alert) if breach == "acknowledge" else resolve_due_on(alert)
            )
            if _escalate_row(
                store,
                conn,
                actor,
                alert,
                reason=f"{breach} deadline {due} breached" f" ({alert['severity']})",
                on=reference,
            ):
                escalated.append(_get_alert(store, int(alert["id"])))
    return [_decorate(row, reference) for row in escalated]


def due_alerts(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Live alerts at or past their acknowledgement/resolve deadline."""
    reference = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT * FROM water_alerts"
        " WHERE status IN ('open', 'acknowledged')"
        " ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, id"
    )
    due = []
    for row in rows:
        decorated = _decorate(row, reference)
        deadline = (
            decorated["ack_due_on"]
            if row["status"] == "open"
            else decorated["resolve_due_on"]
        )
        if str(deadline) <= reference:
            due.append(decorated)
    return due


def alert_report(store: Store, *, as_of: str | None = None) -> Row:
    reference = date_or_today(as_of, "as_of")
    alerts = store.all("SELECT * FROM water_alerts ORDER BY id")
    by_status = {status: 0 for status in ALERT_STATUSES}
    by_severity = {"warning": 0, "critical": 0}
    live_by_parameter: dict[str, int] = {}
    live_by_tank: dict[str, int] = {}
    escalated_live = 0
    unassigned_live = 0
    breached_live = 0
    ack_days: list[int] = []
    ack_on_time = 0
    resolve_days: list[int] = []
    resolve_on_time = 0
    for alert in alerts:
        by_status[str(alert["status"])] += 1
        by_severity[str(alert["severity"])] += 1
        if alert["status"] in ("open", "acknowledged"):
            parameter = str(alert["parameter"])
            tank = str(alert["tank_code"])
            live_by_parameter[parameter] = live_by_parameter.get(parameter, 0) + 1
            live_by_tank[tank] = live_by_tank.get(tank, 0) + 1
            if int(alert.get("escalation_level") or 0) > 0:
                escalated_live += 1
            if not alert.get("assigned_keeper_code"):
                unassigned_live += 1
            if _breached(alert, reference):
                breached_live += 1
        if alert.get("acknowledged_at"):
            acked_on = str(alert["acknowledged_at"])[:10]
            ack_days.append(days_between(_alert_date(alert), acked_on))
            if acked_on <= ack_due_on(alert):
                ack_on_time += 1
        if alert["status"] == "resolved" and alert.get("resolved_at"):
            resolved_on = str(alert["resolved_at"])[:10]
            resolve_days.append(days_between(_alert_date(alert), resolved_on))
            if resolved_on <= resolve_due_on(alert):
                resolve_on_time += 1
    return {
        "as_of": reference,
        "alerts": len(alerts),
        "by_status": by_status,
        "by_severity": by_severity,
        "live": by_status["open"] + by_status["acknowledged"],
        "live_by_parameter": live_by_parameter,
        "live_by_tank": live_by_tank,
        "escalated_live": escalated_live,
        "unassigned_live": unassigned_live,
        "breached_live": breached_live,
        "ack_sla_percent": (
            round(100.0 * ack_on_time / len(ack_days), 1) if ack_days else None
        ),
        "resolve_sla_percent": (
            round(100.0 * resolve_on_time / len(resolve_days), 1)
            if resolve_days
            else None
        ),
        "median_days_to_ack": median(ack_days),
        "median_days_to_resolve": median(resolve_days),
    }
