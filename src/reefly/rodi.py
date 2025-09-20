"""RO/DI water production: membranes, resin life, quality gates.

The purified-water plant is what every salt mix and top-off
depends on, and it fails quietly: membranes foul, carbon exhausts
and lets chlorine through to destroy the membrane, and DI resin
breaks through so the "pure" water carries salts again. This
module manages the plant by its physics, not as a register:

* **A unit is sized by membrane class.** Tap-water, brackish and
  seawater membranes each have a sane rated-recovery band, a
  rejection floor and a plausible feed-TDS range; a rated product
  flow the membrane count and size cannot support is refused at
  registration, as is a recovery outside the class band.
* **Readings compute, then freeze.** Each reading records feed,
  post-membrane and post-DI TDS, pressures, temperature, flows and
  the product volume made since the last reading, and freezes
  salt rejection (1 - product/feed), temperature-normalized
  product flow (corrected to 25 C at ~3%/C), recovery, the DI
  resin equivalents consumed by the ionic load, carbon chlorine
  load, and a verdict. History never rewrites itself when resin
  or membranes are later changed.
* **Quality gates degrade the unit.** Post-DI TDS over the
  breakthrough threshold, rejection under the class floor, a
  prefilter pressure drop past the clog limit, or production
  through exhausted carbon with chlorine in the feed each degrade
  the unit and open an incident in the same transaction; stored
  product water is flagged unfit and draws are refused.
  Recovery needs the matching corrective event (resin change,
  membrane cleaning/replacement, prefilter change, carbon
  change) followed by a fit reading -- a lucky dilute feed day
  alone does not clear it.
* **Consumables have lifecycles.** Resin capacity in equivalents
  is consumed by post-membrane TDS x volume and projected to an
  exhaustion date at the recent usage rate; carbon chlorine
  capacity is consumed by feed throughput x feed chlorine;
  prefilters fall due by age or pressure drop; membrane cleaning
  (CIP) records before/after normalized flow and its recovery;
  membrane replacement resets the rejection baseline, which the
  first fit reading re-establishes.
* **Storage is a level, not a guess.** Production credits the
  purified-water store (overflow is refused, not spilled
  silently); draws for salt mixing and top-off debit it and are
  refused beyond the level or while the water is unfit.
* **Plans project the consumables.** The plan gives resin days
  left and projected exhaustion, membrane health against its
  baseline and rated flow, carbon remaining, storage cover, and
  the next consumable due. The due list names resin near
  exhaustion, overdue prefilters and sanitization, carbon near
  or past exhaustion, rejection trending down from baseline,
  degraded units, stale readings and low storage.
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
    validate_int,
)

#: Membrane classes: sane rated-recovery band (%), rejection
#: floor (%), and plausible feed TDS range (ppm). Seawater
#: membranes reject ~99.5% at 25-55% recovery; brackish elements
#: run high recovery; small tap-water systems run low recovery
#: to keep concentrate scaling in check.
MEMBRANE_CLASSES: dict[str, dict[str, tuple[float, float]]] = {
    "tap-water": {
        "recovery": (15.0, 75.0),
        "rejection_floor": (95.0, 95.0),
        "feed_tds": (50.0, 2000.0),
    },
    "brackish": {
        "recovery": (50.0, 85.0),
        "rejection_floor": (97.0, 97.0),
        "feed_tds": (1000.0, 20000.0),
    },
    "seawater": {
        "recovery": (25.0, 55.0),
        "rejection_floor": (98.5, 98.5),
        "feed_tds": (20000.0, 45000.0),
    },
}
#: Maximum plausible rated product flow per membrane, by nominal
#: diameter: a 2.5" element makes tens of litres an hour, a 4"
#: element hundreds, an 8" element well over a thousand.
MAX_FLOW_PER_MEMBRANE: tuple[tuple[float, float], ...] = (
    (3.0, 40.0),
    (5.0, 600.0),
    (9.0, 2000.0),
    (12.0, 4000.0),
)
#: Usable mixed-bed DI resin capacity, equivalents per litre.
RESIN_EQ_PER_LITRE = 0.8
#: TDS as CaCO3: 50,000 mg per equivalent, so eq = ppm x L / 50000.
MG_PER_EQUIVALENT = 50_000.0
#: Chlorine a litre of activated carbon neutralizes before
#: breakthrough, grams (a 10" block, ~0.5 L, is rated around
#: 20,000 L at 0.5 mg/L chlorine: 10 g, i.e. 20 g/L).
CARBON_CHLORINE_G_PER_LITRE = 20.0
#: Post-DI TDS gates, ppm: over the marginal line the resin is
#: nearly spent; over breakthrough the product is unfit.
DI_MARGINAL_PPM = 1.0
DI_BREAKTHROUGH_PPM = 2.0
#: Prefilter pressure drop that means clogged, bar.
PREFILTER_CLOG_DROP_BAR = 0.7
PREFILTER_INTERVAL_DAYS = 90
SANITIZATION_INTERVAL_DAYS = 180
MEMBRANE_LIFE_DAYS = 3 * 365
READING_STALE_DAYS = 7
RESIN_NEAR_PERCENT = 20.0
CARBON_NEAR_PERCENT = 20.0
STORAGE_LOW_PERCENT = 20.0
#: Rejection this far (points) under baseline is a downtrend.
REJECTION_TREND_POINTS = 0.5
STATUSES = ("running", "standby", "degraded", "maintenance", "decommissioned")
EVENT_KINDS = (
    "resin-change",
    "membrane-replacement",
    "membrane-cleaning",
    "prefilter-change",
    "carbon-change",
    "sanitization",
)
DRAW_PURPOSES = ("salt-mixing", "top-off", "rinse", "other")
#: The corrective event each incident kind demands before a fit
#: reading may close it.
_CORRECTIVE: dict[str, tuple[str, ...]] = {
    "resin-breakthrough": ("resin-change",),
    "membrane-failure": ("membrane-cleaning", "membrane-replacement"),
    "prefilter-clogged": ("prefilter-change",),
    "chlorine-breakthrough": ("carbon-change",),
}
_MANUAL_MOVES: dict[str, tuple[str, ...]] = {
    "running": ("standby", "maintenance", "decommissioned"),
    "standby": ("running", "maintenance", "decommissioned"),
    "degraded": ("decommissioned",),
    "maintenance": ("standby", "decommissioned"),
    "decommissioned": (),
}


def rejection_percent(feed_tds_ppm: float, product_tds_ppm: float) -> float:
    """Salt rejection: the share of feed salts the membrane stops."""
    return round((1.0 - product_tds_ppm / feed_tds_ppm) * 100.0, 3)


def normalized_flow_lph(product_flow_lph: float, temperature_c: float) -> float:
    """Product flow corrected to 25 C (~3%/C permeate flux change).

    Warm feed flatters a fouled membrane; normalizing strips the
    weather out so readings across seasons compare honestly.
    """
    return float(round(product_flow_lph / (1.03 ** (temperature_c - 25.0)), 2))


def resin_consumed_eq(product_tds_ppm: float, volume_litres: float) -> float:
    """DI equivalents spent polishing ``volume_litres`` at a TDS."""
    return round(product_tds_ppm * volume_litres / MG_PER_EQUIVALENT, 6)


def max_rated_flow_lph(membrane_count: int, membrane_size_inches: float) -> float:
    for diameter, per_membrane in MAX_FLOW_PER_MEMBRANE:
        if membrane_size_inches <= diameter:
            return membrane_count * per_membrane
    return membrane_count * MAX_FLOW_PER_MEMBRANE[-1][1]  # pragma: no cover


def _unit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "unit code")
    row = store.one("SELECT * FROM rodi_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"RO/DI unit {code} does not exist",
            code="unit_not_found",
        )
    return row


def _resin_remaining_percent(unit: Row) -> float:
    capacity = float(unit["resin_capacity_eq"])
    remaining = capacity - float(unit["resin_consumed_eq"])
    return round(max(0.0, remaining) / capacity * 100.0, 2)


def _carbon_capacity_g(unit: Row) -> float:
    return float(unit["carbon_volume_litres"]) * CARBON_CHLORINE_G_PER_LITRE


def _carbon_remaining_percent(unit: Row) -> float:
    capacity = _carbon_capacity_g(unit)
    remaining = capacity - float(unit["carbon_chlorine_consumed_g"])
    return round(max(0.0, remaining) / capacity * 100.0, 2)


def _resin_rate_eq_per_day(store: Store, unit: Row, as_of: str) -> float | None:
    """Recent resin burn rate: last 30 days of readings, else overall."""
    recent = store.one(
        "SELECT COALESCE(SUM(resin_consumed_eq), 0) AS eq,"
        " MIN(read_on) AS first_on FROM rodi_readings"
        " WHERE unit_code = ? AND read_on > ? AND read_on <= ?"
        " AND read_on >= ?",
        (
            unit["code"],
            add_days(as_of, -30),
            as_of,
            unit["resin_installed_on"],
        ),
    )
    if recent and float(recent["eq"]) > 0 and recent["first_on"]:
        span = max(1, days_between(str(recent["first_on"]), as_of))
        return float(recent["eq"]) / span
    consumed = float(unit["resin_consumed_eq"])
    age = days_between(str(unit["resin_installed_on"]), as_of)
    if consumed > 0 and age > 0:
        return consumed / age
    return None


def _projected_exhaustion(store: Store, unit: Row, as_of: str) -> str | None:
    remaining = float(unit["resin_capacity_eq"]) - float(unit["resin_consumed_eq"])
    if remaining <= 0:
        return as_of
    rate = _resin_rate_eq_per_day(store, unit, as_of)
    if not rate:
        return None
    return add_days(as_of, int(remaining / rate))


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["rejection_floor_percent"] = MEMBRANE_CLASSES[str(row["membrane_class"])][
        "rejection_floor"
    ][0]
    row["resin_remaining_percent"] = _resin_remaining_percent(row)
    row["carbon_remaining_percent"] = _carbon_remaining_percent(row)
    row["storage_percent"] = percent(
        float(row["storage_level_litres"]),
        float(row["storage_capacity_litres"]),
    )
    row["product_water_fit"] = row["status"] != "degraded"
    row["projected_resin_exhaustion_on"] = _projected_exhaustion(store, row, day)
    row["next_prefilter_due_on"] = add_days(
        str(row["prefilter_installed_on"]), PREFILTER_INTERVAL_DAYS
    )
    row["next_sanitization_due_on"] = add_days(
        str(row["last_sanitized_on"]), SANITIZATION_INTERVAL_DAYS
    )
    latest = store.one(
        "SELECT read_on, rejection_percent, normalized_flow_lph,"
        " di_tds_ppm, verdict FROM rodi_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_read_on"] = latest["read_on"] if latest else None
    row["last_rejection_percent"] = latest["rejection_percent"] if latest else None
    row["last_normalized_flow_lph"] = latest["normalized_flow_lph"] if latest else None
    row["last_di_tds_ppm"] = latest["di_tds_ppm"] if latest else None
    row["last_verdict"] = latest["verdict"] if latest else None
    row["open_incidents"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM rodi_incidents"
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
    result["draws"] = list_draws(store, unit_code=code, limit=20)
    return result


def create_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    membrane_class: str = "tap-water",
    membrane_count: int,
    membrane_size_inches: float,
    rated_flow_lph: float,
    rated_recovery_percent: float,
    sediment_micron: float = 5.0,
    carbon_micron: float = 5.0,
    carbon_volume_litres: float,
    resin_volume_litres: float,
    storage_capacity_litres: float,
    storage_level_litres: float = 0.0,
    baseline_rejection_percent: float | None = None,
    installed_on: str | None = None,
    membrane_installed_on: str | None = None,
    resin_installed_on: str | None = None,
    prefilter_installed_on: str | None = None,
    carbon_installed_on: str | None = None,
    sanitized_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "unit code")
    membrane_class = validate_choice(
        membrane_class, tuple(MEMBRANE_CLASSES), "membrane_class"
    )
    count = validate_int(membrane_count, "membrane_count", minimum=1, maximum=64)
    size = validate_float(
        membrane_size_inches, "membrane_size_inches", minimum=1, maximum=12
    )
    rated_flow = validate_float(
        rated_flow_lph, "rated_flow_lph", minimum=0.1, maximum=100_000
    )
    recovery = validate_float(
        rated_recovery_percent,
        "rated_recovery_percent",
        minimum=5,
        maximum=90,
    )
    sediment = validate_float(
        sediment_micron, "sediment_micron", minimum=0.1, maximum=100
    )
    carbon_micron = validate_float(
        carbon_micron, "carbon_micron", minimum=0.1, maximum=100
    )
    carbon_volume = validate_float(
        carbon_volume_litres, "carbon_volume_litres", minimum=0.1, maximum=10_000
    )
    resin_volume = validate_float(
        resin_volume_litres, "resin_volume_litres", minimum=0.1, maximum=10_000
    )
    storage_capacity = validate_float(
        storage_capacity_litres,
        "storage_capacity_litres",
        minimum=1,
        maximum=10_000_000,
    )
    storage_level = validate_float(
        storage_level_litres,
        "storage_level_litres",
        minimum=0,
        maximum=10_000_000,
    )
    baseline = (
        validate_float(
            baseline_rejection_percent,
            "baseline_rejection_percent",
            minimum=50,
            maximum=100,
        )
        if baseline_rejection_percent is not None
        else None
    )
    band = MEMBRANE_CLASSES[membrane_class]
    low, high = band["recovery"]
    if not low <= recovery <= high:
        raise ValidationError(
            f"a {membrane_class} unit rated at {recovery:g}% recovery"
            f" is outside the sane {low:g}-{high:g}% band for its"
            " class; check the membrane class or the rating",
            code="recovery_out_of_band",
        )
    floor = band["rejection_floor"][0]
    if baseline is not None and baseline < floor:
        raise ValidationError(
            f"a baseline rejection of {baseline:g}% is already under"
            f" the {membrane_class} floor {floor:g}%; the membranes"
            " are spent, not a baseline",
            code="baseline_below_floor",
        )
    ceiling = max_rated_flow_lph(count, size)
    if rated_flow > ceiling:
        raise ValidationError(
            f"{count} x {size:g}-inch membranes cannot make"
            f" {rated_flow:g} l/h; the size supports at most"
            f" {ceiling:g} l/h -- the rating and the membranes"
            " do not match",
            code="rated_flow_mismatch",
        )
    if rated_flow < ceiling * 0.02:
        raise ValidationError(
            f"{count} x {size:g}-inch membranes rated at only"
            f" {rated_flow:g} l/h is implausibly small for the"
            " hardware; check the units on the rating plate",
            code="rated_flow_mismatch",
        )
    if sediment > 25:
        raise ValidationError(
            f"a {sediment:g}-micron sediment stage ahead of a"
            " membrane is decoration; membranes need 25 micron"
            " or finer prefiltration",
            code="prefilter_too_coarse",
        )
    if storage_level > storage_capacity:
        raise ValidationError(
            f"storage level {storage_level:g} L exceeds the"
            f" {storage_capacity:g} L store",
            code="storage_over_capacity",
        )
    installed = date_or_today(installed_on, "installed_on")
    dates = {
        "membrane_installed_on": date_or_today(
            membrane_installed_on or installed, "membrane_installed_on"
        ),
        "resin_installed_on": date_or_today(
            resin_installed_on or installed, "resin_installed_on"
        ),
        "prefilter_installed_on": date_or_today(
            prefilter_installed_on or installed, "prefilter_installed_on"
        ),
        "carbon_installed_on": date_or_today(
            carbon_installed_on or installed, "carbon_installed_on"
        ),
        "last_sanitized_on": date_or_today(sanitized_on or installed, "sanitized_on"),
    }
    for label, day in [("installed_on", installed), *dates.items()]:
        if day > today_iso():
            raise ValidationError(
                f"{label} cannot be in the future",
                code="date_in_future",
            )
        if day < installed:
            raise ValidationError(
                f"{label} {day} predates the unit's installation" f" on {installed}",
                code="date_before_installed",
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM rodi_units WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"RO/DI unit {code} already exists",
                code="unit_exists",
            )
        conn.execute(
            "INSERT INTO rodi_units (code, membrane_class,"
            " membrane_count, membrane_size_inches, rated_flow_lph,"
            " rated_recovery_percent, sediment_micron, carbon_micron,"
            " carbon_volume_litres, resin_volume_litres,"
            " resin_capacity_eq, storage_capacity_litres,"
            " storage_level_litres, baseline_rejection_percent,"
            " status, installed_on, membrane_installed_on,"
            " resin_installed_on, prefilter_installed_on,"
            " carbon_installed_on, last_sanitized_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, 'standby', ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                code,
                membrane_class,
                count,
                size,
                rated_flow,
                recovery,
                sediment,
                carbon_micron,
                carbon_volume,
                resin_volume,
                round(resin_volume * RESIN_EQ_PER_LITRE, 4),
                storage_capacity,
                storage_level,
                baseline,
                installed,
                dates["membrane_installed_on"],
                dates["resin_installed_on"],
                dates["prefilter_installed_on"],
                dates["carbon_installed_on"],
                dates["last_sanitized_on"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "rodi_unit_registered",
            "rodi_unit",
            code,
            f"{membrane_class} {count} x {size:g}-inch membranes,"
            f" rated {rated_flow:g} l/h at {recovery:g}% recovery,"
            f" {resin_volume:g} L resin, storage"
            f" {storage_capacity:g} L",
        )
    return get_unit(store, code)


def list_units(
    store: Store, *, status: str | None = None, membrane_class: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if membrane_class is not None:
        clauses.append("membrane_class = ?")
        params.append(
            validate_choice(membrane_class, tuple(MEMBRANE_CLASSES), "membrane_class")
        )
    sql = "SELECT * FROM rodi_units"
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
                f"unit {unit['code']} is already {status}",
                code="status_unchanged",
            )
        if status not in _MANUAL_MOVES[current]:
            hint = (
                "; a degraded unit recovers through its corrective"
                " event and a fit reading"
                if current == "degraded"
                else ""
            )
            raise ConflictError(
                f"a {current} unit cannot move to {status} directly{hint}",
                code="status_move_refused",
            )
        conn.execute(
            "UPDATE rodi_units SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "rodi_status",
            "rodi_unit",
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
        "UPDATE rodi_units SET status = 'degraded', updated_at = ?" " WHERE code = ?",
        (now_iso(), unit["code"]),
    )
    cursor = conn.execute(
        "INSERT INTO rodi_incidents (unit_code, kind, opened_on,"
        " cause, reading_id, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (unit["code"], kind, on, cause, reading_id, now_iso(), now_iso()),
    )
    incident_id = int(cursor.lastrowid or 0)
    store.audit(
        conn,
        actor,
        "rodi_incident_opened",
        "rodi_unit",
        str(unit["code"]),
        f"incident {incident_id} ({kind}): {cause}",
    )
    return incident_id


def record_reading(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    feed_tds_ppm: float,
    product_tds_ppm: float,
    di_tds_ppm: float,
    feed_pressure_bar: float,
    temperature_c: float,
    product_flow_lph: float,
    product_volume_litres: float,
    feed_flow_lph: float | None = None,
    prefilter_pressure_drop_bar: float | None = None,
    feed_chlorine_mg_l: float | None = None,
    run_hours: float | None = None,
    read_on: str | None = None,
    notes: str = "",
) -> Row:
    feed_tds = validate_float(feed_tds_ppm, "feed_tds_ppm", minimum=1, maximum=60_000)
    product_tds = validate_float(
        product_tds_ppm, "product_tds_ppm", minimum=0, maximum=60_000
    )
    di_tds = validate_float(di_tds_ppm, "di_tds_ppm", minimum=0, maximum=60_000)
    pressure = validate_float(
        feed_pressure_bar, "feed_pressure_bar", minimum=0.1, maximum=100
    )
    temperature = validate_float(temperature_c, "temperature_c", minimum=0, maximum=45)
    flow = validate_float(
        product_flow_lph, "product_flow_lph", minimum=0.1, maximum=100_000
    )
    volume = validate_float(
        product_volume_litres,
        "product_volume_litres",
        minimum=0,
        maximum=10_000_000,
    )
    feed_flow = (
        validate_float(feed_flow_lph, "feed_flow_lph", minimum=0.1, maximum=200_000)
        if feed_flow_lph is not None
        else None
    )
    drop = (
        validate_float(
            prefilter_pressure_drop_bar,
            "prefilter_pressure_drop_bar",
            minimum=0,
            maximum=20,
        )
        if prefilter_pressure_drop_bar is not None
        else None
    )
    chlorine = (
        validate_float(feed_chlorine_mg_l, "feed_chlorine_mg_l", minimum=0, maximum=20)
        if feed_chlorine_mg_l is not None
        else None
    )
    hours = (
        validate_float(run_hours, "run_hours", minimum=0, maximum=100_000)
        if run_hours is not None
        else None
    )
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
        if status in ("standby", "maintenance"):
            raise ConflictError(
                f"unit {unit['code']} is {status} but the reading"
                " shows production; set it running first",
                code="unit_not_running",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                "a reading cannot predate the unit's installation",
                code="read_before_installed",
            )
        band = MEMBRANE_CLASSES[str(unit["membrane_class"])]
        feed_low, feed_high = band["feed_tds"]
        if not feed_low <= feed_tds <= feed_high:
            raise ValidationError(
                f"feed TDS {feed_tds:g} ppm is outside the"
                f" {feed_low:g}-{feed_high:g} ppm range of a"
                f" {unit['membrane_class']} unit; check the meter"
                " or the membrane class",
                code="feed_tds_implausible",
            )
        if product_tds > feed_tds:
            raise ValidationError(
                f"product TDS {product_tds:g} ppm exceeds feed TDS"
                f" {feed_tds:g} ppm; a membrane cannot add salts",
                code="product_tds_implausible",
            )
        if di_tds > product_tds + 0.5:
            raise ValidationError(
                f"post-DI TDS {di_tds:g} ppm exceeds post-membrane"
                f" {product_tds:g} ppm; resin cannot add salts --"
                " check which sample point was measured",
                code="di_tds_implausible",
            )
        if feed_flow is not None and feed_flow < flow:
            raise ValidationError(
                f"feed flow {feed_flow:g} l/h is under product flow"
                f" {flow:g} l/h; recovery cannot exceed 100%",
                code="recovery_implausible",
            )
        if hours is not None and hours > 0 and volume > 0:
            implied = volume / hours
            if not flow * 0.6 <= implied <= flow * 1.6:
                raise ValidationError(
                    f"{volume:g} L in {hours:g} h implies"
                    f" {implied:g} l/h, inconsistent with the"
                    f" measured {flow:g} l/h product flow",
                    code="volume_implausible",
                )
        latest = conn.execute(
            "SELECT read_on FROM rodi_readings WHERE unit_code = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (unit["code"],),
        ).fetchone()
        since = str(latest[0]) if latest else str(unit["installed_on"])
        calendar_cap = (
            float(unit["rated_flow_lph"]) * 24 * (days_between(since, day) + 1) * 1.2
        )
        if volume > calendar_cap:
            raise ValidationError(
                f"{volume:g} L since {since} is more than the unit"
                f" could make running flat out"
                f" ({calendar_cap:g} L); check the totalizer",
                code="volume_implausible",
            )
        level = float(unit["storage_level_litres"])
        capacity = float(unit["storage_capacity_litres"])
        if level + volume > capacity:
            raise ConflictError(
                f"producing {volume:g} L would overflow the store"
                f" ({level:g} of {capacity:g} L already held);"
                " draw water down or record a smaller run",
                code="storage_overflow",
            )
        rejection = rejection_percent(feed_tds, product_tds)
        normalized = normalized_flow_lph(flow, temperature)
        recovery = round(flow / feed_flow * 100.0, 2) if feed_flow is not None else None
        spent_eq = resin_consumed_eq(product_tds, volume)
        consumed_eq = float(unit["resin_consumed_eq"]) + spent_eq
        resin_remaining = round(
            max(0.0, float(unit["resin_capacity_eq"]) - consumed_eq)
            / float(unit["resin_capacity_eq"])
            * 100.0,
            2,
        )
        # Carbon sees the whole feed stream, not just product:
        # feed volume is product volume scaled up by recovery.
        effective_recovery = recovery or float(unit["rated_recovery_percent"])
        feed_volume = volume * 100.0 / effective_recovery
        chlorine_g = feed_volume * chlorine / 1000.0 if chlorine is not None else 0.0
        carbon_consumed = float(unit["carbon_chlorine_consumed_g"]) + chlorine_g
        carbon_remaining = round(
            max(0.0, _carbon_capacity_g(unit) - carbon_consumed)
            / _carbon_capacity_g(unit)
            * 100.0,
            2,
        )
        floor = band["rejection_floor"][0]
        if rejection < floor:
            verdict = "membrane-failure"
        elif di_tds > DI_BREAKTHROUGH_PPM:
            verdict = "resin-breakthrough"
        elif carbon_remaining <= 0 and chlorine:
            verdict = "chlorine-breakthrough"
        elif drop is not None and drop > PREFILTER_CLOG_DROP_BAR:
            verdict = "prefilter-clogged"
        elif (
            di_tds > DI_MARGINAL_PPM
            or rejection < floor + REJECTION_TREND_POINTS
            or resin_remaining < RESIN_NEAR_PERCENT
            or carbon_remaining < CARBON_NEAR_PERCENT
        ):
            verdict = "marginal"
        else:
            verdict = "fit"
        new_level = round(level + volume, 2)
        cursor = conn.execute(
            "INSERT INTO rodi_readings (unit_code, read_on, read_by,"
            " feed_tds_ppm, product_tds_ppm, di_tds_ppm,"
            " feed_pressure_bar, prefilter_pressure_drop_bar,"
            " temperature_c, product_flow_lph, feed_flow_lph,"
            " product_volume_litres, feed_chlorine_mg_l,"
            " rejection_percent, normalized_flow_lph,"
            " recovery_percent, resin_consumed_eq,"
            " resin_remaining_percent, carbon_remaining_percent,"
            " storage_level_after_litres, verdict, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                day,
                actor,
                feed_tds,
                product_tds,
                di_tds,
                pressure,
                drop,
                temperature,
                flow,
                feed_flow,
                volume,
                chlorine,
                rejection,
                normalized,
                recovery,
                spent_eq,
                resin_remaining,
                carbon_remaining,
                new_level,
                verdict,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        baseline = unit["baseline_rejection_percent"]
        if verdict == "fit" and baseline is None:
            baseline = rejection
        conn.execute(
            "UPDATE rodi_units SET resin_consumed_eq = ?,"
            " carbon_chlorine_consumed_g = ?,"
            " storage_level_litres = ?,"
            " total_product_litres = total_product_litres + ?,"
            " baseline_rejection_percent = ?, updated_at = ?"
            " WHERE code = ?",
            (
                round(consumed_eq, 6),
                round(carbon_consumed, 4),
                new_level,
                volume,
                baseline,
                now_iso(),
                unit["code"],
            ),
        )
        incident_id: int | None = None
        recovered = False
        if verdict in _CORRECTIVE and status == "running":
            if verdict == "membrane-failure":
                cause = (
                    f"rejection {rejection:g}% under the"
                    f" {unit['membrane_class']} floor {floor:g}%;"
                    " the membranes are fouled or damaged"
                )
            elif verdict == "resin-breakthrough":
                cause = (
                    f"post-DI TDS {di_tds:g} ppm over the"
                    f" {DI_BREAKTHROUGH_PPM:g} ppm breakthrough"
                    " gate; the resin is exhausted and product"
                    " water is unfit"
                )
            elif verdict == "chlorine-breakthrough":
                cause = (
                    "production through exhausted carbon with"
                    f" {chlorine or 0:g} mg/L chlorine in the feed;"
                    " chlorine destroys polyamide membranes"
                )
            else:
                cause = (
                    f"prefilter pressure drop {drop or 0:g} bar over"
                    f" the {PREFILTER_CLOG_DROP_BAR:g} bar clog"
                    " limit; the membranes are starving"
                )
            incident_id = _open_incident(
                conn,
                store,
                actor,
                unit,
                kind=verdict,
                on=day,
                cause=cause,
                reading_id=reading_id,
            )
        elif verdict == "fit" and status == "degraded":
            recovered = _try_recover(conn, store, actor, unit, on=day)
        store.audit(
            conn,
            actor,
            "rodi_reading",
            "rodi_unit",
            str(unit["code"]),
            f"feed {feed_tds:g} ppm, product {product_tds:g} ppm,"
            f" DI {di_tds:g} ppm, rejection {rejection:g}%,"
            f" normalized flow {normalized:g} l/h,"
            f" {volume:g} L made: {verdict}",
        )
    row = store.one("SELECT * FROM rodi_readings WHERE id = ?", (reading_id,))
    result = dict(row or {})
    result["incident_id"] = incident_id
    result["recovered"] = recovered
    result["product_water_fit"] = verdict in ("fit", "marginal")
    result["unit_status"] = str(_unit_row(store, unit_code)["status"])
    return result


def _try_recover(
    conn: sqlite3.Connection,
    store: Store,
    actor: str,
    unit: Row,
    *,
    on: str,
) -> bool:
    """Close a degraded incident if its corrective event precedes proof."""
    incident = conn.execute(
        "SELECT id, kind, opened_on FROM rodi_incidents"
        " WHERE unit_code = ? AND status = 'open'"
        " ORDER BY id DESC LIMIT 1",
        (unit["code"],),
    ).fetchone()
    if incident is None:  # pragma: no cover - degraded always opens one
        return False
    kinds = _CORRECTIVE[str(incident[1])]
    placeholders = ", ".join("?" for _ in kinds)
    corrective = conn.execute(
        "SELECT kind FROM rodi_events WHERE unit_code = ?"  # noqa: S608
        f" AND kind IN ({placeholders}) AND event_on >= ?"
        " ORDER BY id DESC LIMIT 1",
        (unit["code"], *kinds, incident[2]),
    ).fetchone()
    if corrective is None:
        return False
    conn.execute(
        "UPDATE rodi_incidents SET status = 'closed', resolution = ?,"
        " resolved_on = ?, updated_at = ? WHERE id = ?",
        (
            f"corrective action ({corrective[0]}) followed by a" " fit reading",
            on,
            now_iso(),
            incident[0],
        ),
    )
    conn.execute(
        "UPDATE rodi_units SET status = 'running', updated_at = ?" " WHERE code = ?",
        (now_iso(), unit["code"]),
    )
    store.audit(
        conn,
        actor,
        "rodi_recovered",
        "rodi_unit",
        str(unit["code"]),
        f"incident {incident[0]} closed after {corrective[0]}" " and a fit reading",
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
    sql = "SELECT * FROM rodi_readings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY read_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def _record_event(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    kind: str,
    event_on: str | None,
    normalized_flow_before_lph: float | None = None,
    normalized_flow_after_lph: float | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(event_on, "event_on")
    if day > today_iso():
        raise ValidationError(
            "an event cannot be dated in the future",
            code="event_in_future",
        )
    notes = optional_text(notes, "notes")
    flow_recovery: float | None = None
    before: float | None = None
    after: float | None = None
    if kind == "membrane-cleaning":
        if normalized_flow_before_lph is None or normalized_flow_after_lph is None:
            raise ValidationError(
                "a membrane cleaning records normalized flow"
                " before and after; a CIP without both numbers"
                " proves nothing",
                code="cip_flows_required",
            )
        before = validate_float(
            normalized_flow_before_lph,
            "normalized_flow_before_lph",
            minimum=0.1,
            maximum=100_000,
        )
        after = validate_float(
            normalized_flow_after_lph,
            "normalized_flow_after_lph",
            minimum=0.1,
            maximum=100_000,
        )
        flow_recovery = round(after / before * 100.0, 2)
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        status = str(unit["status"])
        if status == "decommissioned":
            raise ConflictError(
                f"unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        if status == "running":
            raise ConflictError(
                f"unit {unit['code']} is running; take it to standby"
                " or maintenance before opening it up -- a degraded"
                " unit may be serviced in place",
                code="service_while_running",
            )
        if day < str(unit["installed_on"]):
            raise ValidationError(
                "an event cannot predate the unit's installation",
                code="event_before_installed",
            )
        cursor = conn.execute(
            "INSERT INTO rodi_events (unit_code, kind, event_on,"
            " event_by, normalized_flow_before_lph,"
            " normalized_flow_after_lph, flow_recovery_percent,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                kind,
                day,
                actor,
                before,
                after,
                flow_recovery,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        updates = {
            "resin-change": (
                "resin_consumed_eq = 0, resin_installed_on = ?",
                (day,),
            ),
            "membrane-replacement": (
                "membrane_installed_on = ?," " baseline_rejection_percent = NULL",
                (day,),
            ),
            "membrane-cleaning": ("membrane_installed_on = membrane_installed_on", ()),
            "prefilter-change": ("prefilter_installed_on = ?", (day,)),
            "carbon-change": (
                "carbon_chlorine_consumed_g = 0," " carbon_installed_on = ?",
                (day,),
            ),
            "sanitization": ("last_sanitized_on = ?", (day,)),
        }
        assignments, params = updates[kind]
        conn.execute(
            f"UPDATE rodi_units SET {assignments}, updated_at = ?"  # noqa: S608
            " WHERE code = ?",
            (*params, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            f"rodi_{kind.replace('-', '_')}",
            "rodi_unit",
            str(unit["code"]),
            kind
            + (
                f": normalized flow {before:g} -> {after:g} l/h"
                f" ({flow_recovery:g}% recovery)"
                if kind == "membrane-cleaning"
                else ""
            ),
        )
    row = store.one("SELECT * FROM rodi_events WHERE id = ?", (event_id,))
    result = dict(row or {})
    result["unit_status"] = str(_unit_row(store, unit_code)["status"])
    return result


def change_resin(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    changed_on: str | None = None,
    notes: str = "",
) -> Row:
    """Replace the DI resin; resets exhaustion to zero."""
    return _record_event(
        store,
        actor,
        unit_code,
        kind="resin-change",
        event_on=changed_on,
        notes=notes,
    )


def replace_membranes(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    replaced_on: str | None = None,
    notes: str = "",
) -> Row:
    """Replace the membrane set; the next fit reading re-baselines."""
    return _record_event(
        store,
        actor,
        unit_code,
        kind="membrane-replacement",
        event_on=replaced_on,
        notes=notes,
    )


def clean_membranes(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    normalized_flow_before_lph: float,
    normalized_flow_after_lph: float,
    cleaned_on: str | None = None,
    notes: str = "",
) -> Row:
    """Clean-in-place; records normalized-flow recovery."""
    return _record_event(
        store,
        actor,
        unit_code,
        kind="membrane-cleaning",
        event_on=cleaned_on,
        normalized_flow_before_lph=normalized_flow_before_lph,
        normalized_flow_after_lph=normalized_flow_after_lph,
        notes=notes,
    )


def change_prefilter(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    changed_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        unit_code,
        kind="prefilter-change",
        event_on=changed_on,
        notes=notes,
    )


def change_carbon(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    changed_on: str | None = None,
    notes: str = "",
) -> Row:
    """Replace the carbon stage; resets chlorine load to zero."""
    return _record_event(
        store,
        actor,
        unit_code,
        kind="carbon-change",
        event_on=changed_on,
        notes=notes,
    )


def sanitize(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    sanitized_on: str | None = None,
    notes: str = "",
) -> Row:
    return _record_event(
        store,
        actor,
        unit_code,
        kind="sanitization",
        event_on=sanitized_on,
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
        params.append(validate_choice(kind, EVENT_KINDS, "kind"))
    sql = "SELECT * FROM rodi_events"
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
    sql = "SELECT * FROM rodi_incidents"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on, id"
    return store.all(sql, tuple(params))


def draw_water(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    purpose: str,
    volume_litres: float,
    drawn_on: str | None = None,
    notes: str = "",
) -> Row:
    purpose = validate_choice(purpose, DRAW_PURPOSES, "purpose")
    volume = validate_float(
        volume_litres, "volume_litres", minimum=0.1, maximum=10_000_000
    )
    day = date_or_today(drawn_on, "drawn_on")
    if day > today_iso():
        raise ValidationError(
            "a draw cannot be dated in the future",
            code="draw_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        if unit["status"] == "degraded":
            raise ConflictError(
                f"unit {unit['code']} is degraded and its stored"
                " water is flagged unfit; draws are refused until"
                " it recovers",
                code="product_unfit",
            )
        level = float(unit["storage_level_litres"])
        if volume > level:
            raise ConflictError(
                f"cannot draw {volume:g} L from a store holding" f" {level:g} L",
                code="storage_insufficient",
            )
        new_level = round(level - volume, 2)
        cursor = conn.execute(
            "INSERT INTO rodi_draws (unit_code, drawn_on, drawn_by,"
            " purpose, volume_litres, level_after_litres, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (unit["code"], day, actor, purpose, volume, new_level, notes, now_iso()),
        )
        draw_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE rodi_units SET storage_level_litres = ?,"
            " updated_at = ? WHERE code = ?",
            (new_level, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "rodi_draw",
            "rodi_unit",
            str(unit["code"]),
            f"{volume:g} L for {purpose}; {new_level:g} L left",
        )
    row = store.one("SELECT * FROM rodi_draws WHERE id = ?", (draw_id,))
    return dict(row or {})


def list_draws(
    store: Store, *, unit_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    sql = "SELECT * FROM rodi_draws"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY drawn_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def production_plan(store: Store, unit_code: str, *, as_of: str | None = None) -> Row:
    """Consumable runway: resin days, membrane health, next due.

    Membrane health is the worse of rejection health (where the
    latest rejection sits between the class floor and the unit's
    own baseline) and flow health (latest normalized flow against
    rated flow) -- a membrane can pass salts or lose flux first,
    and either one ends its life.
    """
    unit = _unit_row(store, unit_code)
    if unit["status"] == "decommissioned":
        raise ConflictError(
            f"unit {unit['code']} is decommissioned",
            code="unit_decommissioned",
        )
    day = date_or_today(as_of, "as_of")
    decorated = _decorate(store, unit, as_of=day)
    rate = _resin_rate_eq_per_day(store, unit, day)
    remaining_eq = float(unit["resin_capacity_eq"]) - float(unit["resin_consumed_eq"])
    resin_days_left = max(0, int(remaining_eq / rate)) if rate else None
    floor = float(decorated["rejection_floor_percent"])
    baseline = unit["baseline_rejection_percent"]
    last_rejection = decorated["last_rejection_percent"]
    rejection_health: float | None = None
    if baseline is not None and last_rejection is not None:
        span = float(baseline) - floor
        rejection_health = (
            round(
                max(
                    0.0,
                    min(100.0, (float(last_rejection) - floor) / span * 100.0),
                ),
                1,
            )
            if span > 0
            else 100.0
        )
    flow_health: float | None = None
    if decorated["last_normalized_flow_lph"] is not None:
        flow_health = round(
            min(
                100.0,
                float(decorated["last_normalized_flow_lph"])
                / float(unit["rated_flow_lph"])
                * 100.0,
            ),
            1,
        )
    healths = [h for h in (rejection_health, flow_health) if h is not None]
    membrane_age_days = days_between(str(unit["membrane_installed_on"]), day)
    candidates: list[tuple[str, str]] = [
        (str(decorated["next_prefilter_due_on"]), "prefilter-change"),
        (str(decorated["next_sanitization_due_on"]), "sanitization"),
        (
            add_days(str(unit["membrane_installed_on"]), MEMBRANE_LIFE_DAYS),
            "membrane-replacement",
        ),
    ]
    if decorated["projected_resin_exhaustion_on"]:
        candidates.append(
            (str(decorated["projected_resin_exhaustion_on"]), "resin-change")
        )
    next_due_on, next_due_kind = min(candidates)
    # Storage cover at the recent draw rate.
    draws = store.one(
        "SELECT COALESCE(SUM(volume_litres), 0) AS litres"
        " FROM rodi_draws WHERE unit_code = ? AND drawn_on > ?"
        " AND drawn_on <= ?",
        (unit["code"], add_days(day, -30), day),
    )
    daily_draw = float(draws["litres"]) / 30.0 if draws else 0.0
    return {
        "unit_code": unit["code"],
        "status": unit["status"],
        "as_of": day,
        "membrane_class": unit["membrane_class"],
        "rated_flow_lph": unit["rated_flow_lph"],
        "rated_recovery_percent": unit["rated_recovery_percent"],
        "baseline_rejection_percent": baseline,
        "rejection_floor_percent": floor,
        "last_rejection_percent": last_rejection,
        "last_normalized_flow_lph": decorated["last_normalized_flow_lph"],
        "membrane_health_percent": min(healths) if healths else None,
        "rejection_health_percent": rejection_health,
        "flow_health_percent": flow_health,
        "membrane_age_days": membrane_age_days,
        "resin_remaining_percent": decorated["resin_remaining_percent"],
        "resin_days_left": resin_days_left,
        "projected_resin_exhaustion_on": decorated["projected_resin_exhaustion_on"],
        "carbon_remaining_percent": decorated["carbon_remaining_percent"],
        "storage_level_litres": unit["storage_level_litres"],
        "storage_capacity_litres": unit["storage_capacity_litres"],
        "storage_percent": decorated["storage_percent"],
        "storage_days_cover": (
            round(float(unit["storage_level_litres"]) / daily_draw, 1)
            if daily_draw > 0
            else None
        ),
        "product_water_fit": decorated["product_water_fit"],
        "next_consumable_due": next_due_kind,
        "next_consumable_due_on": next_due_on,
        "next_prefilter_due_on": decorated["next_prefilter_due_on"],
        "next_sanitization_due_on": decorated["next_sanitization_due_on"],
    }


def rodi_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    units = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM rodi_units" " WHERE status != 'decommissioned' ORDER BY code"
        )
    ]
    resin_near: list[Row] = []
    carbon_near: list[Row] = []
    prefilter_overdue: list[Row] = []
    sanitization_overdue: list[Row] = []
    rejection_trending: list[Row] = []
    stale: list[Row] = []
    storage_low: list[Row] = []
    membranes_old: list[Row] = []
    for unit in units:
        code = unit["code"]
        if float(unit["resin_remaining_percent"]) < RESIN_NEAR_PERCENT:
            resin_near.append(
                {
                    "unit_code": code,
                    "resin_remaining_percent": unit["resin_remaining_percent"],
                    "projected_exhaustion_on": unit["projected_resin_exhaustion_on"],
                }
            )
        if float(unit["carbon_remaining_percent"]) < CARBON_NEAR_PERCENT:
            carbon_near.append(
                {
                    "unit_code": code,
                    "carbon_remaining_percent": unit["carbon_remaining_percent"],
                    "carbon_installed_on": unit["carbon_installed_on"],
                }
            )
        overdue = days_between(str(unit["next_prefilter_due_on"]), day)
        if overdue > 0:
            prefilter_overdue.append(
                {
                    "unit_code": code,
                    "due_on": unit["next_prefilter_due_on"],
                    "days_overdue": overdue,
                }
            )
        overdue = days_between(str(unit["next_sanitization_due_on"]), day)
        if overdue > 0:
            sanitization_overdue.append(
                {
                    "unit_code": code,
                    "due_on": unit["next_sanitization_due_on"],
                    "days_overdue": overdue,
                }
            )
        baseline = unit["baseline_rejection_percent"]
        recent = store.all(
            "SELECT rejection_percent FROM rodi_readings"
            " WHERE unit_code = ? ORDER BY read_on DESC, id DESC"
            " LIMIT 3",
            (code,),
        )
        if baseline is not None and len(recent) >= 2:
            average = sum(float(r["rejection_percent"]) for r in recent) / len(recent)
            if float(baseline) - average > REJECTION_TREND_POINTS:
                rejection_trending.append(
                    {
                        "unit_code": code,
                        "baseline_rejection_percent": baseline,
                        "recent_average_rejection_percent": round(average, 3),
                        "drop_points": round(float(baseline) - average, 3),
                    }
                )
        if unit["status"] in ("running", "degraded"):
            last = unit["last_read_on"]
            if last is None or days_between(str(last), day) > READING_STALE_DAYS:
                stale.append({"unit_code": code, "last_read_on": last})
        if float(unit["storage_percent"]) < STORAGE_LOW_PERCENT:
            storage_low.append(
                {
                    "unit_code": code,
                    "storage_level_litres": unit["storage_level_litres"],
                    "storage_capacity_litres": unit["storage_capacity_litres"],
                    "storage_percent": unit["storage_percent"],
                }
            )
        age = days_between(str(unit["membrane_installed_on"]), day)
        if age > MEMBRANE_LIFE_DAYS:
            membranes_old.append(
                {
                    "unit_code": code,
                    "membrane_installed_on": unit["membrane_installed_on"],
                    "age_days": age,
                }
            )
    return {
        "as_of": day,
        "degraded_units": [
            {"unit_code": u["code"], "open_incidents": u["open_incidents"]}
            for u in units
            if u["status"] == "degraded"
        ],
        "resin_near_exhaustion": resin_near,
        "carbon_near_exhaustion": carbon_near,
        "overdue_prefilters": prefilter_overdue,
        "overdue_sanitizations": sanitization_overdue,
        "rejection_trending_down": rejection_trending,
        "stale_readings": stale,
        "storage_low": storage_low,
        "membranes_past_life": membranes_old,
        "open_incidents": list_incidents(store, status="open"),
    }


def rodi_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    readings = (
        store.one(
            "SELECT COUNT(*) AS readings,"
            " COALESCE(SUM(verdict = 'fit'), 0) AS fit,"
            " COALESCE(SUM(verdict = 'marginal'), 0) AS marginal,"
            " COALESCE(SUM(product_volume_litres), 0) AS produced"
            " FROM rodi_readings"
        )
        or {}
    )
    total = int(readings.get("readings") or 0)
    units = list_units(store)
    due = rodi_due(store, as_of=day)
    draws = {
        str(row["purpose"]): float(row["litres"])
        for row in store.all(
            "SELECT purpose, SUM(volume_litres) AS litres"
            " FROM rodi_draws GROUP BY purpose"
        )
    }
    return {
        "as_of": day,
        "units": len([u for u in units if u["status"] != "decommissioned"]),
        "running": len([u for u in units if u["status"] == "running"]),
        "degraded": len([u for u in units if u["status"] == "degraded"]),
        "readings": total,
        "fit_percent": (
            percent(int(readings.get("fit") or 0), total) if total else None
        ),
        "marginal_readings": int(readings.get("marginal") or 0),
        "total_produced_litres": round(float(readings.get("produced") or 0), 1),
        "storage_level_litres": round(
            sum(float(u["storage_level_litres"]) for u in units), 1
        ),
        "draws_by_purpose_litres": draws,
        "open_incidents": len(due["open_incidents"]),
        "resin_near_exhaustion": len(due["resin_near_exhaustion"]),
        "carbon_near_exhaustion": len(due["carbon_near_exhaustion"]),
        "overdue_prefilters": len(due["overdue_prefilters"]),
        "rejection_trending_down": len(due["rejection_trending_down"]),
        "storage_low": len(due["storage_low"]),
    }
