"""Protein skimming (foam fractionation): air, foam head and salt loss.

A skimmer is the one filter that removes dissolved organics before
they mineralize, and it fails by physics, not by stopping: the
airline salts up and air draw collapses, the neck fouls and the
foam head cannot climb, the cup fills and overflows back into the
sump, or the foam is set so wet the unit exports tank water --
and with it salt, so salinity slides every time top-off replaces
skimmate with purified water. This module manages skimmers by
those numbers:

* **Sizing is checked against the tank it serves.** Foam
  fractionation needs salt water, so a freshwater tank is refused.
  The rated tank volume must sit within a sane ratio of the actual
  tank: an undersized unit cannot keep up with the bioload, and a
  grossly oversized neck cannot sustain a foam head on a light
  load. Rated air draw per neck cross-section and pump turnover of
  the tank volume are likewise held to plausible bands at
  registration, so a misread rating plate is caught on day one.
* **Readings compute, then freeze.** Each reading records air
  draw, water flow, skimmate collected over the period, salinity
  and foam height, and freezes the air:water ratio, tank turnover
  per day, skimmate rate, neck loading, air health against the
  rating, and the salt mass exported in the skimmate (volume x
  salinity). History never rewrites itself when the pump is later
  serviced.
* **Faults degrade the unit.** Air draw under the collapse floor,
  a cup that overflows during the period, wet skimming fast
  enough to drag salinity down, or a dry neck producing almost
  nothing despite healthy air each degrade the unit and open an
  incident in the same transaction. Recovery needs the matching
  corrective event (airline cleaning or pump service, cup
  emptying, foam adjustment, neck cleaning) followed by a fit
  reading -- one lucky day does not clear it.
* **The cup is a level, not a guess.** Skimmate credits the cup;
  overflow volume is measured, not spilled silently. Emptying is
  an event that records the level it removed.
* **Plans project the cup and the salt.** The plan gives cup days
  left and projected fill date at the recent skimmate rate, salt
  loss per week and the salinity drift it causes under purified
  top-off, air health, and the next service due. The due list
  names full cups, overdue neck/airline/pump service, degraded
  units, stale readings and weak air.
"""

from __future__ import annotations

import math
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

KINDS = ("needle-wheel", "venturi", "beckett", "air-stone")
STATUSES = ("standby", "running", "degraded", "maintenance", "decommissioned")
EVENT_KINDS = (
    "cup-empty",
    "neck-clean",
    "pump-service",
    "airline-clean",
    "adjustment",
)
#: Rated tank volume as a ratio of the actual tank volume.
RATED_RATIO_BAND = (0.4, 4.0)
#: Rated air draw per cm2 of neck cross-section, litres/hour.
NECK_LOADING_BAND = (4.0, 80.0)
#: Pump throughput as tank volumes per day.
TURNOVER_BAND = (0.5, 6.0)
#: Air health (% of rated draw): under the floor the foam collapses.
AIR_COLLAPSE_PERCENT = 55.0
AIR_MARGINAL_PERCENT = 75.0
#: Skimmate rate as % of tank volume per day: over this the unit is
#: exporting tank water (wet skimming) and salinity will slide;
#: under the floor, with healthy air, almost nothing is being
#: fractionated at all.
OVER_SKIM_PERCENT_PER_DAY = 0.02
UNDER_SKIM_PERCENT_PER_DAY = 0.0005
CUP_NEAR_PERCENT = 80.0
NECK_CLEAN_INTERVAL_DAYS = 7
AIRLINE_INTERVAL_DAYS = 90
PUMP_SERVICE_INTERVAL_DAYS = 180
READING_STALE_DAYS = 7

_CORRECTIVE: dict[str, tuple[str, ...]] = {
    "air-loss": ("airline-clean", "pump-service"),
    "cup-overflow": ("cup-empty",),
    "over-skimming": ("adjustment",),
    "under-skimming": ("neck-clean", "adjustment"),
}
_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "standby": ("running", "maintenance", "decommissioned"),
    "running": ("standby", "maintenance", "decommissioned"),
    "degraded": ("decommissioned",),
    "maintenance": ("standby", "decommissioned"),
    "decommissioned": (),
}


def neck_area_cm2(neck_diameter_cm: float) -> float:
    """Cross-section the foam head must climb through."""
    return math.pi * (neck_diameter_cm / 2.0) ** 2


def neck_loading_lph_cm2(air_lph: float, neck_diameter_cm: float) -> float:
    """Air flux through the neck: too low, foam stalls; too high,
    it blows through as wet spray instead of a stable head."""
    return round(air_lph / neck_area_cm2(neck_diameter_cm), 3)


def salt_loss_kg(skimmate_litres: float, salinity_ppt: float) -> float:
    """Salt mass exported in skimmate: ppt is ~grams per litre."""
    return round(skimmate_litres * salinity_ppt / 1000.0, 4)


def salinity_drift_ppt_per_day(
    skimmate_rate_litres_day: float,
    tank_volume_litres: float,
    salinity_ppt: float,
) -> float:
    """Salinity slide if purified top-off replaces the skimmate.

    Every litre of skimmate replaced by RO/DI dilutes the tank by
    that fraction of its salinity; over weeks of wet skimming this
    is how a reef tank quietly walks from 35 to 32 ppt.
    """
    return round(skimmate_rate_litres_day / tank_volume_litres * salinity_ppt, 5)


def _unit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "unit code")
    row = store.one("SELECT * FROM skimmer_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"skimmer {code} does not exist", code="unit_not_found")
    return row


def _tank_row(store: Store, code: str) -> Row:
    row = store.one("SELECT * FROM tanks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"tank {code} does not exist", code="tank_not_found")
    return row


def _recent_rate(store: Store, unit: Row, as_of: str) -> float | None:
    """Recent skimmate rate, litres/day, from the last 30 days."""
    recent = store.one(
        "SELECT COALESCE(SUM(skimmate_litres), 0) AS litres,"
        " COALESCE(SUM(period_days), 0) AS days"
        " FROM skimmer_readings WHERE unit_code = ?"
        " AND read_on > ? AND read_on <= ?",
        (unit["code"], add_days(as_of, -30), as_of),
    )
    if recent and float(recent["days"]) > 0:
        return float(recent["litres"]) / float(recent["days"])
    return None


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    tank = _tank_row(store, str(row["tank_code"]))
    row["tank_volume_litres"] = tank["volume_litres"]
    row["rated_ratio"] = round(
        float(row["rated_tank_volume_litres"]) / float(tank["volume_litres"]), 3
    )
    row["cup_percent"] = percent(
        float(row["cup_level_litres"]), float(row["cup_capacity_litres"])
    )
    row["rated_neck_loading_lph_cm2"] = neck_loading_lph_cm2(
        float(row["rated_air_lph"]), float(row["neck_diameter_cm"])
    )
    rate = _recent_rate(store, row, day)
    row["skimmate_rate_litres_day"] = round(rate, 3) if rate is not None else None
    remaining = float(row["cup_capacity_litres"]) - float(row["cup_level_litres"])
    row["cup_days_left"] = round(remaining / rate, 2) if rate and rate > 0 else None
    row["projected_cup_full_on"] = (
        add_days(day, int(remaining / rate)) if rate and rate > 0 else None
    )
    row["next_neck_clean_due_on"] = add_days(
        str(row["last_neck_cleaned_on"]), NECK_CLEAN_INTERVAL_DAYS
    )
    row["next_airline_due_on"] = add_days(
        str(row["last_airline_cleaned_on"]), AIRLINE_INTERVAL_DAYS
    )
    row["next_pump_service_due_on"] = add_days(
        str(row["last_pump_serviced_on"]), PUMP_SERVICE_INTERVAL_DAYS
    )
    latest = store.one(
        "SELECT read_on, air_health_percent, verdict, salt_loss_kg"
        " FROM skimmer_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_read_on"] = latest["read_on"] if latest else None
    row["last_air_health_percent"] = latest["air_health_percent"] if latest else None
    row["last_verdict"] = latest["verdict"] if latest else None
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM skimmer_incidents"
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
    kind: str = "needle-wheel",
    rated_tank_volume_litres: float,
    neck_diameter_cm: float,
    body_diameter_cm: float,
    pump_flow_lph: float,
    rated_air_lph: float,
    cup_capacity_litres: float,
    cup_level_litres: float = 0.0,
    target_foam_height_cm: float = 10.0,
    installed_on: str | None = None,
    neck_cleaned_on: str | None = None,
    airline_cleaned_on: str | None = None,
    pump_serviced_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "unit code")
    tank_code = validate_code(tank_code, "tank code")
    kind = validate_choice(kind, KINDS, "kind")
    rated_volume = validate_float(
        rated_tank_volume_litres,
        "rated_tank_volume_litres",
        minimum=10,
        maximum=10_000_000,
    )
    neck = validate_float(neck_diameter_cm, "neck_diameter_cm", minimum=2, maximum=200)
    body = validate_float(body_diameter_cm, "body_diameter_cm", minimum=5, maximum=500)
    pump_flow = validate_float(
        pump_flow_lph, "pump_flow_lph", minimum=1, maximum=1_000_000
    )
    rated_air = validate_float(
        rated_air_lph, "rated_air_lph", minimum=1, maximum=1_000_000
    )
    cup_capacity = validate_float(
        cup_capacity_litres,
        "cup_capacity_litres",
        minimum=0.1,
        maximum=100_000,
    )
    cup_level = validate_float(
        cup_level_litres, "cup_level_litres", minimum=0, maximum=100_000
    )
    foam_target = validate_float(
        target_foam_height_cm, "target_foam_height_cm", minimum=1, maximum=200
    )
    if neck >= body:
        raise ValidationError(
            f"neck diameter {neck:g} cm is not narrower than the"
            f" {body:g} cm body; the foam head has no neck to climb",
            code="neck_not_narrower_than_body",
        )
    if cup_level > cup_capacity:
        raise ValidationError(
            f"cup level {cup_level:g} L exceeds the {cup_capacity:g} L cup",
            code="cup_over_capacity",
        )
    installed = date_or_today(installed_on, "installed_on")
    dates = {
        "last_neck_cleaned_on": date_or_today(
            neck_cleaned_on or installed, "neck_cleaned_on"
        ),
        "last_airline_cleaned_on": date_or_today(
            airline_cleaned_on or installed, "airline_cleaned_on"
        ),
        "last_pump_serviced_on": date_or_today(
            pump_serviced_on or installed, "pump_serviced_on"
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
    with store.mutate(actor) as conn:
        tank = _tank_row(store, tank_code)
        if tank["salinity_class"] == "fresh":
            raise ValidationError(
                f"tank {tank_code} is freshwater; foam fractionation"
                " needs salt water to form a stable foam head",
                code="foam_fractionation_freshwater",
            )
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank_code} is decommissioned",
                code="tank_decommissioned",
            )
        tank_volume = float(tank["volume_litres"])
        ratio = rated_volume / tank_volume
        low, high = RATED_RATIO_BAND
        if not low <= ratio <= high:
            raise ValidationError(
                f"a skimmer rated for {rated_volume:g} L on a"
                f" {tank_volume:g} L tank is a {ratio:.2f}x match,"
                f" outside the sane {low:g}-{high:g}x band;"
                " undersized units cannot keep up and oversized"
                " necks cannot sustain a foam head",
                code="rated_volume_mismatch",
            )
        loading = neck_loading_lph_cm2(rated_air, neck)
        low, high = NECK_LOADING_BAND
        if not low <= loading <= high:
            raise ValidationError(
                f"rated air {rated_air:g} l/h through a {neck:g} cm"
                f" neck is {loading:g} l/h/cm2, outside the plausible"
                f" {low:g}-{high:g} band; check the rating plate",
                code="neck_loading_out_of_band",
            )
        turnover = pump_flow * 24.0 / tank_volume
        low, high = TURNOVER_BAND
        if not low <= turnover <= high:
            raise ValidationError(
                f"pump flow {pump_flow:g} l/h turns the tank over"
                f" {turnover:.2f} times a day, outside the sane"
                f" {low:g}-{high:g} band for a skimmer feed",
                code="turnover_out_of_band",
            )
        if conn.execute(
            "SELECT code FROM skimmer_units WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"skimmer {code} already exists", code="unit_exists")
        conn.execute(
            "INSERT INTO skimmer_units (code, tank_code, kind,"
            " rated_tank_volume_litres, neck_diameter_cm,"
            " body_diameter_cm, pump_flow_lph, rated_air_lph,"
            " cup_capacity_litres, cup_level_litres,"
            " target_foam_height_cm, status, installed_on,"
            " last_cup_emptied_on, last_neck_cleaned_on,"
            " last_airline_cleaned_on, last_pump_serviced_on,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, 'standby', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank_code,
                kind,
                rated_volume,
                neck,
                body,
                pump_flow,
                rated_air,
                cup_capacity,
                cup_level,
                foam_target,
                installed,
                installed,
                dates["last_neck_cleaned_on"],
                dates["last_airline_cleaned_on"],
                dates["last_pump_serviced_on"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "skimmer_registered",
            "skimmer_unit",
            code,
            f"{kind} skimmer on tank {tank_code}, rated"
            f" {rated_volume:g} L ({ratio:.2f}x tank), air"
            f" {rated_air:g} l/h, cup {cup_capacity:g} L",
        )
    return get_unit(store, code)


def list_units(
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
    sql = "SELECT * FROM skimmer_units"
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
        unit = _unit_row(store, code)
        current = str(unit["status"])
        if status == current:
            raise ConflictError(
                f"skimmer {unit['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            hint = (
                "; a degraded skimmer recovers through its corrective"
                " event and a fit reading"
                if current == "degraded"
                else ""
            )
            raise ConflictError(
                f"a {current} skimmer cannot move to {status} directly{hint}",
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE skimmer_units SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "skimmer_status",
            "skimmer_unit",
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
) -> int:
    conn.execute(
        "UPDATE skimmer_units SET status = 'degraded', updated_at = ?"
        " WHERE code = ?",
        (now_iso(), unit["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO skimmer_incidents (unit_code, kind, opened_on,"
        " cause, reading_id, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (unit["code"], kind, on, cause, reading_id, now_iso(), now_iso()),
    )
    incident_id = int(cursor.lastrowid or 0)
    store.audit(
        conn,
        actor,
        "skimmer_incident_opened",
        "skimmer_unit",
        str(unit["code"]),
        f"incident {incident_id} ({kind}): {cause}",
    )
    return incident_id


def record_reading(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    air_lph: float,
    water_flow_lph: float,
    skimmate_litres: float,
    salinity_ppt: float,
    foam_height_cm: float,
    period_days: float | None = None,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    air = validate_float(air_lph, "air_lph", minimum=0, maximum=1_000_000)
    water = validate_float(
        water_flow_lph, "water_flow_lph", minimum=0, maximum=1_000_000
    )
    skimmate = validate_float(
        skimmate_litres, "skimmate_litres", minimum=0, maximum=100_000
    )
    salinity = validate_float(salinity_ppt, "salinity_ppt", minimum=0, maximum=60)
    foam = validate_float(foam_height_cm, "foam_height_cm", minimum=0, maximum=500)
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
        unit = _unit_row(store, unit_code)
        if unit["status"] not in ("running", "degraded"):
            raise ConflictError(
                f"skimmer {unit['code']} is {unit['status']}; readings"
                " need a running (or degraded, proving recovery) unit",
                code="unit_not_running",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                f"read_on {day} predates installation" f" on {unit['installed_on']}",
                code="date_before_installed",
            )
        tank = _tank_row(store, str(unit["tank_code"]))
        tank_volume = float(tank["volume_litres"])
        if period is None:
            previous = store.one(
                "SELECT MAX(read_on) AS last_on FROM skimmer_readings"
                " WHERE unit_code = ?",
                (unit["code"],),
            )
            anchor = (
                str(previous["last_on"])
                if previous and previous["last_on"]
                else str(unit["last_cup_emptied_on"])
            )
            period = float(max(1, days_between(anchor, day)))
        rate = skimmate / period
        rate_percent = rate / tank_volume * 100.0
        air_health = percent(air, float(unit["rated_air_lph"]))
        cup_before = float(unit["cup_level_litres"])
        cup_capacity = float(unit["cup_capacity_litres"])
        overflow = max(0.0, cup_before + skimmate - cup_capacity)
        cup_after = min(cup_capacity, cup_before + skimmate)
        foam_target = float(unit["target_foam_height_cm"])
        if overflow > 0:
            verdict = "cup-overflow"
            cause = (
                f"skimmate {skimmate:g} L over {period:g} days"
                f" overflowed the {cup_capacity:g} L cup by"
                f" {overflow:.2f} L back toward the sump"
            )
        elif air_health < AIR_COLLAPSE_PERCENT:
            verdict = "air-loss"
            cause = (
                f"air draw {air:g} l/h is {air_health:.0f}% of the"
                f" {float(unit['rated_air_lph']):g} l/h rating; the"
                " foam head cannot form -- airline or pump fault"
            )
        elif rate_percent > OVER_SKIM_PERCENT_PER_DAY:
            verdict = "over-skimming"
            cause = (
                f"skimmate rate {rate:.2f} L/day is"
                f" {rate_percent:.4f}% of tank volume daily; the unit"
                " is exporting tank water and salinity will slide"
                f" {salinity_drift_ppt_per_day(rate, tank_volume, salinity):g}"
                " ppt/day under purified top-off"
            )
        elif rate_percent < UNDER_SKIM_PERCENT_PER_DAY and foam < foam_target * 0.5:
            verdict = "under-skimming"
            cause = (
                f"skimmate rate {rate:.3f} L/day with foam at"
                f" {foam:g} cm against a {foam_target:g} cm target"
                " despite healthy air; the neck is fouled or the"
                " foam is set too dry"
            )
        elif (
            air_health < AIR_MARGINAL_PERCENT
            or percent(cup_after, cup_capacity) > CUP_NEAR_PERCENT
            or not foam_target * 0.5 <= foam <= foam_target * 1.5
        ):
            verdict = "marginal"
            cause = ""
        else:
            verdict = "fit"
            cause = ""
        cursor = conn.execute(
            "INSERT INTO skimmer_readings (unit_code, read_on, read_by,"
            " air_lph, water_flow_lph, skimmate_litres, period_days,"
            " salinity_ppt, foam_height_cm, target_foam_height_cm,"
            " air_water_ratio,"
            " turnover_per_day, skimmate_rate_litres_day, salt_loss_kg,"
            " neck_loading_lph_cm2, air_health_percent, cup_level_after,"
            " overflow_litres, verdict, notes, created_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                day,
                actor,
                air,
                water,
                skimmate,
                period,
                salinity,
                foam,
                foam_target,
                round(air / water, 4) if water > 0 else 0.0,
                round(water * 24.0 / tank_volume, 3),
                round(rate, 4),
                salt_loss_kg(skimmate, salinity),
                neck_loading_lph_cm2(air, float(unit["neck_diameter_cm"])),
                round(air_health, 2),
                round(cup_after, 3),
                round(overflow, 3),
                verdict,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE skimmer_units SET cup_level_litres = ?,"
            " updated_at = ? WHERE code = ?",
            (round(cup_after, 3), now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "skimmer_reading",
            "skimmer_unit",
            str(unit["code"]),
            f"air {air:g} l/h ({air_health:.0f}% of rated),"
            f" skimmate {skimmate:g} L over {period:g} days,"
            f" salt loss {salt_loss_kg(skimmate, salinity):g} kg,"
            f" verdict {verdict}",
        )
        if verdict in _CORRECTIVE:
            open_row = store.one(
                "SELECT id, kind FROM skimmer_incidents"
                " WHERE unit_code = ? AND status = 'open'",
                (unit["code"],),
            )
            if open_row is None:
                _open_incident(
                    conn,
                    store,
                    actor,
                    unit,
                    kind=verdict,
                    on=day,
                    cause=cause,
                    reading_id=reading_id,
                )
            elif str(open_row["kind"]) != verdict:
                conn.execute(
                    "UPDATE skimmer_incidents SET kind = ?, cause = ?,"
                    " reading_id = ?, updated_at = ? WHERE id = ?",
                    (verdict, cause, reading_id, now_iso(), open_row["id"]),
                )
                store.audit(
                    conn,
                    actor,
                    "skimmer_incident_reclassified",
                    "skimmer_unit",
                    str(unit["code"]),
                    f"incident {open_row['id']} now {verdict}: {cause}",
                )
        elif verdict == "fit" and unit["status"] == "degraded":
            _try_recover(conn, store, actor, unit, on=day, reading_id=reading_id)
        result = store.one("SELECT * FROM skimmer_readings WHERE id = ?", (reading_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    result["unit_status"] = _unit_row(store, unit_code)["status"]
    return result


def _try_recover(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    unit: Row,
    *,
    on: str,
    reading_id: int,
) -> None:
    incident = store.one(
        "SELECT * FROM skimmer_incidents WHERE unit_code = ?" " AND status = 'open'",
        (unit["code"],),
    )
    if incident is None:
        return
    kinds = _CORRECTIVE[str(incident["kind"])]
    placeholders = ", ".join("?" for _ in kinds)
    evidence = store.one(
        "SELECT id FROM skimmer_events WHERE unit_code = ?"  # noqa: S608
        f" AND kind IN ({placeholders}) AND event_on >= ?"
        " ORDER BY event_on, id LIMIT 1",
        (unit["code"], *kinds, incident["opened_on"]),
    )
    if evidence is None:
        return
    conn.execute(
        "UPDATE skimmer_incidents SET status = 'closed',"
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
        "UPDATE skimmer_units SET status = 'running', updated_at = ?" " WHERE code = ?",
        (now_iso(), unit["code"]),
    )
    store.audit(
        conn,
        actor,
        "skimmer_recovered",
        "skimmer_unit",
        str(unit["code"]),
        f"incident {incident['id']} ({incident['kind']}) closed by"
        f" fit reading {reading_id} after corrective event"
        f" {evidence['id']}",
    )


def list_readings(
    store: Store, *, unit_code: str | None = None, limit: int = 100
) -> list[Row]:
    if unit_code is not None:
        _unit_row(store, unit_code)
        return store.all(
            "SELECT * FROM skimmer_readings WHERE unit_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT ?",
            (validate_code(unit_code, "unit code"), limit),
        )
    return store.all(
        "SELECT * FROM skimmer_readings" " ORDER BY read_on DESC, id DESC LIMIT ?",
        (limit,),
    )


def _record_event(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    kind: str,
    event_on: str | None,
    foam_height_after_cm: float | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(event_on, "event_on")
    if day > today_iso():
        raise ValidationError("event_on cannot be in the future", code="date_in_future")
    notes = optional_text(notes, "notes")
    foam_after = (
        validate_float(
            foam_height_after_cm,
            "foam_height_after_cm",
            minimum=1,
            maximum=200,
        )
        if foam_height_after_cm is not None
        else None
    )
    if kind == "adjustment" and foam_after is None:
        raise ValidationError(
            "an adjustment must state the new foam height target",
            code="foam_height_required",
        )
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"skimmer {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                f"event_on {day} predates installation" f" on {unit['installed_on']}",
                code="date_before_installed",
            )
        cup_before = float(unit["cup_level_litres"])
        cursor = conn.execute(
            "INSERT INTO skimmer_events (unit_code, kind, event_on,"
            " event_by, cup_level_before, foam_height_after_cm,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (unit["code"], kind, day, actor, cup_before, foam_after, notes, now_iso()),
        )
        event_id = int(cursor.lastrowid or 0)
        updates = {
            "cup-empty": ("cup_level_litres = 0, last_cup_emptied_on = ?",),
            "neck-clean": ("last_neck_cleaned_on = ?",),
            "airline-clean": ("last_airline_cleaned_on = ?",),
            "pump-service": ("last_pump_serviced_on = ?",),
        }
        if kind in updates:
            conn.execute(
                f"UPDATE skimmer_units SET {updates[kind][0]},"  # noqa: S608
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), unit["code"]),
            )
        elif kind == "adjustment":
            conn.execute(
                "UPDATE skimmer_units SET target_foam_height_cm = ?,"
                " updated_at = ? WHERE code = ?",
                (foam_after, now_iso(), unit["code"]),
            )
        store.audit(
            conn,
            actor,
            "skimmer_event",
            "skimmer_unit",
            str(unit["code"]),
            f"{kind} on {day}"
            + (f", cup held {cup_before:g} L" if kind == "cup-empty" else "")
            + (
                f", foam target now {foam_after:g} cm"
                if kind == "adjustment" and foam_after
                else ""
            ),
        )
        result = store.one("SELECT * FROM skimmer_events WHERE id = ?", (event_id,))
    if result is None:  # pragma: no cover - inserted above
        raise ConflictError("row vanished", code="internal")
    return result


def empty_cup(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    emptied_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, unit_code, kind="cup-empty", event_on=emptied_on, notes=notes
    )


def clean_neck(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    cleaned_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, unit_code, kind="neck-clean", event_on=cleaned_on, notes=notes
    )


def clean_airline(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    cleaned_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, unit_code, kind="airline-clean", event_on=cleaned_on, notes=notes
    )


def service_pump(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    serviced_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store, actor, unit_code, kind="pump-service", event_on=serviced_on, notes=notes
    )


def adjust_foam(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    foam_height_cm: float,
    adjusted_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        unit_code,
        kind="adjustment",
        event_on=adjusted_on,
        foam_height_after_cm=foam_height_cm,
        notes=notes,
    )


def list_events(
    store: Store, *, unit_code: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        _unit_row(store, unit_code)
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, EVENT_KINDS, "kind"))
    sql = "SELECT * FROM skimmer_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_on DESC, id DESC"
    return store.all(sql, tuple(params))


def list_incidents(
    store: Store, *, unit_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        _unit_row(store, unit_code)
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM skimmer_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on DESC, id DESC"
    return store.all(sql, tuple(params))


def skimmer_plan(store: Store, unit_code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    unit = _decorate(store, _unit_row(store, unit_code), as_of=day)
    tank_volume = float(unit["tank_volume_litres"])
    rate = unit["skimmate_rate_litres_day"]
    latest = store.one(
        "SELECT salinity_ppt, air_health_percent, verdict"
        " FROM skimmer_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (unit["code"],),
    )
    salinity = float(latest["salinity_ppt"]) if latest else 35.0
    plan: Row = {
        "unit_code": unit["code"],
        "tank_code": unit["tank_code"],
        "status": unit["status"],
        "as_of": day,
        "cup_level_litres": unit["cup_level_litres"],
        "cup_capacity_litres": unit["cup_capacity_litres"],
        "cup_percent": unit["cup_percent"],
        "skimmate_rate_litres_day": rate,
        "cup_days_left": unit["cup_days_left"],
        "projected_cup_full_on": unit["projected_cup_full_on"],
        "salt_loss_kg_per_week": (
            round(salt_loss_kg(float(rate) * 7.0, salinity), 3)
            if rate is not None
            else None
        ),
        "salinity_drift_ppt_per_week": (
            round(
                salinity_drift_ppt_per_day(float(rate), tank_volume, salinity) * 7.0,
                4,
            )
            if rate is not None
            else None
        ),
        "air_health_percent": (latest["air_health_percent"] if latest else None),
        "last_verdict": latest["verdict"] if latest else None,
        "next_neck_clean_due_on": unit["next_neck_clean_due_on"],
        "next_airline_due_on": unit["next_airline_due_on"],
        "next_pump_service_due_on": unit["next_pump_service_due_on"],
    }
    dues = [
        ("neck-clean", str(unit["next_neck_clean_due_on"])),
        ("airline-clean", str(unit["next_airline_due_on"])),
        ("pump-service", str(unit["next_pump_service_due_on"])),
    ]
    if unit["projected_cup_full_on"]:
        dues.append(("cup-empty", str(unit["projected_cup_full_on"])))
    plan["next_due"] = min(dues, key=lambda item: item[1])[0]
    plan["next_due_on"] = min(dues, key=lambda item: item[1])[1]
    return plan


def skimmer_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    items: list[Row] = []
    for unit in list_units(store):
        if unit["status"] == "decommissioned":
            continue
        code = str(unit["code"])
        if unit["status"] == "degraded":
            items.append(
                {
                    "unit_code": code,
                    "kind": "degraded",
                    "detail": "open incident needs its corrective event"
                    " and a fit reading",
                }
            )
        if float(unit["cup_percent"]) > CUP_NEAR_PERCENT:
            items.append(
                {
                    "unit_code": code,
                    "kind": "cup-nearly-full",
                    "detail": f"cup {unit['cup_percent']:.0f}% full"
                    f" ({unit['cup_level_litres']:g} of"
                    f" {unit['cup_capacity_litres']:g} L)",
                }
            )
        for kind, due_on in (
            ("neck-clean-overdue", unit["next_neck_clean_due_on"]),
            ("airline-overdue", unit["next_airline_due_on"]),
            ("pump-service-overdue", unit["next_pump_service_due_on"]),
        ):
            if str(due_on) < day:
                items.append(
                    {
                        "unit_code": code,
                        "kind": kind,
                        "detail": f"was due {due_on}",
                    }
                )
        if unit["status"] in ("running", "degraded"):
            last = unit["last_read_on"]
            if last is None or days_between(str(last), day) > READING_STALE_DAYS:
                items.append(
                    {
                        "unit_code": code,
                        "kind": "reading-stale",
                        "detail": f"last reading {last or 'never'}",
                    }
                )
            health = unit["last_air_health_percent"]
            if health is not None and float(health) < AIR_MARGINAL_PERCENT:
                items.append(
                    {
                        "unit_code": code,
                        "kind": "air-weak",
                        "detail": f"air health {float(health):.0f}% of rated",
                    }
                )
    return {"as_of": day, "due": items, "count": len(items)}


def skimmer_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    units = list_units(store)
    by_status: dict[str, int] = {}
    for unit in units:
        by_status[str(unit["status"])] = by_status.get(str(unit["status"]), 0) + 1
    totals = store.one(
        "SELECT COALESCE(SUM(skimmate_litres), 0) AS litres,"
        " COALESCE(SUM(salt_loss_kg), 0) AS salt_kg,"
        " COALESCE(SUM(overflow_litres), 0) AS overflow_litres,"
        " COUNT(*) AS readings FROM skimmer_readings"
        " WHERE read_on > ? AND read_on <= ?",
        (add_days(day, -30), day),
    )
    verdicts = store.all(
        "SELECT verdict, COUNT(*) AS n FROM skimmer_readings"
        " WHERE read_on > ? AND read_on <= ? GROUP BY verdict"
        " ORDER BY verdict",
        (add_days(day, -30), day),
    )
    return {
        "as_of": day,
        "units": len(units),
        "by_status": by_status,
        "degraded": [str(u["code"]) for u in units if u["status"] == "degraded"],
        "readings_30d": int(totals["readings"]) if totals else 0,
        "skimmate_litres_30d": (round(float(totals["litres"]), 2) if totals else 0.0),
        "salt_loss_kg_30d": (round(float(totals["salt_kg"]), 3) if totals else 0.0),
        "overflow_litres_30d": (
            round(float(totals["overflow_litres"]), 2) if totals else 0.0
        ),
        "verdicts_30d": {str(v["verdict"]): int(v["n"]) for v in verdicts},
        "open_incidents": int(
            store.scalar(
                "SELECT COUNT(*) FROM skimmer_incidents" " WHERE status = 'open'"
            )
            or 0
        ),
    }
