"""UV sterilization dose control: ageing lamps, fouling, interlocks.

Ultraviolet units are sold by a headline flow, but the dose the
water actually receives drifts every day the lamp ages and the
quartz sleeve fouls. This module manages delivered dose, not the
nameplate:

* **A unit per tank, sized against a dose class.** Each unit
  records lamp count and watts, chamber volume, minimum safe flow,
  ballast type, whether a quartz sleeve and pre-filtration are
  fitted, and a target dose class -- clarifying (~30 mJ/cm2),
  disinfection for bacteria and viruses (~60), or protozoa and
  parasites (~120). A unit whose best possible dose at its minimum
  flow cannot reach its class is refused at registration, as is a
  protozoa-class unit without pre-filtration (turbidity shields
  pathogens from the light) and a manufacturer rated flow the
  physics cannot support at end of lamp life.
* **Dose is computed, then frozen on the reading.** Delivered dose
  scales with total lamp watts, lamp-output ageing (100% new
  decaying linearly to 70% at rated lamp life), sleeve fouling
  (decaying since the last cleaning, fastest in marine water and
  twice as fast without a quartz sleeve), and water UV
  transmittance, and inversely with flow. The calibration anchor
  is explicit: 40 W of lamp at 1,000 l/h, new and clean at 90%
  UVT, delivers 90 mJ/cm2. Every reading freezes its factors,
  computed dose and verdict -- meets, marginal (within 20% under
  target) or under-dosed -- so history never rewrites itself when
  the lamp is later replaced.
* **Under-dosing occupied water is a state, not a log line.** An
  under-dosed reading on a tank holding animals degrades the unit
  and opens an incident in the same transaction. Recovery needs a
  meets-target reading after a corrective action -- a sleeve
  cleaning, a lamp replacement, or a demonstrable flow reduction
  from the under-dosed reading. A lucky high-UVT day alone does
  not clear it.
* **No flow with lamps on trips the unit.** A reading with lamps
  lit under the minimum flow overheats the chamber, so it trips
  the unit and opens an incident; lamps-on readings are refused
  until restart. Restart requires a recorded cause, a safe
  lamps-off reading at or over minimum flow since the trip, and
  approval by a senior-keeper, manager or vet-tech who did not
  record the tripping reading.
* **Lamp hours are a counter, and mercury is hazardous waste.**
  The hours counter only moves forward (a backwards counter is
  refused unless a lamp replacement reset it) and cannot claim
  more hours than the calendar allows. Replacing lamps resets the
  counter and requires the old lamps' hazardous-waste disposal
  reference; lamps are never swapped on a running or tripped unit.
* **Plans project the drift.** The dose plan gives the maximum
  flow that still meets target at today's ageing, fouling and
  UVT, and the date dose falls under target at the current flow
  as the lamp ages and the sleeve fouls. The due list names lamps
  near or past rated life, overdue sleeve cleanings, degraded and
  tripped units, stale readings, occupied tanks with no UV cover,
  and units projected to have drifted under target since their
  last reading.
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

#: Target dose classes, mJ/cm2. Clarifying suppresses green water;
#: disinfection covers most bacteria and viruses; protozoa and
#: parasite stages (e.g. Cryptocaryon theronts) need the high band.
TARGET_CLASSES: dict[str, float] = {
    "clarifying": 30.0,
    "disinfection": 60.0,
    "protozoa": 120.0,
}
#: Dose calibration anchor: this many watts at this flow, new lamp,
#: clean sleeve, reference UVT, delivers the reference dose.
REFERENCE_WATTS = 40.0
REFERENCE_FLOW_LPH = 1000.0
REFERENCE_DOSE_MJ_CM2 = 90.0
REFERENCE_UVT_PERCENT = 90.0
#: Lamp output at rated life, as a fraction of new output.
END_OF_LIFE_OUTPUT = 0.70
#: Output floor for lamps run far past rated life.
MIN_OUTPUT_FACTOR = 0.40
#: Sleeve fouling floor, however long cleaning is neglected.
MIN_FOULING_FACTOR = 0.50
#: Fouling decay per day since cleaning, by salinity class.
FOULING_RATE_PER_DAY: dict[str, float] = {
    "marine": 0.01,
    "brackish": 0.006,
    "fresh": 0.003,
}
#: Sleeve-cleaning interval in days, by salinity class.
CLEANING_INTERVAL_DAYS: dict[str, int] = {
    "marine": 30,
    "brackish": 45,
    "fresh": 90,
}
#: A dose at or over this fraction of target is marginal, not under.
MARGINAL_FRACTION = 0.8
READING_STALE_DAYS = 7
APPROVER_ROLES = ("senior-keeper", "manager", "vet-tech")
BALLAST_TYPES = ("electronic", "magnetic")
STATUSES = (
    "running",
    "standby",
    "degraded",
    "tripped",
    "maintenance",
    "decommissioned",
)
#: Allowed manual status moves. Degraded exits only through a
#: corrective action plus a meets-target reading; tripped exits
#: only through the restart gates.
_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "running": ("standby", "maintenance", "decommissioned"),
    "standby": ("running", "maintenance", "decommissioned"),
    "degraded": ("decommissioned",),
    "tripped": ("decommissioned",),
    "maintenance": ("standby", "decommissioned"),
    "decommissioned": (),
}


def lamp_age_factor(lamp_hours: float, rated_life_hours: int) -> float:
    """Lamp output fraction: 1.0 new, 0.70 at rated life, floored."""
    decay = (1.0 - END_OF_LIFE_OUTPUT) * lamp_hours / rated_life_hours
    return round(max(MIN_OUTPUT_FACTOR, 1.0 - decay), 4)


def fouling_factor(
    days_since_cleaning: int, salinity_class: str, quartz_sleeve: bool
) -> float:
    """Sleeve transmission fraction after days without cleaning."""
    rate = FOULING_RATE_PER_DAY[salinity_class]
    if not quartz_sleeve:
        rate *= 2
    return round(max(MIN_FOULING_FACTOR, 1.0 - rate * max(0, days_since_cleaning)), 4)


def delivered_dose(
    *,
    total_watts: float,
    flow_lph: float,
    age_factor: float,
    fouling: float,
    uvt_percent: float,
) -> float:
    """Delivered UV dose in mJ/cm2 at the stated conditions."""
    if flow_lph <= 0:
        return 0.0
    dose = (
        REFERENCE_DOSE_MJ_CM2
        * (total_watts / REFERENCE_WATTS)
        * (REFERENCE_FLOW_LPH / flow_lph)
        * age_factor
        * fouling
        * (uvt_percent / REFERENCE_UVT_PERCENT)
    )
    return round(dose, 2)


def _unit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "unit code")
    row = store.one("SELECT * FROM uv_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"UV unit {code} does not exist",
            code="unit_not_found",
        )
    return row


def _tank_salinity(store: Store, unit: Row) -> str:
    return str(get_tank(store, str(unit["tank_code"]))["salinity_class"])


def _cleaning_interval(unit: Row, salinity_class: str) -> int:
    interval = CLEANING_INTERVAL_DAYS[salinity_class]
    if not unit["quartz_sleeve"]:
        interval //= 2
    return interval


def _factors_on(
    store: Store, unit: Row, *, on: str, lamp_hours: float
) -> tuple[float, float]:
    salinity = _tank_salinity(store, unit)
    age = lamp_age_factor(lamp_hours, int(unit["rated_lamp_life_hours"]))
    fouling = fouling_factor(
        days_between(str(unit["last_sleeve_cleaned_on"]), on),
        salinity,
        bool(unit["quartz_sleeve"]),
    )
    return age, fouling


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    salinity = _tank_salinity(store, row)
    row["salinity_class"] = salinity
    row["total_lamp_watts"] = round(
        int(row["lamp_count"]) * float(row["lamp_watts_each"]), 1
    )
    row["lamp_age_factor"] = lamp_age_factor(
        float(row["lamp_hours"]), int(row["rated_lamp_life_hours"])
    )
    row["fouling_factor"] = fouling_factor(
        days_between(str(row["last_sleeve_cleaned_on"]), day),
        salinity,
        bool(row["quartz_sleeve"]),
    )
    row["lamp_life_percent"] = percent(
        float(row["lamp_hours"]), float(row["rated_lamp_life_hours"])
    )
    row["next_sleeve_cleaning_due_on"] = add_days(
        str(row["last_sleeve_cleaned_on"]),
        _cleaning_interval(row, salinity),
    )
    # Flow at which the unit, at end of lamp life with a clean
    # sleeve at design UVT, delivers exactly its target dose.
    row["rated_flow_eol_lph"] = round(
        REFERENCE_DOSE_MJ_CM2
        * (row["total_lamp_watts"] / REFERENCE_WATTS)
        * REFERENCE_FLOW_LPH
        * END_OF_LIFE_OUTPUT
        * (float(row["design_uvt_percent"]) / REFERENCE_UVT_PERCENT)
        / float(row["target_dose_mj_cm2"]),
        1,
    )
    latest = store.one(
        "SELECT read_on, flow_lph, uvt_percent, delivered_dose_mj_cm2,"
        " verdict FROM uv_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_read_on"] = latest["read_on"] if latest else None
    row["last_flow_lph"] = latest["flow_lph"] if latest else None
    row["last_uvt_percent"] = latest["uvt_percent"] if latest else None
    row["last_delivered_dose_mj_cm2"] = (
        latest["delivered_dose_mj_cm2"] if latest else None
    )
    row["last_verdict"] = latest["verdict"] if latest else None
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM uv_incidents"
            " WHERE unit_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_unit(store: Store, code: str) -> Row:
    result = _decorate(store, _unit_row(store, code))
    result["readings"] = list_readings(store, unit_code=code, limit=20)
    result["events"] = list_events(store, unit_code=code)
    result["incidents"] = list_incidents(store, unit_code=code)
    return result


def create_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    lamp_count: int,
    lamp_watts_each: float,
    chamber_litres: float,
    min_flow_lph: float,
    target_class: str = "disinfection",
    pre_filtration: bool = False,
    quartz_sleeve: bool = True,
    ballast_type: str = "electronic",
    rated_lamp_life_hours: int = 9000,
    rated_flow_lph: float | None = None,
    design_uvt_percent: float = REFERENCE_UVT_PERCENT,
    installed_on: str | None = None,
    lamp_installed_on: str | None = None,
    sleeve_cleaned_on: str | None = None,
    initial_lamp_hours: float = 0.0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "unit code")
    lamps = validate_int(lamp_count, "lamp_count", minimum=1, maximum=64)
    watts = validate_float(lamp_watts_each, "lamp_watts_each", minimum=1, maximum=1000)
    chamber = validate_float(
        chamber_litres, "chamber_litres", minimum=0.5, maximum=100_000
    )
    min_flow = validate_float(
        min_flow_lph, "min_flow_lph", minimum=1, maximum=10_000_000
    )
    target_class = validate_choice(target_class, tuple(TARGET_CLASSES), "target_class")
    ballast = validate_choice(ballast_type, BALLAST_TYPES, "ballast_type")
    rated_life = validate_int(
        rated_lamp_life_hours, "rated_lamp_life_hours", minimum=1000, maximum=30_000
    )
    rated_flow = (
        validate_float(rated_flow_lph, "rated_flow_lph", minimum=1, maximum=10_000_000)
        if rated_flow_lph is not None
        else None
    )
    design_uvt = validate_float(
        design_uvt_percent, "design_uvt_percent", minimum=10, maximum=100
    )
    lamp_hours = validate_float(
        initial_lamp_hours, "initial_lamp_hours", minimum=0, maximum=1_000_000
    )
    installed = date_or_today(installed_on, "installed_on")
    lamp_installed = date_or_today(lamp_installed_on or installed, "lamp_installed_on")
    cleaned = date_or_today(sleeve_cleaned_on or installed, "sleeve_cleaned_on")
    for label, day in (
        ("installed_on", installed),
        ("lamp_installed_on", lamp_installed),
        ("sleeve_cleaned_on", cleaned),
    ):
        if day > today_iso():
            raise ValidationError(
                f"{label} cannot be in the future",
                code="date_in_future",
            )
    if cleaned < installed:
        raise ValidationError(
            "the sleeve cannot have been cleaned before the unit" " was installed",
            code="cleaned_before_installed",
        )
    if lamp_hours > days_between(lamp_installed, today_iso()) * 24 + 24:
        raise ValidationError(
            f"{lamp_hours:g} lamp hours since {lamp_installed} is"
            " more hours than the calendar holds",
            code="counter_implausible",
        )
    if chamber < lamps * 1.0:
        raise ValidationError(
            f"a {chamber:g} L chamber cannot house {lamps} lamps"
            " with quartz sleeves; allow at least a litre per lamp",
            code="chamber_too_small",
        )
    target_dose = TARGET_CLASSES[target_class]
    total_watts = lamps * watts
    # Best case the unit will ever see: new lamps, clean sleeve,
    # design UVT, slowest safe flow. If that cannot reach the
    # class, no operating point can.
    max_dose = delivered_dose(
        total_watts=total_watts,
        flow_lph=min_flow,
        age_factor=1.0,
        fouling=1.0,
        uvt_percent=design_uvt,
    )
    if max_dose < target_dose:
        raise ValidationError(
            f"{lamps} x {watts:g} W at its minimum flow"
            f" {min_flow:g} l/h delivers at most {max_dose:g}"
            f" mJ/cm2, under the {target_class} target"
            f" {target_dose:g}; the unit is undersized for its class",
            code="unit_undersized",
        )
    if rated_flow is not None:
        eol_dose = delivered_dose(
            total_watts=total_watts,
            flow_lph=rated_flow,
            age_factor=END_OF_LIFE_OUTPUT,
            fouling=1.0,
            uvt_percent=design_uvt,
        )
        if eol_dose < target_dose * 0.9:
            raise ValidationError(
                f"a rated flow of {rated_flow:g} l/h delivers"
                f" {eol_dose:g} mJ/cm2 at end of lamp life, under"
                f" the {target_class} target {target_dose:g}; the"
                " rating is overstated for this class",
                code="rated_flow_overstated",
            )
    if target_class == "protozoa" and not pre_filtration:
        raise ConflictError(
            "a protozoa-class target needs pre-filtration recorded;"
            " turbidity shields parasite stages from the light and"
            " the computed dose would be fiction",
            code="pre_filtration_required",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        if conn.execute("SELECT code FROM uv_units WHERE code = ?", (code,)).fetchone():
            raise ConflictError(
                f"UV unit {code} already exists",
                code="unit_exists",
            )
        conn.execute(
            "INSERT INTO uv_units (code, tank_code, lamp_count,"
            " lamp_watts_each, chamber_litres, min_flow_lph,"
            " rated_flow_lph, target_class, target_dose_mj_cm2,"
            " pre_filtration, quartz_sleeve, ballast_type,"
            " rated_lamp_life_hours, design_uvt_percent, status,"
            " installed_on, lamp_installed_on, lamp_hours,"
            " last_sleeve_cleaned_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'standby', ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                lamps,
                watts,
                chamber,
                min_flow,
                rated_flow,
                target_class,
                target_dose,
                1 if pre_filtration else 0,
                1 if quartz_sleeve else 0,
                ballast,
                rated_life,
                design_uvt,
                installed,
                lamp_installed,
                lamp_hours,
                cleaned,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "uv_unit_registered",
            "uv_unit",
            code,
            f"{tank['code']} {lamps} x {watts:g} W, {target_class}"
            f" target {target_dose:g} mJ/cm2, min flow"
            f" {min_flow:g} l/h, pre-filtration"
            f" {'yes' if pre_filtration else 'no'}",
        )
    return get_unit(store, code)


def list_units(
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
    sql = "SELECT * FROM uv_units"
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
        unit = _unit_row(store, code)
        current = str(unit["status"])
        if status == current:
            raise ConflictError(
                f"unit {unit['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            hint = (
                "; a degraded unit recovers through a corrective"
                " action and a meets-target reading"
                if current == "degraded"
                else "; a tripped unit restarts through the restart gates"
                if current == "tripped"
                else ""
            )
            raise ConflictError(
                f"a {current} unit cannot move to {status} directly{hint}",
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE uv_units SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "uv_status",
            "uv_unit",
            str(unit["code"]),
            f"{current} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_unit(store, code)


def _open_incident(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    unit: Row,
    *,
    kind: str,
    on: str,
    cause: str,
    reading_id: int,
    new_status: str,
) -> int:
    conn.execute(
        "UPDATE uv_units SET status = ?, updated_at = ? WHERE code = ?",
        (new_status, now_iso(), unit["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO uv_incidents (unit_code, tank_code, kind,"
        " opened_on, cause, reading_id, status, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
        (
            unit["code"],
            unit["tank_code"],
            kind,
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
        "uv_incident_opened",
        "uv_unit",
        str(unit["code"]),
        f"incident {incident_id} ({kind}): {cause}",
    )
    return incident_id


def _occupied(conn: sqlite3.Connection, tank_code: str) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) FROM specimens WHERE tank_code = ?"
        " AND status IN ('resident', 'quarantine')",
        (tank_code,),
    ).fetchone()
    return bool(row and int(row[0]))


def record_reading(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    flow_lph: float,
    uvt_percent: float,
    lamp_hours: float,
    lamps_on: bool = True,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    flow = validate_float(flow_lph, "flow_lph", minimum=0, maximum=10_000_000)
    uvt = validate_float(uvt_percent, "uvt_percent", minimum=1, maximum=100)
    hours = validate_float(lamp_hours, "lamp_hours", minimum=0, maximum=1_000_000)
    day = date_or_today(read_on, "read_on")
    if day > today_iso():
        raise ValidationError(
            "a reading cannot be dated in the future",
            code="read_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        status = str(unit["status"])
        if status == "decommissioned":
            raise ConflictError(
                f"unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                "a reading cannot predate the unit's installation",
                code="read_before_installed",
            )
        if status == "tripped" and lamps_on:
            raise ConflictError(
                f"unit {unit['code']} is tripped; a lamps-on reading"
                " is refused until restart -- record a lamps-off"
                " flow check instead",
                code="unit_tripped",
            )
        if status in ("standby", "maintenance") and lamps_on:
            raise ConflictError(
                f"unit {unit['code']} is {status} but the reading"
                " shows its lamps lit; set it running first",
                code="lamps_on_while_not_running",
            )
        if hours < float(unit["lamp_hours"]):
            raise ConflictError(
                f"the lamp-hours counter reads {hours:g} but the"
                f" unit already recorded {float(unit['lamp_hours']):g};"
                " counters do not run backwards -- record a lamp"
                " replacement if the lamps were changed",
                code="counter_backwards",
            )
        calendar_cap = days_between(str(unit["lamp_installed_on"]), day) * 24 + 24
        if hours > calendar_cap:
            raise ValidationError(
                f"{hours:g} lamp hours by {day} is more than the"
                f" calendar since lamp installation on"
                f" {unit['lamp_installed_on']} allows",
                code="counter_implausible",
            )
        age, fouling = _factors_on(store, unit, on=day, lamp_hours=hours)
        target = float(unit["target_dose_mj_cm2"])
        min_flow = float(unit["min_flow_lph"])
        if not lamps_on:
            verdict = "lamps-off"
            dose = 0.0
        elif flow < min_flow:
            verdict = "trip"
            dose = 0.0
        else:
            dose = delivered_dose(
                total_watts=int(unit["lamp_count"]) * float(unit["lamp_watts_each"]),
                flow_lph=flow,
                age_factor=age,
                fouling=fouling,
                uvt_percent=uvt,
            )
            if dose >= target:
                verdict = "meets"
            elif dose >= target * MARGINAL_FRACTION:
                verdict = "marginal"
            else:
                verdict = "under-dosed"
        cursor = conn.execute(
            "INSERT INTO uv_readings (unit_code, read_on, read_by,"
            " flow_lph, uvt_percent, lamp_hours, lamps_on,"
            " lamp_age_factor, fouling_factor,"
            " delivered_dose_mj_cm2, target_dose_mj_cm2, verdict,"
            " notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                day,
                actor,
                flow,
                uvt,
                hours,
                1 if lamps_on else 0,
                age,
                fouling,
                dose,
                target,
                verdict,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE uv_units SET lamp_hours = ?, updated_at = ?" " WHERE code = ?",
            (hours, now_iso(), unit["code"]),
        )
        incident_id: int | None = None
        recovered = False
        if verdict == "trip" and status != "tripped":
            incident_id = _open_incident(
                conn,
                store,
                actor,
                unit,
                kind="flow-trip",
                on=day,
                cause=(
                    f"lamps lit at {flow:g} l/h, under the"
                    f" {min_flow:g} l/h minimum flow; the chamber"
                    " overheats without flow"
                ),
                reading_id=reading_id,
                new_status="tripped",
            )
        elif (
            verdict == "under-dosed"
            and status == "running"
            and _occupied(conn, str(unit["tank_code"]))
        ):
            incident_id = _open_incident(
                conn,
                store,
                actor,
                unit,
                kind="under-dose",
                on=day,
                cause=(
                    f"delivered dose {dose:g} mJ/cm2 under the"
                    f" {unit['target_class']} target {target:g} on"
                    f" occupied tank {unit['tank_code']}"
                ),
                reading_id=reading_id,
                new_status="degraded",
            )
        elif verdict == "meets" and status == "degraded":
            recovered = _try_recover(conn, store, actor, unit, on=day, flow=flow)
        store.audit(
            conn,
            actor,
            "uv_reading",
            "uv_unit",
            str(unit["code"]),
            f"flow {flow:g} l/h, UVT {uvt:g}%, lamp hours"
            f" {hours:g}, dose {dose:g} mJ/cm2: {verdict}",
        )
    row = store.one("SELECT * FROM uv_readings WHERE id = ?", (reading_id,))
    result = dict(row or {})
    result["lamps_on"] = bool(result.get("lamps_on"))
    result["incident_id"] = incident_id
    result["recovered"] = recovered
    result["unit_status"] = str(_unit_row(store, unit_code)["status"])
    return result


def _try_recover(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    unit: Row,
    *,
    on: str,
    flow: float,
) -> bool:
    """Close a degraded incident if corrective action precedes proof."""
    incident = conn.execute(
        "SELECT id, opened_on, reading_id FROM uv_incidents"
        " WHERE unit_code = ? AND status = 'open' AND kind = 'under-dose'"
        " ORDER BY id DESC LIMIT 1",
        (unit["code"],),
    ).fetchone()
    if incident is None:  # pragma: no cover - degraded always opens one
        return False
    corrective = conn.execute(
        "SELECT kind FROM uv_events WHERE unit_code = ?"
        " AND event_on >= ? ORDER BY id DESC LIMIT 1",
        (unit["code"], incident[1]),
    ).fetchone()
    flow_cut = False
    if incident[2] is not None:
        bad = conn.execute(
            "SELECT flow_lph FROM uv_readings WHERE id = ?",
            (incident[2],),
        ).fetchone()
        flow_cut = bool(bad and flow < float(bad[0]))
    if corrective is None and not flow_cut:
        return False
    action = str(corrective[0]) if corrective else "flow reduction"
    conn.execute(
        "UPDATE uv_incidents SET status = 'closed', resolution = ?,"
        " resolved_on = ?, updated_at = ? WHERE id = ?",
        (
            f"corrective action ({action}) followed by a" " meets-target reading",
            on,
            now_iso(),
            incident[0],
        ),
    )
    conn.execute(
        "UPDATE uv_units SET status = 'running', updated_at = ?" " WHERE code = ?",
        (now_iso(), unit["code"]),
    )
    store.audit(
        conn,
        actor,
        "uv_recovered",
        "uv_unit",
        str(unit["code"]),
        f"incident {incident[0]} closed after {action} and a" " meets-target reading",
    )
    return True


def list_readings(
    store: Store, *, unit_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    sql = "SELECT * FROM uv_readings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY read_on DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["lamps_on"] = bool(row["lamps_on"])
    return rows


def _record_event(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    kind: str,
    event_on: str | None,
    disposal_ref: str,
    notes: str,
) -> Row:
    day = date_or_today(event_on, "event_on")
    if day > today_iso():
        raise ValidationError(
            "an event cannot be dated in the future",
            code="event_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        status = str(unit["status"])
        if status == "decommissioned":
            raise ConflictError(
                f"unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        if status == "tripped":
            raise ConflictError(
                f"unit {unit['code']} is tripped; clear the restart"
                " gates before servicing it",
                code="unit_tripped",
            )
        if status == "running":
            raise ConflictError(
                f"unit {unit['code']} is running; take it to standby"
                " or maintenance before opening the chamber -- a"
                " degraded unit may be serviced in place",
                code="service_while_running",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                "an event cannot predate the unit's installation",
                code="event_before_installed",
            )
        hours_before = float(unit["lamp_hours"])
        cursor = conn.execute(
            "INSERT INTO uv_events (unit_code, kind, event_on,"
            " event_by, lamp_hours_before, disposal_ref, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                kind,
                day,
                actor,
                hours_before,
                disposal_ref,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        if kind == "sleeve-cleaning":
            conn.execute(
                "UPDATE uv_units SET last_sleeve_cleaned_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), unit["code"]),
            )
        else:
            conn.execute(
                "UPDATE uv_units SET lamp_hours = 0,"
                " lamp_installed_on = ?, updated_at = ?"
                " WHERE code = ?",
                (day, now_iso(), unit["code"]),
            )
        store.audit(
            conn,
            actor,
            f"uv_{kind.replace('-', '_')}",
            "uv_unit",
            str(unit["code"]),
            f"{kind} at {hours_before:g} lamp hours"
            + (f", disposal {disposal_ref}" if disposal_ref else ""),
        )
    row = store.one("SELECT * FROM uv_events WHERE id = ?", (event_id,))
    result = dict(row or {})
    result["unit_status"] = str(_unit_row(store, unit_code)["status"])
    return result


def clean_sleeve(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    cleaned_on: str | None = None,
    notes: str = "",
) -> Row:
    """Record a quartz-sleeve cleaning; restores the fouling factor."""
    return _record_event(
        store,
        actor,
        unit_code,
        kind="sleeve-cleaning",
        event_on=cleaned_on,
        disposal_ref="",
        notes=notes,
    )


def replace_lamp(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    disposal_ref: str,
    replaced_on: str | None = None,
    notes: str = "",
) -> Row:
    """Replace the lamp set; resets hours, needs mercury disposal.

    UV lamps are mercury lamps: the spent set leaves as hazardous
    waste, and the consignment reference is part of the record --
    a replacement without one is refused, not merely incomplete.
    """
    disposal = validate_text(disposal_ref, "disposal_ref", max_len=200)
    return _record_event(
        store,
        actor,
        unit_code,
        kind="lamp-replacement",
        event_on=replaced_on,
        disposal_ref=disposal,
        notes=notes,
    )


def list_events(
    store: Store, *, unit_code: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(
            validate_choice(kind, ("sleeve-cleaning", "lamp-replacement"), "kind")
        )
    sql = "SELECT * FROM uv_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_on, id"
    return store.all(sql, tuple(params))


def list_incidents(
    store: Store, *, unit_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM uv_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on, id"
    return store.all(sql, tuple(params))


def restart_unit(
    store: Store,
    actor: str,
    unit_code: str,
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
        unit = _unit_row(store, unit_code)
        if unit["status"] != "tripped":
            raise ConflictError(
                f"unit {unit['code']} is {unit['status']}, not tripped",
                code="unit_not_tripped",
            )
        incident = conn.execute(
            "SELECT id, opened_on, reading_id FROM uv_incidents"
            " WHERE unit_code = ? AND status = 'open'"
            " AND kind = 'flow-trip' ORDER BY id DESC LIMIT 1",
            (unit["code"],),
        ).fetchone()
        if incident is None:  # pragma: no cover - trip always opens one
            raise ConflictError(
                "no open flow-trip incident to restart from",
                code="incident_missing",
            )
        opened_on = str(incident[1])
        if day < opened_on:
            raise ValidationError(
                "a restart cannot predate the trip",
                code="restarted_before_trip",
            )
        keeper_row = keepers.require_active_keeper(
            store, approver, "UV restart approval"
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
                "SELECT read_by FROM uv_readings WHERE id = ?",
                (incident[2],),
            ).fetchone()
            if tripper and str(tripper[0]).upper() == str(keeper[0]):
                raise ConflictError(
                    "the keeper who recorded the tripping reading"
                    " cannot approve the restart",
                    code="approver_is_tripper",
                )
        safe = conn.execute(
            "SELECT COUNT(*) FROM uv_readings"
            " WHERE unit_code = ? AND read_on >= ?"
            " AND lamps_on = 0 AND flow_lph >= ?",
            (unit["code"], opened_on, float(unit["min_flow_lph"])),
        ).fetchone()
        if not safe or int(safe[0]) == 0:
            raise ConflictError(
                "no safe lamps-off reading at or over minimum flow"
                " since the trip; prove flow is restored before"
                " relighting the lamps",
                code="safe_reading_required",
            )
        conn.execute(
            "UPDATE uv_incidents SET status = 'closed',"
            " resolution = ?, resolved_on = ?, approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (cause, day, keeper[0], now_iso(), incident[0]),
        )
        conn.execute(
            "UPDATE uv_units SET status = 'running', updated_at = ?" " WHERE code = ?",
            (now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "uv_restarted",
            "uv_unit",
            str(unit["code"]),
            f"incident {incident[0]} closed, approved by" f" {keeper[0]}: {cause}",
        )
    return get_unit(store, unit_code)


def dose_plan(
    store: Store,
    unit_code: str,
    *,
    flow_lph: float | None = None,
    uvt_percent: float | None = None,
    as_of: str | None = None,
) -> Row:
    """Maximum compliant flow today, and when drift breaks target.

    Ageing and fouling are taken as of ``as_of`` (lamp hours as
    last recorded, fouling decayed to that date). The projection
    then runs the lamps around the clock and keeps fouling the
    sleeve at the tank's salinity rate -- no cleaning, no mercy --
    until delivered dose at the current flow first falls under
    target.
    """
    unit = _unit_row(store, unit_code)
    if unit["status"] == "tripped":
        raise ConflictError(
            f"unit {unit['code']} is tripped; clear the restart"
            " gates before planning a dose",
            code="unit_tripped",
        )
    if unit["status"] == "decommissioned":
        raise ConflictError(
            f"unit {unit['code']} is decommissioned",
            code="unit_decommissioned",
        )
    day = date_or_today(as_of, "as_of")
    latest = store.one(
        "SELECT flow_lph, uvt_percent FROM uv_readings"
        " WHERE unit_code = ? AND lamps_on = 1"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (unit["code"],),
    )
    if flow_lph is None:
        if latest is None:
            raise ConflictError(
                f"unit {unit['code']} has no lamps-on readings;"
                " state a flow or measure one before planning",
                code="reading_required",
            )
        flow = float(latest["flow_lph"])
    else:
        flow = validate_float(flow_lph, "flow_lph", minimum=1, maximum=10_000_000)
    if uvt_percent is None:
        uvt = (
            float(latest["uvt_percent"])
            if latest
            else float(unit["design_uvt_percent"])
        )
    else:
        uvt = validate_float(uvt_percent, "uvt_percent", minimum=1, maximum=100)
    salinity = _tank_salinity(store, unit)
    hours = float(unit["lamp_hours"])
    rated_life = int(unit["rated_lamp_life_hours"])
    age, fouling = _factors_on(store, unit, on=day, lamp_hours=hours)
    total_watts = int(unit["lamp_count"]) * float(unit["lamp_watts_each"])
    target = float(unit["target_dose_mj_cm2"])
    current_dose = delivered_dose(
        total_watts=total_watts,
        flow_lph=flow,
        age_factor=age,
        fouling=fouling,
        uvt_percent=uvt,
    )
    max_flow = (
        REFERENCE_DOSE_MJ_CM2
        * (total_watts / REFERENCE_WATTS)
        * REFERENCE_FLOW_LPH
        * age
        * fouling
        * (uvt / REFERENCE_UVT_PERCENT)
        / target
    )
    days_clean = days_between(str(unit["last_sleeve_cleaned_on"]), day)
    under_on: str | None = None
    for ahead in range(0, 1096):
        projected = delivered_dose(
            total_watts=total_watts,
            flow_lph=flow,
            age_factor=lamp_age_factor(hours + ahead * 24, rated_life),
            fouling=fouling_factor(
                days_clean + ahead, salinity, bool(unit["quartz_sleeve"])
            ),
            uvt_percent=uvt,
        )
        if projected < target:
            under_on = add_days(day, ahead)
            break
    hours_left = max(0.0, rated_life - hours)
    return {
        "unit_code": unit["code"],
        "tank_code": unit["tank_code"],
        "status": unit["status"],
        "as_of": day,
        "target_class": unit["target_class"],
        "target_dose_mj_cm2": target,
        "flow_lph": flow,
        "uvt_percent": uvt,
        "lamp_hours": hours,
        "lamp_age_factor": age,
        "fouling_factor": fouling,
        "current_dose_mj_cm2": current_dose,
        "verdict": (
            "meets"
            if current_dose >= target
            else "marginal"
            if current_dose >= target * MARGINAL_FRACTION
            else "under-dosed"
        ),
        "max_flow_meeting_target_lph": round(max_flow, 1),
        "min_flow_lph": float(unit["min_flow_lph"]),
        "flow_headroom_percent": percent(flow, max_flow) if max_flow else None,
        "projected_under_target_on": under_on,
        "already_under_target": current_dose < target,
        "lamp_rated_life_hours": rated_life,
        "lamp_life_percent": percent(hours, float(rated_life)),
        "projected_lamp_end_of_life_on": add_days(day, int(hours_left // 24)),
        "next_sleeve_cleaning_due_on": add_days(
            str(unit["last_sleeve_cleaned_on"]),
            _cleaning_interval(unit, salinity),
        ),
        "residence_seconds": round(float(unit["chamber_litres"]) / flow * 3600, 1),
    }


def _effective_hours(store: Store, unit: Row, as_of: str) -> float:
    """Lamp hours projected to ``as_of`` for a lit unit."""
    hours = float(unit["lamp_hours"])
    if unit["status"] in ("running", "degraded"):
        latest = store.one(
            "SELECT read_on FROM uv_readings WHERE unit_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (unit["code"],),
        )
        if latest:
            hours += max(0, days_between(str(latest["read_on"]), as_of)) * 24
    return hours


def uv_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    units = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM uv_units" " WHERE status != 'decommissioned' ORDER BY code"
        )
    ]
    lamps_near: list[Row] = []
    lamps_past: list[Row] = []
    cleaning_overdue: list[Row] = []
    stale: list[Row] = []
    projected_under: list[Row] = []
    for unit in units:
        raw = _unit_row(store, str(unit["code"]))
        hours = _effective_hours(store, raw, day)
        rated = int(unit["rated_lamp_life_hours"])
        entry = {
            "unit_code": unit["code"],
            "tank_code": unit["tank_code"],
            "lamp_hours": hours,
            "rated_lamp_life_hours": rated,
            "lamp_life_percent": percent(hours, float(rated)),
        }
        if hours >= rated:
            lamps_past.append(entry)
        elif hours >= rated * 0.9:
            lamps_near.append(entry)
        overdue = days_between(str(unit["next_sleeve_cleaning_due_on"]), day)
        if overdue > 0:
            cleaning_overdue.append(
                {
                    "unit_code": unit["code"],
                    "tank_code": unit["tank_code"],
                    "due_on": unit["next_sleeve_cleaning_due_on"],
                    "days_overdue": overdue,
                    "fouling_factor": unit["fouling_factor"],
                }
            )
        if unit["status"] in ("running", "degraded"):
            last = unit["last_read_on"]
            if last is None or days_between(str(last), day) > READING_STALE_DAYS:
                stale.append(
                    {
                        "unit_code": unit["code"],
                        "tank_code": unit["tank_code"],
                        "last_read_on": last,
                    }
                )
            if (
                last is not None
                and unit["last_flow_lph"]
                and unit["last_verdict"] in ("meets", "marginal")
            ):
                age, fouling = _factors_on(store, raw, on=day, lamp_hours=hours)
                projected = delivered_dose(
                    total_watts=float(unit["total_lamp_watts"]),
                    flow_lph=float(unit["last_flow_lph"]),
                    age_factor=age,
                    fouling=fouling,
                    uvt_percent=float(unit["last_uvt_percent"]),
                )
                if projected < float(unit["target_dose_mj_cm2"]):
                    projected_under.append(
                        {
                            "unit_code": unit["code"],
                            "tank_code": unit["tank_code"],
                            "last_read_on": last,
                            "last_verdict": unit["last_verdict"],
                            "projected_dose_mj_cm2": projected,
                            "target_dose_mj_cm2": unit["target_dose_mj_cm2"],
                        }
                    )
    uncovered = store.all(
        "SELECT DISTINCT t.code AS tank_code FROM tanks t"
        " JOIN specimens s ON s.tank_code = t.code"
        "  AND s.status IN ('resident', 'quarantine')"
        " WHERE t.status != 'decommissioned'"
        "  AND NOT EXISTS (SELECT 1 FROM uv_units u"
        "                  WHERE u.tank_code = t.code"
        "                    AND u.status IN ('running', 'degraded'))"
        " ORDER BY t.code"
    )
    return {
        "as_of": day,
        "degraded_units": [
            {
                "unit_code": u["code"],
                "tank_code": u["tank_code"],
                "open_incidents": u["open_incidents"],
            }
            for u in units
            if u["status"] == "degraded"
        ],
        "tripped_units": [
            {
                "unit_code": u["code"],
                "tank_code": u["tank_code"],
                "open_incidents": u["open_incidents"],
            }
            for u in units
            if u["status"] == "tripped"
        ],
        "lamps_near_rated_life": lamps_near,
        "lamps_past_rated_life": lamps_past,
        "overdue_sleeve_cleanings": cleaning_overdue,
        "stale_readings": stale,
        "projected_under_dose": projected_under,
        "occupied_tanks_without_uv_cover": uncovered,
        "open_incidents": list_incidents(store, status="open"),
    }


def uv_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    readings = (
        store.one(
            "SELECT COUNT(*) AS readings,"
            " COALESCE(SUM(verdict = 'meets'), 0) AS meets,"
            " COALESCE(SUM(verdict = 'marginal'), 0) AS marginal,"
            " COALESCE(SUM(verdict = 'under-dosed'), 0) AS under_dosed,"
            " COALESCE(SUM(verdict = 'trip'), 0) AS trips"
            " FROM uv_readings WHERE lamps_on = 1"
        )
        or {}
    )
    total = int(readings.get("readings") or 0)
    units = list_units(store)
    due = uv_due(store, as_of=day)
    return {
        "as_of": day,
        "units": len([u for u in units if u["status"] != "decommissioned"]),
        "running": len([u for u in units if u["status"] == "running"]),
        "degraded": len([u for u in units if u["status"] == "degraded"]),
        "tripped": len([u for u in units if u["status"] == "tripped"]),
        "lamps_on_readings": total,
        "meets_percent": (
            percent(int(readings.get("meets") or 0), total) if total else None
        ),
        "marginal_readings": int(readings.get("marginal") or 0),
        "under_dosed_readings": int(readings.get("under_dosed") or 0),
        "trip_readings": int(readings.get("trips") or 0),
        "open_incidents": len(due["open_incidents"]),
        "lamps_past_rated_life": len(due["lamps_past_rated_life"]),
        "overdue_sleeve_cleanings": len(due["overdue_sleeve_cleanings"]),
        "stale_readings": len(due["stale_readings"]),
        "projected_under_dose": len(due["projected_under_dose"]),
        "occupied_tanks_without_uv_cover": len(due["occupied_tanks_without_uv_cover"]),
    }
