"""Alkalinity and calcium dosing: reactors, kalkwasser, two-part.

Corals and coralline algae consume alkalinity and calcium in a
fixed ratio to build skeleton, so a reef system is a chemical
balance that must be fed daily: too little and alkalinity walks
down until calcification stalls, too much and it walks up until
calcium carbonate precipitates on heaters and pumps. The three
standard ways to feed it fail differently, and this module manages
all three by the same arithmetic -- milliequivalents delivered
against measured demand:

* **Demand is measured, not guessed.** Each system carries the
  tank's alkalinity consumption in dKH/day. A reading computes
  delivery in the same units from the method's physics: a calcium
  reactor from effluent flow x (effluent - tank alkalinity), kalk
  from saturated limewater strength, two-part from solution
  concentration. The balance (delivery - demand) and the
  seven-day alkalinity projection are frozen onto the reading.
* **Method limits are enforced.** Kalkwasser can only enter as
  fast as evaporation makes room, so a system whose demand exceeds
  what saturated limewater at the evaporation rate can deliver is
  refused at registration, and a dose beyond evaporation is a pH
  and dilution incident, not a setting. A reactor chamber run too
  acidic turns media to mush; tank pH over the ceiling is a risk
  incident whatever the alkalinity says.
* **Consumables deplete by stoichiometry.** Reactor media is
  consumed as CaCO3 (50 mg per meq of alkalinity delivered) and
  CO2 with it (22 mg per meq); kalk powder at saturation strength;
  two-part solution by volume dosed. Levels are decremented by
  each reading, exhaustion degrades the system, and refills are
  events that cannot overfill.
* **Recovery is earned.** Under-delivery, over-delivery,
  consumable exhaustion and pH risk degrade the system and open
  an incident; closing it needs the matching corrective event
  (refill, CO2 change, pump or probe calibration, adjustment)
  followed by a fit reading.
* **Plans solve for the setting.** The plan gives the effluent
  flow or daily dose that exactly meets demand, consumable and
  CO2 days left at the recent burn, the projected alkalinity, and
  -- for two-part -- the sodium chloride creep that slowly raises
  salinity. The due list names low consumables, overdue
  calibrations, degraded systems and stale readings.
"""

from __future__ import annotations

import sqlite3

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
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
)

METHODS = ("calcium-reactor", "kalkwasser", "two-part")
STATUSES = ("standby", "running", "degraded", "maintenance", "decommissioned")
EVENT_KINDS = (
    "refill",
    "co2-change",
    "probe-calibration",
    "pump-calibration",
    "adjustment",
)
#: 1 dKH = 0.357 meq/L of alkalinity.
MEQ_PER_DKH = 0.357
#: CaCO3 dissolved per meq delivered, mg (equivalent weight 50).
MEDIA_MG_PER_MEQ = 50.0
#: CO2 consumed per meq delivered, mg (1 mol CO2 per mol CaCO3,
#: which yields 2 meq of alkalinity: 44 g / 2 eq).
CO2_MG_PER_MEQ = 22.0
#: Saturated kalkwasser: ~1.5 g/L Ca(OH)2, 27 meq/g -> ~40 meq/L.
KALK_G_PER_LITRE = 1.5
KALK_MEQ_PER_LITRE = 40.0
#: Balance bands, dKH/day.
BALANCE_FAULT = 0.3
BALANCE_MARGINAL = 0.15
ALK_FAULT_BAND = 1.5
ALK_MARGINAL_BAND = 0.7
CALCIUM_MARGINAL_BAND = 50.0
PH_CEILING = 8.6
CHAMBER_PH_FLOOR = 6.2
CONSUMABLE_NEAR_PERCENT = 20.0
PROBE_CAL_INTERVAL_DAYS = 30
PUMP_CAL_INTERVAL_DAYS = 90
READING_STALE_DAYS = 7

_CORRECTIVE: dict[str, tuple[str, ...]] = {
    "under-delivery": ("refill", "co2-change", "pump-calibration", "adjustment"),
    "over-delivery": ("adjustment", "pump-calibration"),
    "consumable-exhausted": ("refill", "co2-change"),
    "ph-risk": ("adjustment", "probe-calibration"),
}
_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "standby": ("running", "maintenance", "decommissioned"),
    "running": ("standby", "maintenance", "decommissioned"),
    "degraded": ("decommissioned",),
    "maintenance": ("standby", "decommissioned"),
    "decommissioned": (),
}
_CONSUMABLE_FOR_METHOD = {
    "calcium-reactor": ("media", "kg"),
    "kalkwasser": ("kalk", "kg"),
    "two-part": ("solution", "litres"),
}


def delivery_dkh_day(meq_per_day: float, tank_volume_litres: float) -> float:
    """Alkalinity delivery in dKH/day from milliequivalents/day."""
    return round(meq_per_day / (tank_volume_litres * MEQ_PER_DKH), 4)


def required_meq_day(demand_dkh_day: float, tank_volume_litres: float) -> float:
    return demand_dkh_day * tank_volume_litres * MEQ_PER_DKH


def kalk_max_delivery_dkh_day(
    evaporation_litres_day: float, tank_volume_litres: float
) -> float:
    """The most alkalinity saturated limewater can add: evaporation
    is the hard ceiling on how much can enter the tank."""
    return delivery_dkh_day(
        evaporation_litres_day * KALK_MEQ_PER_LITRE, tank_volume_litres
    )


def _system_row(store: Store, code: str) -> Row:
    code = validate_code(code, "system code")
    row = store.one("SELECT * FROM alkalinity_systems WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"dosing system {code} does not exist", code="system_not_found"
        )
    return row


def _tank_row(store: Store, code: str) -> Row:
    row = store.one("SELECT * FROM tanks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"tank {code} does not exist", code="tank_not_found")
    return row


def _recent_burn(store: Store, system: Row, as_of: str) -> float | None:
    """Recent consumable burn per day from the last 30 days."""
    recent = store.one(
        "SELECT COALESCE(SUM(consumable_used), 0) AS used,"
        " COALESCE(SUM(period_days), 0) AS days"
        " FROM alkalinity_readings WHERE system_code = ?"
        " AND read_on > ? AND read_on <= ?",
        (system["code"], add_days(as_of, -30), as_of),
    )
    if recent and float(recent["days"]) > 0 and float(recent["used"]) > 0:
        return float(recent["used"]) / float(recent["days"])
    return None


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    tank = _tank_row(store, str(row["tank_code"]))
    row["tank_volume_litres"] = tank["volume_litres"]
    row["consumable_percent"] = percent(
        float(row["consumable_level"]), float(row["consumable_capacity"])
    )
    burn = _recent_burn(store, row, day)
    row["consumable_burn_per_day"] = round(burn, 5) if burn else None
    row["consumable_days_left"] = (
        round(float(row["consumable_level"]) / burn, 2) if burn else None
    )
    row["projected_consumable_empty_on"] = (
        add_days(day, int(float(row["consumable_level"]) / burn)) if burn else None
    )
    row["next_probe_cal_due_on"] = add_days(
        str(row["last_probe_calibrated_on"]), PROBE_CAL_INTERVAL_DAYS
    )
    row["next_pump_cal_due_on"] = add_days(
        str(row["last_pump_calibrated_on"]), PUMP_CAL_INTERVAL_DAYS
    )
    latest = store.one(
        "SELECT read_on, alk_dkh, delivery_dkh_day, balance_dkh_day,"
        " verdict FROM alkalinity_readings WHERE system_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_read_on"] = latest["read_on"] if latest else None
    row["last_alk_dkh"] = latest["alk_dkh"] if latest else None
    row["last_delivery_dkh_day"] = latest["delivery_dkh_day"] if latest else None
    row["last_balance_dkh_day"] = latest["balance_dkh_day"] if latest else None
    row["last_verdict"] = latest["verdict"] if latest else None
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM alkalinity_incidents"
            " WHERE system_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_system(store: Store, code: str) -> Row:
    result = _decorate(store, _system_row(store, code))
    result["readings"] = list_readings(store, system_code=code, limit=20)
    result["events"] = list_events(store, system_code=code)
    result["incidents"] = list_incidents(store, system_code=code)
    return result


def create_system(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    method: str,
    target_alk_dkh: float = 8.0,
    target_calcium_ppm: float = 420.0,
    demand_dkh_day: float,
    consumable_capacity: float,
    consumable_level: float | None = None,
    chamber_volume_litres: float | None = None,
    co2_cylinder_kg: float | None = None,
    evaporation_litres_day: float | None = None,
    solution_meq_per_litre: float | None = None,
    installed_on: str | None = None,
    probe_calibrated_on: str | None = None,
    pump_calibrated_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "system code")
    tank_code = validate_code(tank_code, "tank code")
    method = validate_choice(method, METHODS, "method")
    target_alk = validate_float(target_alk_dkh, "target_alk_dkh", minimum=6, maximum=12)
    target_calcium = validate_float(
        target_calcium_ppm, "target_calcium_ppm", minimum=350, maximum=500
    )
    demand = validate_float(demand_dkh_day, "demand_dkh_day", minimum=0.01, maximum=4)
    capacity = validate_float(
        consumable_capacity,
        "consumable_capacity",
        minimum=0.01,
        maximum=100_000,
    )
    level = validate_float(
        capacity if consumable_level is None else consumable_level,
        "consumable_level",
        minimum=0,
        maximum=100_000,
    )
    if level > capacity:
        raise ValidationError(
            f"consumable level {level:g} exceeds capacity {capacity:g}",
            code="consumable_over_capacity",
        )
    chamber = (
        validate_float(
            chamber_volume_litres,
            "chamber_volume_litres",
            minimum=0.1,
            maximum=100_000,
        )
        if chamber_volume_litres is not None
        else None
    )
    co2 = (
        validate_float(co2_cylinder_kg, "co2_cylinder_kg", minimum=0.1, maximum=10_000)
        if co2_cylinder_kg is not None
        else None
    )
    evaporation = (
        validate_float(
            evaporation_litres_day,
            "evaporation_litres_day",
            minimum=0.01,
            maximum=100_000,
        )
        if evaporation_litres_day is not None
        else None
    )
    solution = (
        validate_float(
            solution_meq_per_litre,
            "solution_meq_per_litre",
            minimum=50,
            maximum=5_000,
        )
        if solution_meq_per_litre is not None
        else None
    )
    if method == "calcium-reactor" and (chamber is None or co2 is None):
        raise ValidationError(
            "a calcium reactor needs a chamber volume and a CO2"
            " cylinder size; without them media and gas life cannot"
            " be tracked",
            code="reactor_spec_incomplete",
        )
    if method == "kalkwasser" and evaporation is None:
        raise ValidationError(
            "kalkwasser dosing is capped by evaporation; state the"
            " tank's evaporation rate",
            code="evaporation_required",
        )
    if method == "two-part" and solution is None:
        raise ValidationError(
            "two-part dosing needs the solution concentration in"
            " meq/litre to convert dose volume to alkalinity",
            code="solution_strength_required",
        )
    installed = date_or_today(installed_on, "installed_on")
    dates = {
        "last_probe_calibrated_on": date_or_today(
            probe_calibrated_on or installed, "probe_calibrated_on"
        ),
        "last_pump_calibrated_on": date_or_today(
            pump_calibrated_on or installed, "pump_calibrated_on"
        ),
    }
    for label, day in [("installed_on", installed), *dates.items()]:
        if day > today_iso():
            raise ValidationError(
                f"{label} cannot be in the future", code="date_in_future"
            )
        if day < installed:
            raise ValidationError(
                f"{label} {day} predates installation on {installed}",
                code="date_before_installed",
            )
    notes = optional_text(notes, "notes")
    consumable_kind, consumable_unit = _CONSUMABLE_FOR_METHOD[method]
    with store.mutate(actor) as conn:
        tank = _tank_row(store, tank_code)
        if tank["salinity_class"] == "fresh":
            raise ValidationError(
                f"tank {tank_code} is freshwater; reef alkalinity"
                " dosing targets marine calcification",
                code="alkalinity_freshwater",
            )
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank_code} is decommissioned",
                code="tank_decommissioned",
            )
        tank_volume = float(tank["volume_litres"])
        if method == "kalkwasser" and evaporation is not None:
            ceiling = kalk_max_delivery_dkh_day(evaporation, tank_volume)
            if ceiling < demand:
                raise ValidationError(
                    f"saturated kalkwasser at {evaporation:g} L/day"
                    f" evaporation delivers at most {ceiling:g}"
                    f" dKH/day to a {tank_volume:g} L tank, under"
                    f" the {demand:g} dKH/day demand; kalk alone"
                    " cannot keep up -- pair it with a reactor or"
                    " two-part",
                    code="kalk_cannot_meet_demand",
                )
        if conn.execute(
            "SELECT code FROM alkalinity_systems WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"dosing system {code} already exists", code="system_exists"
            )
        conn.execute(
            "INSERT INTO alkalinity_systems (code, tank_code, method,"
            " target_alk_dkh, target_calcium_ppm, demand_dkh_day,"
            " consumable_kind, consumable_unit, consumable_capacity,"
            " consumable_level, chamber_volume_litres, co2_cylinder_kg,"
            " co2_remaining_kg, evaporation_litres_day,"
            " solution_meq_per_litre, status, installed_on,"
            " last_refill_on, last_probe_calibrated_on,"
            " last_pump_calibrated_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'standby', ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank_code,
                method,
                target_alk,
                target_calcium,
                demand,
                consumable_kind,
                consumable_unit,
                capacity,
                level,
                chamber,
                co2,
                co2,
                evaporation,
                solution,
                installed,
                installed,
                dates["last_probe_calibrated_on"],
                dates["last_pump_calibrated_on"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "alkalinity_system_registered",
            "alkalinity_system",
            code,
            f"{method} on tank {tank_code}, target {target_alk:g} dKH,"
            f" demand {demand:g} dKH/day, {consumable_kind}"
            f" {level:g}/{capacity:g} {consumable_unit}",
        )
    return get_system(store, code)


def list_systems(
    store: Store, *, status: str | None = None, tank_code: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    sql = "SELECT * FROM alkalinity_systems"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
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
                f"dosing system {system['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            hint = (
                "; a degraded system recovers through its corrective"
                " event and a fit reading"
                if current == "degraded"
                else ""
            )
            raise ConflictError(
                f"a {current} system cannot move to {status} directly{hint}",
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE alkalinity_systems SET status = ?, updated_at = ?"
            " WHERE code = ?",
            (status, now_iso(), system["code"]),
        )
        store.audit(
            conn,
            actor,
            "alkalinity_status",
            "alkalinity_system",
            str(system["code"]),
            f"{current} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_system(store, code)


def _open_incident(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    system: Row,
    *,
    kind: str,
    on: str,
    cause: str,
    reading_id: int,
) -> None:
    conn.execute(
        "UPDATE alkalinity_systems SET status = 'degraded', updated_at = ?"
        " WHERE code = ?",
        (now_iso(), system["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO alkalinity_incidents (system_code, kind, opened_on,"
        " cause, reading_id, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (system["code"], kind, on, cause, reading_id, now_iso(), now_iso()),
    )
    store.audit(
        conn,
        actor,
        "alkalinity_incident_opened",
        "alkalinity_system",
        str(system["code"]),
        f"incident {int(cursor.lastrowid or 0)} ({kind}): {cause}",
    )


def record_reading(
    store: Store,
    actor: str,
    system_code: str,
    *,
    alk_dkh: float,
    calcium_ppm: float,
    ph: float,
    magnesium_ppm: float | None = None,
    effluent_alk_dkh: float | None = None,
    effluent_flow_lph: float | None = None,
    chamber_ph: float | None = None,
    co2_bubbles_per_min: float | None = None,
    dose_litres_day: float | None = None,
    period_days: float | None = None,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    alk = validate_float(alk_dkh, "alk_dkh", minimum=0, maximum=30)
    calcium = validate_float(calcium_ppm, "calcium_ppm", minimum=0, maximum=1000)
    tank_ph = validate_float(ph, "ph", minimum=5, maximum=10)
    magnesium = (
        validate_float(magnesium_ppm, "magnesium_ppm", minimum=0, maximum=3000)
        if magnesium_ppm is not None
        else None
    )
    eff_alk = (
        validate_float(effluent_alk_dkh, "effluent_alk_dkh", minimum=0, maximum=100)
        if effluent_alk_dkh is not None
        else None
    )
    eff_flow = (
        validate_float(
            effluent_flow_lph, "effluent_flow_lph", minimum=0, maximum=100_000
        )
        if effluent_flow_lph is not None
        else None
    )
    chamber_ph_value = (
        validate_float(chamber_ph, "chamber_ph", minimum=4, maximum=10)
        if chamber_ph is not None
        else None
    )
    bubbles = (
        validate_float(
            co2_bubbles_per_min, "co2_bubbles_per_min", minimum=0, maximum=10_000
        )
        if co2_bubbles_per_min is not None
        else None
    )
    dose = (
        validate_float(dose_litres_day, "dose_litres_day", minimum=0, maximum=100_000)
        if dose_litres_day is not None
        else None
    )
    period = (
        validate_float(period_days, "period_days", minimum=0.01, maximum=365)
        if period_days is not None
        else None
    )
    day = date_or_today(read_on, "read_on")
    if day > today_iso():
        raise ValidationError("read_on cannot be in the future", code="date_in_future")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        system = _system_row(store, system_code)
        if system["status"] not in ("running", "degraded"):
            raise ConflictError(
                f"dosing system {system['code']} is {system['status']};"
                " readings need a running (or degraded, proving"
                " recovery) system",
                code="system_not_running",
            )
        if day < str(system["installed_on"]):
            raise ValidationError(
                f"read_on {day} predates installation" f" on {system['installed_on']}",
                code="date_before_installed",
            )
        tank = _tank_row(store, str(system["tank_code"]))
        tank_volume = float(tank["volume_litres"])
        method = str(system["method"])
        if period is None:
            previous = store.one(
                "SELECT MAX(read_on) AS last_on FROM alkalinity_readings"
                " WHERE system_code = ?",
                (system["code"],),
            )
            anchor = (
                str(previous["last_on"])
                if previous and previous["last_on"]
                else str(system["installed_on"])
            )
            period = float(max(1, days_between(anchor, day)))
        # Delivery by method physics, in meq/day.
        if method == "calcium-reactor":
            if eff_alk is None or eff_flow is None:
                raise ValidationError(
                    "a reactor reading needs effluent alkalinity and"
                    " effluent flow; delivery is their product",
                    code="effluent_required",
                )
            meq_day = eff_flow * 24.0 * (eff_alk - alk) * MEQ_PER_DKH
            consumable_used = (
                max(0.0, meq_day) * MEDIA_MG_PER_MEQ * period / 1_000_000.0
            )
            co2_used = max(0.0, meq_day) * CO2_MG_PER_MEQ * period / 1_000_000.0
        elif method == "kalkwasser":
            if dose is None:
                raise ValidationError(
                    "a kalkwasser reading needs the daily dose volume",
                    code="dose_required",
                )
            meq_day = dose * KALK_MEQ_PER_LITRE
            consumable_used = dose * KALK_G_PER_LITRE * period / 1000.0
            co2_used = 0.0
        else:
            if dose is None:
                raise ValidationError(
                    "a two-part reading needs the daily dose volume",
                    code="dose_required",
                )
            meq_day = dose * float(system["solution_meq_per_litre"])
            consumable_used = dose * period
            co2_used = 0.0
        delivery = delivery_dkh_day(meq_day, tank_volume)
        demand = float(system["demand_dkh_day"])
        balance = round(delivery - demand, 4)
        level_before = float(system["consumable_level"])
        level_after = max(0.0, level_before - consumable_used)
        co2_before = system["co2_remaining_kg"]
        co2_after = (
            max(0.0, float(co2_before) - co2_used) if co2_before is not None else None
        )
        target_alk = float(system["target_alk_dkh"])
        evaporation = system["evaporation_litres_day"]
        if consumable_used > level_before or (
            co2_after is not None and co2_used > float(co2_before or 0)
        ):
            verdict = "consumable-exhausted"
            cause = (
                f"{system['consumable_kind']} ran out during the"
                f" period: needed {consumable_used:.3f}"
                f" {system['consumable_unit']}, held {level_before:g}"
                + (
                    f"; CO2 needed {co2_used:.3f} kg, held"
                    f" {float(co2_before or 0):g} kg"
                    if co2_used > float(co2_before or 0)
                    else ""
                )
            )
        elif (
            tank_ph > PH_CEILING
            or (chamber_ph_value is not None and chamber_ph_value < CHAMBER_PH_FLOOR)
            or (
                method == "kalkwasser"
                and dose is not None
                and evaporation is not None
                and dose > float(evaporation)
            )
        ):
            verdict = "ph-risk"
            if tank_ph > PH_CEILING:
                cause = (
                    f"tank pH {tank_ph:g} is over the {PH_CEILING:g}"
                    " ceiling; precipitation and tissue damage follow"
                )
            elif chamber_ph_value is not None and (chamber_ph_value < CHAMBER_PH_FLOOR):
                cause = (
                    f"chamber pH {chamber_ph_value:g} is under"
                    f" {CHAMBER_PH_FLOOR:g}; reactor media is turning"
                    " to mush and effluent CO2 will depress tank pH"
                )
            else:
                cause = (
                    f"kalk dose {dose:g} L/day exceeds evaporation"
                    f" {float(evaporation or 0):g} L/day; the excess"
                    " dilutes salinity and spikes pH"
                )
        elif balance > BALANCE_FAULT or alk > target_alk + ALK_FAULT_BAND:
            verdict = "over-delivery"
            cause = (
                f"delivery {delivery:g} dKH/day against demand"
                f" {demand:g} (balance {balance:+g}); alkalinity"
                f" {alk:g} dKH vs target {target_alk:g} --"
                " precipitation territory"
            )
        elif balance < -BALANCE_FAULT or alk < target_alk - ALK_FAULT_BAND:
            verdict = "under-delivery"
            cause = (
                f"delivery {delivery:g} dKH/day against demand"
                f" {demand:g} (balance {balance:+g}); alkalinity"
                f" {alk:g} dKH vs target {target_alk:g} --"
                " calcification is being starved"
            )
        elif (
            abs(balance) > BALANCE_MARGINAL
            or abs(alk - target_alk) > ALK_MARGINAL_BAND
            or abs(calcium - float(system["target_calcium_ppm"]))
            > CALCIUM_MARGINAL_BAND
        ):
            verdict = "marginal"
            cause = ""
        else:
            verdict = "fit"
            cause = ""
        cursor = conn.execute(
            "INSERT INTO alkalinity_readings (system_code, read_on, read_by,"
            " alk_dkh, calcium_ppm, magnesium_ppm, ph, effluent_alk_dkh,"
            " effluent_flow_lph, chamber_ph, co2_bubbles_per_min,"
            " dose_litres_day, period_days, demand_dkh_day,"
            " target_alk_dkh, delivery_dkh_day, balance_dkh_day,"
            " projected_alk_7d_dkh, consumable_used, co2_used_kg,"
            " verdict, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                system["code"],
                day,
                actor,
                alk,
                calcium,
                magnesium,
                tank_ph,
                eff_alk,
                eff_flow,
                chamber_ph_value,
                bubbles,
                dose,
                period,
                demand,
                target_alk,
                delivery,
                balance,
                round(alk + balance * 7.0, 3),
                round(consumable_used, 5),
                round(co2_used, 5),
                verdict,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE alkalinity_systems SET consumable_level = ?,"
            " co2_remaining_kg = ?, updated_at = ? WHERE code = ?",
            (round(level_after, 5), co2_after, now_iso(), system["code"]),
        )
        store.audit(
            conn,
            actor,
            "alkalinity_reading",
            "alkalinity_system",
            str(system["code"]),
            f"alk {alk:g} dKH, delivery {delivery:g} vs demand"
            f" {demand:g} dKH/day (balance {balance:+g}),"
            f" verdict {verdict}",
        )
        if verdict in _CORRECTIVE:
            open_row = store.one(
                "SELECT id, kind FROM alkalinity_incidents"
                " WHERE system_code = ? AND status = 'open'",
                (system["code"],),
            )
            if open_row is None:
                _open_incident(
                    conn,
                    store,
                    actor,
                    system,
                    kind=verdict,
                    on=day,
                    cause=cause,
                    reading_id=reading_id,
                )
            elif str(open_row["kind"]) != verdict:
                conn.execute(
                    "UPDATE alkalinity_incidents SET kind = ?, cause = ?,"
                    " reading_id = ?, updated_at = ? WHERE id = ?",
                    (verdict, cause, reading_id, now_iso(), open_row["id"]),
                )
                store.audit(
                    conn,
                    actor,
                    "alkalinity_incident_reclassified",
                    "alkalinity_system",
                    str(system["code"]),
                    f"incident {open_row['id']} now {verdict}: {cause}",
                )
        elif verdict == "fit" and system["status"] == "degraded":
            _try_recover(conn, store, actor, system, on=day, reading_id=reading_id)
        result = store.one(
            "SELECT * FROM alkalinity_readings WHERE id = ?", (reading_id,)
        )
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    result["system_status"] = _system_row(store, system_code)["status"]
    return result


def _try_recover(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    system: Row,
    *,
    on: str,
    reading_id: int,
) -> None:
    incident = store.one(
        "SELECT * FROM alkalinity_incidents WHERE system_code = ?"
        " AND status = 'open'",
        (system["code"],),
    )
    if incident is None:
        return
    kinds = _CORRECTIVE[str(incident["kind"])]
    placeholders = ", ".join("?" for _ in kinds)
    evidence = store.one(
        "SELECT id FROM alkalinity_events WHERE system_code = ?"  # noqa: S608
        f" AND kind IN ({placeholders}) AND event_on >= ?"
        " ORDER BY event_on, id LIMIT 1",
        (system["code"], *kinds, incident["opened_on"]),
    )
    if evidence is None:
        return
    conn.execute(
        "UPDATE alkalinity_incidents SET status = 'closed',"
        " resolution = ?, resolved_on = ?, updated_at = ? WHERE id = ?",
        (
            f"corrective event {evidence['id']} followed by fit"
            f" reading {reading_id}",
            on,
            now_iso(),
            incident["id"],
        ),
    )
    conn.execute(
        "UPDATE alkalinity_systems SET status = 'running', updated_at = ?"
        " WHERE code = ?",
        (now_iso(), system["code"]),
    )
    store.audit(
        conn,
        actor,
        "alkalinity_recovered",
        "alkalinity_system",
        str(system["code"]),
        f"incident {incident['id']} ({incident['kind']}) closed by"
        f" fit reading {reading_id} after corrective event"
        f" {evidence['id']}",
    )


def list_readings(
    store: Store, *, system_code: str | None = None, limit: int = 100
) -> list[Row]:
    if system_code is not None:
        _system_row(store, system_code)
        return store.all(
            "SELECT * FROM alkalinity_readings WHERE system_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT ?",
            (validate_code(system_code, "system code"), limit),
        )
    return store.all(
        "SELECT * FROM alkalinity_readings" " ORDER BY read_on DESC, id DESC LIMIT ?",
        (limit,),
    )


def _record_event(
    store: Store,
    actor: str,
    system_code: str,
    *,
    kind: str,
    event_on: str | None,
    amount: float | None = None,
    new_demand_dkh_day: float | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(event_on, "event_on")
    if day > today_iso():
        raise ValidationError("event_on cannot be in the future", code="date_in_future")
    notes = optional_text(notes, "notes")
    amount_value = (
        validate_float(amount, "amount", minimum=0.001, maximum=100_000)
        if amount is not None
        else None
    )
    demand_value = (
        validate_float(
            new_demand_dkh_day,
            "new_demand_dkh_day",
            minimum=0.01,
            maximum=4,
        )
        if new_demand_dkh_day is not None
        else None
    )
    if kind == "refill" and amount_value is None:
        raise ValidationError(
            "a refill must state the amount added", code="amount_required"
        )
    if kind == "adjustment" and demand_value is None:
        raise ValidationError(
            "an adjustment must state the re-measured demand",
            code="demand_required",
        )
    with store.mutate(actor) as conn:
        system = _system_row(store, system_code)
        if system["status"] == "decommissioned":
            raise ConflictError(
                f"dosing system {system['code']} is decommissioned",
                code="system_decommissioned",
            )
        if kind == "co2-change" and system["method"] != "calcium-reactor":
            raise ValidationError(
                "only a calcium reactor has a CO2 cylinder to change",
                code="no_co2_cylinder",
            )
        if day < str(system["installed_on"]):
            raise ValidationError(
                f"event_on {day} predates installation" f" on {system['installed_on']}",
                code="date_before_installed",
            )
        level_before = float(system["consumable_level"])
        if kind == "refill" and amount_value is not None:
            if level_before + amount_value > float(system["consumable_capacity"]):
                raise ValidationError(
                    f"refill of {amount_value:g}"
                    f" {system['consumable_unit']} overfills the"
                    f" {float(system['consumable_capacity']):g}"
                    f" {system['consumable_unit']} capacity"
                    f" (holding {level_before:g})",
                    code="refill_overfills",
                )
        cursor = conn.execute(
            "INSERT INTO alkalinity_events (system_code, kind, event_on,"
            " event_by, amount, level_before, new_demand_dkh_day,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                system["code"],
                kind,
                day,
                actor,
                amount_value,
                level_before,
                demand_value,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        if kind == "refill" and amount_value is not None:
            conn.execute(
                "UPDATE alkalinity_systems SET consumable_level = ?,"
                " last_refill_on = ?, updated_at = ? WHERE code = ?",
                (round(level_before + amount_value, 5), day, now_iso(), system["code"]),
            )
        elif kind == "co2-change":
            conn.execute(
                "UPDATE alkalinity_systems SET co2_remaining_kg ="
                " co2_cylinder_kg, updated_at = ? WHERE code = ?",
                (now_iso(), system["code"]),
            )
        elif kind == "probe-calibration":
            conn.execute(
                "UPDATE alkalinity_systems SET last_probe_calibrated_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), system["code"]),
            )
        elif kind == "pump-calibration":
            conn.execute(
                "UPDATE alkalinity_systems SET last_pump_calibrated_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), system["code"]),
            )
        elif kind == "adjustment" and demand_value is not None:
            conn.execute(
                "UPDATE alkalinity_systems SET demand_dkh_day = ?,"
                " updated_at = ? WHERE code = ?",
                (demand_value, now_iso(), system["code"]),
            )
        store.audit(
            conn,
            actor,
            "alkalinity_event",
            "alkalinity_system",
            str(system["code"]),
            f"{kind} on {day}"
            + (
                f", +{amount_value:g} {system['consumable_unit']}"
                if kind == "refill" and amount_value
                else ""
            )
            + (
                f", demand now {demand_value:g} dKH/day"
                if kind == "adjustment" and demand_value
                else ""
            ),
        )
        result = store.one("SELECT * FROM alkalinity_events WHERE id = ?", (event_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    return result


def refill(
    store: Store,
    actor: str,
    system_code: str,
    *,
    amount: float,
    refilled_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        system_code,
        kind="refill",
        event_on=refilled_on,
        amount=amount,
        notes=notes,
    )


def change_co2(
    store: Store,
    actor: str,
    system_code: str,
    *,
    changed_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, system_code, kind="co2-change", event_on=changed_on, notes=notes
    )


def calibrate_probe(
    store: Store,
    actor: str,
    system_code: str,
    *,
    calibrated_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        system_code,
        kind="probe-calibration",
        event_on=calibrated_on,
        notes=notes,
    )


def calibrate_pump(
    store: Store,
    actor: str,
    system_code: str,
    *,
    calibrated_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        system_code,
        kind="pump-calibration",
        event_on=calibrated_on,
        notes=notes,
    )


def adjust_demand(
    store: Store,
    actor: str,
    system_code: str,
    *,
    demand_dkh_day: float,
    adjusted_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        system_code,
        kind="adjustment",
        event_on=adjusted_on,
        new_demand_dkh_day=demand_dkh_day,
        notes=notes,
    )


def list_events(
    store: Store, *, system_code: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if system_code is not None:
        _system_row(store, system_code)
        clauses.append("system_code = ?")
        params.append(validate_code(system_code, "system code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EVENT_KINDS, "kind"))
    sql = "SELECT * FROM alkalinity_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_on DESC, id DESC"
    return store.all(sql, tuple(params))


def list_incidents(
    store: Store, *, system_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if system_code is not None:
        _system_row(store, system_code)
        clauses.append("system_code = ?")
        params.append(validate_code(system_code, "system code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM alkalinity_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on DESC, id DESC"
    return store.all(sql, tuple(params))


def alkalinity_plan(store: Store, system_code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    system = _decorate(store, _system_row(store, system_code), as_of=day)
    tank_volume = float(system["tank_volume_litres"])
    demand = float(system["demand_dkh_day"])
    meq_needed = required_meq_day(demand, tank_volume)
    method = str(system["method"])
    latest = store.one(
        "SELECT alk_dkh, effluent_alk_dkh, balance_dkh_day, verdict"
        " FROM alkalinity_readings WHERE system_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (system["code"],),
    )
    plan: Row = {
        "system_code": system["code"],
        "tank_code": system["tank_code"],
        "method": method,
        "status": system["status"],
        "as_of": day,
        "target_alk_dkh": system["target_alk_dkh"],
        "demand_dkh_day": demand,
        "required_meq_day": round(meq_needed, 2),
        "consumable_kind": system["consumable_kind"],
        "consumable_level": system["consumable_level"],
        "consumable_capacity": system["consumable_capacity"],
        "consumable_percent": system["consumable_percent"],
        "consumable_days_left": system["consumable_days_left"],
        "projected_consumable_empty_on": (system["projected_consumable_empty_on"]),
        "last_alk_dkh": latest["alk_dkh"] if latest else None,
        "last_balance_dkh_day": (latest["balance_dkh_day"] if latest else None),
        "projected_alk_7d_dkh": (
            round(
                float(latest["alk_dkh"]) + float(latest["balance_dkh_day"]) * 7.0,
                3,
            )
            if latest
            else None
        ),
        "last_verdict": latest["verdict"] if latest else None,
        "next_probe_cal_due_on": system["next_probe_cal_due_on"],
        "next_pump_cal_due_on": system["next_pump_cal_due_on"],
    }
    if method == "calcium-reactor":
        eff_alk = (
            float(latest["effluent_alk_dkh"])
            if latest and latest["effluent_alk_dkh"] is not None
            else None
        )
        tank_alk = (
            float(latest["alk_dkh"]) if latest else float(system["target_alk_dkh"])
        )
        plan["required_effluent_flow_lph"] = (
            round(
                meq_needed / (24.0 * (eff_alk - tank_alk) * MEQ_PER_DKH),
                3,
            )
            if eff_alk is not None and eff_alk > tank_alk
            else None
        )
        co2_burn_day = meq_needed * CO2_MG_PER_MEQ / 1_000_000.0
        plan["co2_remaining_kg"] = system["co2_remaining_kg"]
        plan["co2_days_left"] = (
            round(float(system["co2_remaining_kg"]) / co2_burn_day, 1)
            if system["co2_remaining_kg"] is not None and co2_burn_day > 0
            else None
        )
        plan["media_burn_kg_day"] = round(
            meq_needed * MEDIA_MG_PER_MEQ / 1_000_000.0, 4
        )
    elif method == "kalkwasser":
        plan["required_dose_litres_day"] = round(meq_needed / KALK_MEQ_PER_LITRE, 3)
        plan["evaporation_litres_day"] = system["evaporation_litres_day"]
        plan["max_delivery_dkh_day"] = kalk_max_delivery_dkh_day(
            float(system["evaporation_litres_day"]), tank_volume
        )
    else:
        plan["required_dose_litres_day"] = round(
            meq_needed / float(system["solution_meq_per_litre"]), 4
        )
        # Two-part leaves NaCl behind: ~58.5 mg per meq dosed.
        plan["salt_creep_kg_per_month"] = round(
            meq_needed * 58.5 * 30.0 / 1_000_000.0, 3
        )
    dues = [
        ("probe-calibration", str(system["next_probe_cal_due_on"])),
        ("pump-calibration", str(system["next_pump_cal_due_on"])),
    ]
    if system["projected_consumable_empty_on"]:
        dues.append(("refill", str(system["projected_consumable_empty_on"])))
    plan["next_due"] = min(dues, key=lambda item: item[1])[0]
    plan["next_due_on"] = min(dues, key=lambda item: item[1])[1]
    return plan


def alkalinity_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    items: list[Row] = []
    for system in list_systems(store):
        if system["status"] == "decommissioned":
            continue
        code = str(system["code"])
        if system["status"] == "degraded":
            items.append(
                {
                    "system_code": code,
                    "kind": "degraded",
                    "detail": "open incident needs its corrective event"
                    " and a fit reading",
                }
            )
        if float(system["consumable_percent"]) < CONSUMABLE_NEAR_PERCENT:
            items.append(
                {
                    "system_code": code,
                    "kind": "consumable-low",
                    "detail": f"{system['consumable_kind']}"
                    f" {float(system['consumable_percent']):.0f}% left"
                    f" ({system['consumable_level']:g} of"
                    f" {system['consumable_capacity']:g}"
                    f" {system['consumable_unit']})",
                }
            )
        for kind, due_on in (
            ("probe-calibration-overdue", system["next_probe_cal_due_on"]),
            ("pump-calibration-overdue", system["next_pump_cal_due_on"]),
        ):
            if str(due_on) < day:
                items.append(
                    {
                        "system_code": code,
                        "kind": kind,
                        "detail": f"was due {due_on}",
                    }
                )
        if system["status"] in ("running", "degraded"):
            last = system["last_read_on"]
            if last is None or days_between(str(last), day) > READING_STALE_DAYS:
                items.append(
                    {
                        "system_code": code,
                        "kind": "reading-stale",
                        "detail": f"last reading {last or 'never'}",
                    }
                )
            balance = system["last_balance_dkh_day"]
            if balance is not None and abs(float(balance)) > BALANCE_MARGINAL:
                items.append(
                    {
                        "system_code": code,
                        "kind": "balance-off",
                        "detail": f"balance {float(balance):+g} dKH/day",
                    }
                )
    return {"as_of": day, "due": items, "count": len(items)}


def alkalinity_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    systems = list_systems(store)
    by_status: dict[str, int] = {}
    by_method: dict[str, int] = {}
    for system in systems:
        by_status[str(system["status"])] = by_status.get(str(system["status"]), 0) + 1
        by_method[str(system["method"])] = by_method.get(str(system["method"]), 0) + 1
    verdicts = store.all(
        "SELECT verdict, COUNT(*) AS n FROM alkalinity_readings"
        " WHERE read_on > ? AND read_on <= ? GROUP BY verdict"
        " ORDER BY verdict",
        (add_days(day, -30), day),
    )
    return {
        "as_of": day,
        "systems": len(systems),
        "by_status": by_status,
        "by_method": by_method,
        "degraded": [str(s["code"]) for s in systems if s["status"] == "degraded"],
        "verdicts_30d": {str(v["verdict"]): int(v["n"]) for v in verdicts},
        "open_incidents": int(
            store.scalar(
                "SELECT COUNT(*) FROM alkalinity_incidents" " WHERE status = 'open'"
            )
            or 0
        ),
    }
