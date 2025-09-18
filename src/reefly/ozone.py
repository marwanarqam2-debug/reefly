"""Ozone and ORP control: dosing, residual safety, interlock trips.

Ozone polishes water and kills pathogens, and it is also a toxic
oxidant that must never reach the animals or the gallery air. This
module runs ozone as a safety-instrumented system, not a dial:

* **A system per tank, with a band.** Each ozone system records its
  generator capacity, contactor volume, whether carbon polishing
  follows the contactor, and the target ORP (oxidation-reduction
  potential) band. A band outside the plausible aquarium range, or
  a system without carbon polishing on an occupied tank, is refused
  at registration: residual ozone needs somewhere to die.
* **Readings judge dose and residual together.** A reading records
  ORP, residual ozone after the contactor, and generator dose. Dose
  over generator capacity is refused; dose per tank volume is
  computed. Residual over the safety limit, or ORP far over the
  band, trips the system in the same transaction -- status becomes
  tripped, an incident opens, and further dose readings are refused
  until restart. The trip is a state, not a log line.
* **Interlocks are tested, and tests gate restart.** Monthly
  interlock tests check the flow switch, residual sensor, carbon
  bed and vent-gas destruct unit; any failure is recorded as a
  failed test and trips a running system. Restarting a tripped
  system requires a recorded cause, a passed interlock test since
  the trip, a safe residual reading since the trip, and approval by
  a senior-keeper, manager or vet-tech who is not the person who
  recorded the tripping reading.
* **Standby and maintenance are explicit.** A system can be put on
  standby or into maintenance and returned to running; a tripped
  system cannot sneak back through those doors. Decommissioning is
  final. The due list names systems overdue an interlock test,
  tripped systems, stale readings on running systems, and occupied
  marine tanks with no ozone cover where one is expected by policy
  of record -- here, simply reported for the duty manager.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

#: Plausible ORP band bounds for aquarium ozone control, mV.
ORP_MIN_MV = 200.0
ORP_MAX_MV = 500.0
#: Residual ozone after the contactor: safe at or under, trip over.
RESIDUAL_SAFE_MG_L = 0.05
RESIDUAL_TRIP_MG_L = 0.10
#: ORP this far over the band top trips the system.
ORP_TRIP_OVER_MV = 50.0
INTERLOCK_TEST_DAYS = 30
READING_STALE_DAYS = 7
APPROVER_ROLES = ("senior-keeper", "manager", "vet-tech")
STATUSES = ("running", "standby", "tripped", "maintenance", "decommissioned")
#: Allowed manual status moves; tripped exits only via restart.
_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "running": ("standby", "maintenance", "decommissioned"),
    "standby": ("running", "maintenance", "decommissioned"),
    "maintenance": ("standby", "decommissioned"),
    "tripped": ("decommissioned",),
    "decommissioned": (),
}


def _system_row(store: Store, code: str) -> Row:
    code = validate_code(code, "system code")
    row = store.one("SELECT * FROM ozone_systems WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"ozone system {code} does not exist",
            code="system_not_found",
        )
    return row


def _decorate(store: Store, row: Row) -> Row:
    row = dict(row)
    latest = store.one(
        "SELECT read_on, orp_mv, residual_mg_l, verdict"
        " FROM ozone_readings WHERE system_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_read_on"] = latest["read_on"] if latest else None
    row["last_orp_mv"] = latest["orp_mv"] if latest else None
    row["last_residual_mg_l"] = latest["residual_mg_l"] if latest else None
    row["last_verdict"] = latest["verdict"] if latest else None
    test = store.one(
        "SELECT tested_on, passed FROM ozone_interlock_tests"
        " WHERE system_code = ? ORDER BY tested_on DESC, id DESC"
        " LIMIT 1",
        (row["code"],),
    )
    row["last_interlock_test_on"] = test["tested_on"] if test else None
    row["last_interlock_passed"] = bool(test["passed"]) if test else None
    base = str(test["tested_on"]) if test else str(row["installed_on"])
    row["next_interlock_test_due_on"] = add_days(base, INTERLOCK_TEST_DAYS)
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM ozone_incidents"
            " WHERE system_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_system(store: Store, code: str) -> Row:
    result = _decorate(store, _system_row(store, code))
    result["readings"] = list_readings(store, system_code=code, limit=20)
    result["incidents"] = list_incidents(store, system_code=code)
    return result


def create_system(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    capacity_g_h: float,
    contactor_litres: float,
    orp_min_mv: float = 300.0,
    orp_max_mv: float = 400.0,
    carbon_polishing: bool = True,
    installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "system code")
    capacity = validate_float(capacity_g_h, "capacity_g_h", minimum=0.01, maximum=500)
    contactor = validate_float(
        contactor_litres, "contactor_litres", minimum=1, maximum=1_000_000
    )
    orp_min = validate_float(orp_min_mv, "orp_min_mv", minimum=0, maximum=1000)
    orp_max = validate_float(orp_max_mv, "orp_max_mv", minimum=0, maximum=1000)
    if orp_min >= orp_max:
        raise ValidationError(
            "the ORP band minimum must sit under its maximum",
            code="orp_band_inverted",
        )
    if orp_min < ORP_MIN_MV or orp_max > ORP_MAX_MV:
        raise ValidationError(
            f"an aquarium ORP band sits inside {ORP_MIN_MV:g}-"
            f"{ORP_MAX_MV:g} mV; {orp_min:g}-{orp_max:g} mV is"
            " either no oxidation or a steriliser with livestock in it",
            code="orp_band_implausible",
        )
    installed = date_or_today(installed_on, "installed_on")
    if installed > today_iso():
        raise ValidationError(
            "a system cannot be installed in the future",
            code="installed_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        if conn.execute(
            "SELECT code FROM ozone_systems WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"ozone system {code} already exists",
                code="system_exists",
            )
        residents = conn.execute(
            "SELECT COUNT(*) FROM specimens WHERE tank_code = ?"
            " AND status IN ('resident', 'quarantine')",
            (tank["code"],),
        ).fetchone()
        if not carbon_polishing and residents and int(residents[0]):
            raise ConflictError(
                f"{tank['code']} holds animals and this system has no"
                " carbon polishing; residual ozone would reach the"
                " residents",
                code="carbon_polishing_required",
            )
        # Dose sanity: capacity against tank volume. Over roughly
        # 0.5 mg/L/h of tank volume the generator is oversized for
        # anything but a contactor loop, and mis-dosing gets lethal.
        dose_mg_l_h = capacity * 1000.0 / float(tank["volume_litres"])
        if dose_mg_l_h > 0.5:
            raise ValidationError(
                f"{capacity:g} g/h on a {float(tank['volume_litres']):g} L"
                f" tank is {dose_mg_l_h:.2f} mg/L/h at full output,"
                " over the 0.5 screening ceiling",
                code="generator_oversized",
            )
        conn.execute(
            "INSERT INTO ozone_systems (code, tank_code,"
            " capacity_g_h, contactor_litres, carbon_polishing,"
            " orp_min_mv, orp_max_mv, status, installed_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'standby', ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                capacity,
                contactor,
                1 if carbon_polishing else 0,
                orp_min,
                orp_max,
                installed,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "ozone_system_registered",
            "ozone_system",
            code,
            f"{tank['code']} {capacity:g} g/h, ORP {orp_min:g}-"
            f"{orp_max:g} mV, carbon polishing"
            f" {'yes' if carbon_polishing else 'no'}",
        )
    return get_system(store, code)


def list_systems(
    store: Store, *, tank_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    sql = "SELECT * FROM ozone_systems"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tank_code, code"
    return [_decorate(store, row) for row in store.all(sql, tuple(params))]


def set_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        system = _system_row(store, code)
        current = str(system["status"])
        if status == current:
            raise ConflictError(
                f"system {system['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            raise ConflictError(
                f"a {current} system cannot move to {status} directly"
                + (
                    "; a tripped system restarts through the restart" " gates"
                    if current == "tripped"
                    else ""
                ),
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE ozone_systems SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), system["code"]),
        )
        store.audit(
            conn,
            actor,
            "ozone_status",
            "ozone_system",
            str(system["code"]),
            f"{current} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_system(store, code)


def _trip(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    system: Row,
    *,
    on: str,
    cause: str,
    reading_id: int | None,
) -> int:
    conn.execute(
        "UPDATE ozone_systems SET status = 'tripped', updated_at = ?" " WHERE code = ?",
        (now_iso(), system["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO ozone_incidents (system_code, tank_code,"
        " tripped_on, cause, reading_id, status, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (
            system["code"],
            system["tank_code"],
            on,
            cause,
            reading_id,
            now_iso(),
            now_iso(),
        ),
    )
    incident_id = int(cursor.lastrowid or 0)
    store.audit(
        conn,
        actor,
        "ozone_tripped",
        "ozone_system",
        str(system["code"]),
        f"incident {incident_id}: {cause}",
    )
    return incident_id


def record_reading(
    store: Store,
    actor: str,
    system_code: str,
    *,
    orp_mv: float,
    residual_mg_l: float,
    dose_g_h: float = 0.0,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    orp = validate_float(orp_mv, "orp_mv", minimum=0, maximum=1000)
    residual = validate_float(residual_mg_l, "residual_mg_l", minimum=0, maximum=10)
    dose = validate_float(dose_g_h, "dose_g_h", minimum=0, maximum=500)
    day = date_or_today(read_on, "read_on")
    if day > today_iso():
        raise ValidationError(
            "a reading cannot be dated in the future",
            code="read_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        system = _system_row(store, system_code)
        if system["status"] == "decommissioned":
            raise ConflictError(
                f"system {system['code']} is decommissioned",
                code="system_decommissioned",
            )
        if dose > float(system["capacity_g_h"]):
            raise ValidationError(
                f"dose {dose:g} g/h exceeds generator capacity"
                f" {float(system['capacity_g_h']):g} g/h",
                code="dose_over_capacity",
            )
        if system["status"] == "tripped" and dose > 0:
            raise ConflictError(
                f"system {system['code']} is tripped; a dosing"
                " reading is refused until restart -- record a"
                " zero-dose residual check instead",
                code="system_tripped",
            )
        if system["status"] in ("standby", "maintenance") and dose > 0:
            raise ConflictError(
                f"system {system['code']} is {system['status']} but"
                " the reading shows it dosing; set it running first",
                code="dose_while_not_running",
            )
        tank = get_tank(store, str(system["tank_code"]))
        dose_mg_l_h = round(dose * 1000.0 / float(tank["volume_litres"]), 4)
        reasons: list[str] = []
        if residual > RESIDUAL_TRIP_MG_L:
            reasons.append(
                f"residual ozone {residual:g} mg/L over the"
                f" {RESIDUAL_TRIP_MG_L:g} trip limit"
            )
        if orp > float(system["orp_max_mv"]) + ORP_TRIP_OVER_MV:
            reasons.append(
                f"ORP {orp:g} mV is over {ORP_TRIP_OVER_MV:g} mV"
                f" above the band top {float(system['orp_max_mv']):g}"
            )
        if reasons:
            verdict = "trip"
        elif residual > RESIDUAL_SAFE_MG_L:
            verdict = "residual-high"
        elif orp < float(system["orp_min_mv"]):
            verdict = "orp-low"
        elif orp > float(system["orp_max_mv"]):
            verdict = "orp-high"
        else:
            verdict = "in-band"
        cursor = conn.execute(
            "INSERT INTO ozone_readings (system_code, read_on,"
            " read_by, orp_mv, residual_mg_l, dose_g_h,"
            " dose_mg_l_h, verdict, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                system["code"],
                day,
                actor,
                orp,
                residual,
                dose,
                dose_mg_l_h,
                verdict,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        incident_id: int | None = None
        if verdict == "trip" and system["status"] != "tripped":
            incident_id = _trip(
                conn,
                store,
                actor,
                system,
                on=day,
                cause="; ".join(reasons),
                reading_id=reading_id,
            )
        store.audit(
            conn,
            actor,
            "ozone_reading",
            "ozone_system",
            str(system["code"]),
            f"ORP {orp:g} mV, residual {residual:g} mg/L,"
            f" dose {dose:g} g/h: {verdict}",
        )
    row = store.one("SELECT * FROM ozone_readings WHERE id = ?", (reading_id,))
    result = dict(row or {})
    result["incident_id"] = incident_id
    result["system_status"] = str(_system_row(store, system_code)["status"])
    return result


def list_readings(
    store: Store, *, system_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if system_code is not None:
        clauses.append("system_code = ?")
        params.append(validate_code(system_code, "system code"))
    sql = "SELECT * FROM ozone_readings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY read_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def record_interlock_test(
    store: Store,
    actor: str,
    system_code: str,
    *,
    flow_switch: bool,
    residual_sensor: bool,
    carbon_bed: bool,
    vent_destruct: bool,
    tested_on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(tested_on, "tested_on")
    if day > today_iso():
        raise ValidationError(
            "a test cannot be dated in the future",
            code="tested_in_future",
        )
    notes = optional_text(notes, "notes")
    checks = {
        "flow-switch": flow_switch,
        "residual-sensor": residual_sensor,
        "carbon-bed": carbon_bed,
        "vent-destruct": vent_destruct,
    }
    failed = [name for name, ok in checks.items() if not ok]
    passed = not failed
    with store.mutate(actor) as conn:
        system = _system_row(store, system_code)
        if system["status"] == "decommissioned":
            raise ConflictError(
                f"system {system['code']} is decommissioned",
                code="system_decommissioned",
            )
        cursor = conn.execute(
            "INSERT INTO ozone_interlock_tests (system_code,"
            " tested_on, tested_by, flow_switch, residual_sensor,"
            " carbon_bed, vent_destruct, passed, failed_checks,"
            " notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                system["code"],
                day,
                actor,
                1 if flow_switch else 0,
                1 if residual_sensor else 0,
                1 if carbon_bed else 0,
                1 if vent_destruct else 0,
                1 if passed else 0,
                ",".join(failed),
                notes,
                now_iso(),
            ),
        )
        test_id = int(cursor.lastrowid or 0)
        incident_id: int | None = None
        if not passed and system["status"] == "running":
            incident_id = _trip(
                conn,
                store,
                actor,
                system,
                on=day,
                cause="interlock test failed: " + ", ".join(failed),
                reading_id=None,
            )
        store.audit(
            conn,
            actor,
            "ozone_interlock_test",
            "ozone_system",
            str(system["code"]),
            "passed" if passed else f"failed: {', '.join(failed)}",
        )
    row = store.one("SELECT * FROM ozone_interlock_tests WHERE id = ?", (test_id,))
    result = dict(row or {})
    result["passed"] = bool(result.get("passed"))
    result["incident_id"] = incident_id
    return result


def list_incidents(
    store: Store, *, system_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if system_code is not None:
        clauses.append("system_code = ?")
        params.append(validate_code(system_code, "system code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM ozone_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tripped_on, id"
    return store.all(sql, tuple(params))


def restart_system(
    store: Store,
    actor: str,
    system_code: str,
    *,
    cause: str,
    approver: str,
    restarted_on: str | None = None,
) -> Row:
    cause = validate_text(cause, "cause", max_len=500)
    day = date_or_today(restarted_on, "restarted_on")
    if day > today_iso():
        raise ValidationError(
            "a restart cannot be dated in the future",
            code="restarted_in_future",
        )
    with store.mutate(actor) as conn:
        system = _system_row(store, system_code)
        if system["status"] != "tripped":
            raise ConflictError(
                f"system {system['code']} is {system['status']}," " not tripped",
                code="system_not_tripped",
            )
        incident = conn.execute(
            "SELECT id, tripped_on, reading_id FROM ozone_incidents"
            " WHERE system_code = ? AND status = 'open'"
            " ORDER BY id DESC LIMIT 1",
            (system["code"],),
        ).fetchone()
        if incident is None:  # pragma: no cover - trip always opens one
            raise ConflictError(
                "no open incident to restart from",
                code="incident_missing",
            )
        tripped_on = str(incident[1])
        if day < tripped_on:
            raise ValidationError(
                "a restart cannot predate the trip",
                code="restarted_before_trip",
            )
        keeper_row = keepers.require_active_keeper(
            store, approver, "ozone restart approval"
        )
        keeper = (str(keeper_row["code"]), str(keeper_row["role"]))
        if keeper[1] not in APPROVER_ROLES:
            raise ConflictError(
                f"keeper {keeper[0]} is a {keeper[1]}; restart"
                " needs an active senior-keeper, manager or"
                " vet-tech",
                code="approver_role",
            )
        if incident[2] is not None:
            tripper = conn.execute(
                "SELECT read_by FROM ozone_readings WHERE id = ?",
                (incident[2],),
            ).fetchone()
            if tripper and str(tripper[0]).upper() == str(keeper[0]):
                raise ConflictError(
                    "the keeper who recorded the tripping reading"
                    " cannot approve the restart",
                    code="approver_is_tripper",
                )
        test = conn.execute(
            "SELECT COUNT(*) FROM ozone_interlock_tests"
            " WHERE system_code = ? AND passed = 1"
            " AND tested_on >= ?",
            (system["code"], tripped_on),
        ).fetchone()
        if not test or int(test[0]) == 0:
            raise ConflictError(
                "no passed interlock test since the trip on"
                f" {tripped_on}; prove the interlocks before"
                " restarting",
                code="interlock_test_required",
            )
        safe = conn.execute(
            "SELECT COUNT(*) FROM ozone_readings"
            " WHERE system_code = ? AND read_on >= ?"
            " AND residual_mg_l <= ? AND dose_g_h = 0",
            (system["code"], tripped_on, RESIDUAL_SAFE_MG_L),
        ).fetchone()
        if not safe or int(safe[0]) == 0:
            raise ConflictError(
                "no safe zero-dose residual reading since the trip;"
                " prove the water is clear of ozone first",
                code="safe_reading_required",
            )
        conn.execute(
            "UPDATE ozone_incidents SET status = 'closed',"
            " root_cause = ?, restarted_on = ?, approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (cause, day, keeper[0], now_iso(), incident[0]),
        )
        conn.execute(
            "UPDATE ozone_systems SET status = 'running',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), system["code"]),
        )
        store.audit(
            conn,
            actor,
            "ozone_restarted",
            "ozone_system",
            str(system["code"]),
            f"incident {incident[0]} closed, approved by" f" {keeper[0]}: {cause}",
        )
    return get_system(store, system_code)


def dose_plan(
    store: Store,
    system_code: str,
    *,
    current_orp_mv: float | None = None,
) -> Row:
    """Suggest a generator dose from the ORP deficit.

    The plan targets the middle of the system's band. The suggested
    dose scales with how far current ORP sits under that target --
    a tenth of generator capacity per 25 mV of deficit -- and is
    then capped twice: by generator capacity, and by the
    0.5 mg/L/h tank-volume screening ceiling used at registration.
    A system already at or over target plans zero dose; a tripped
    system plans nothing at all, because the next step there is
    the restart gates, not a number.
    """
    system = _system_row(store, system_code)
    if system["status"] == "tripped":
        raise ConflictError(
            f"system {system['code']} is tripped; clear the restart"
            " gates before planning a dose",
            code="system_tripped",
        )
    if system["status"] == "decommissioned":
        raise ConflictError(
            f"system {system['code']} is decommissioned",
            code="system_decommissioned",
        )
    if current_orp_mv is None:
        latest = store.one(
            "SELECT orp_mv FROM ozone_readings WHERE system_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (system["code"],),
        )
        if latest is None:
            raise ConflictError(
                f"system {system['code']} has no readings; measure"
                " ORP before planning a dose against it",
                code="reading_required",
            )
        current = float(latest["orp_mv"])
    else:
        current = validate_float(
            current_orp_mv, "current_orp_mv", minimum=0, maximum=1000
        )
    tank = get_tank(store, str(system["tank_code"]))
    target = (float(system["orp_min_mv"]) + float(system["orp_max_mv"])) / 2
    deficit = max(0.0, target - current)
    capacity = float(system["capacity_g_h"])
    uncapped = capacity * (deficit / 25.0) * 0.1
    volume_cap = 0.5 * float(tank["volume_litres"]) / 1000.0
    suggested = min(uncapped, capacity, volume_cap)
    contactor_turnover = (
        round(float(tank["volume_litres"]) / float(system["contactor_litres"]), 1)
        if float(system["contactor_litres"])
        else None
    )
    return {
        "system_code": system["code"],
        "tank_code": system["tank_code"],
        "status": system["status"],
        "current_orp_mv": current,
        "target_orp_mv": target,
        "deficit_mv": round(deficit, 1),
        "suggested_dose_g_h": round(suggested, 3),
        "suggested_dose_mg_l_h": round(
            suggested * 1000.0 / float(tank["volume_litres"]), 4
        ),
        "capacity_g_h": capacity,
        "volume_cap_g_h": round(volume_cap, 3),
        "capped_by": (
            "volume"
            if suggested == volume_cap and uncapped > volume_cap
            else "capacity"
            if suggested == capacity and uncapped > capacity
            else "deficit"
        ),
        "contactor_turnovers_per_tank_volume": contactor_turnover,
        "carbon_polishing": bool(system["carbon_polishing"]),
    }


def ozone_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    systems = [
        _decorate(store, row)
        for row in store.all(
            "SELECT * FROM ozone_systems"
            " WHERE status != 'decommissioned' ORDER BY code"
        )
    ]
    overdue_tests = []
    stale_readings = []
    for system in systems:
        overdue = days_between(str(system["next_interlock_test_due_on"]), day)
        if overdue > 0:
            overdue_tests.append(
                {
                    "system_code": system["code"],
                    "tank_code": system["tank_code"],
                    "due_on": system["next_interlock_test_due_on"],
                    "days_overdue": overdue,
                }
            )
        if system["status"] == "running":
            last = system["last_read_on"]
            if last is None or days_between(str(last), day) > READING_STALE_DAYS:
                stale_readings.append(
                    {
                        "system_code": system["code"],
                        "tank_code": system["tank_code"],
                        "last_read_on": last,
                    }
                )
    return {
        "as_of": day,
        "tripped_systems": [
            {
                "system_code": s["code"],
                "tank_code": s["tank_code"],
                "open_incidents": s["open_incidents"],
            }
            for s in systems
            if s["status"] == "tripped"
        ],
        "overdue_interlock_tests": overdue_tests,
        "stale_readings": stale_readings,
        "open_incidents": list_incidents(store, status="open"),
    }


def ozone_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    readings = (
        store.one(
            "SELECT COUNT(*) AS readings,"
            " COALESCE(SUM(verdict = 'in-band'), 0) AS in_band,"
            " COALESCE(SUM(verdict = 'trip'), 0) AS trips,"
            " COALESCE(SUM(verdict = 'residual-high'), 0)"
            "   AS residual_high"
            " FROM ozone_readings"
        )
        or {}
    )
    total = int(readings.get("readings") or 0)
    tests = (
        store.one(
            "SELECT COUNT(*) AS tests,"
            " COALESCE(SUM(passed), 0) AS passed"
            " FROM ozone_interlock_tests"
        )
        or {}
    )
    test_total = int(tests.get("tests") or 0)
    systems = list_systems(store)
    due = ozone_due(store, as_of=day)
    return {
        "as_of": day,
        "systems": len([s for s in systems if s["status"] != "decommissioned"]),
        "running": len([s for s in systems if s["status"] == "running"]),
        "tripped": len([s for s in systems if s["status"] == "tripped"]),
        "readings": total,
        "in_band_percent": (
            percent(int(readings.get("in_band") or 0), total) if total else None
        ),
        "trip_readings": int(readings.get("trips") or 0),
        "residual_high_readings": int(readings.get("residual_high") or 0),
        "interlock_tests": test_total,
        "interlock_pass_percent": (
            percent(int(tests.get("passed") or 0), test_total) if test_total else None
        ),
        "open_incidents": len(due["open_incidents"]),
        "overdue_interlock_tests": len(due["overdue_interlock_tests"]),
        "stale_readings": len(due["stale_readings"]),
    }
