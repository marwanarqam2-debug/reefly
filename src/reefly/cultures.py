"""Live-food cultures: phytoplankton, rotifers, artemia and copepods.

Larval rearing and planktivores run on live food the aquarium grows
itself, and a culture is a small farm with its own failure modes:

* Vessels (carboys, cones, tanks) hold one live batch at a time. A
  batch is inoculated at a known density with a harvest target;
  counts track density over time, from which the module derives the
  specific growth rate, doubling time and a forecast of when the
  batch reaches target density.
* A count that collapses -- a drop of 60% or more from the previous
  count -- marks the batch crashed on the spot: crashed cultures are
  not harvested into larval tanks, and the vessel is freed only when
  the batch is ended with a reason.
* Harvests draw volume down but never below a reserve fraction, so
  the culture can regrow; top-ups and water changes put volume back
  up to the vessel's capacity. A harvest may credit grams to a linked
  live feed item, closing the loop with feeding plans, and the
  demand report compares what active feeding plans consume per day
  against what the culture room harvested in the last week.
* Inputs (fertiliser, feed, water changes) are logged per batch so a
  crash can be read against what the culture was given.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from reefly import feeding as feeding_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    date_or_today,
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

VESSEL_KINDS = ("carboy", "cone", "tank", "bag", "raceway")
VESSEL_STATUSES = ("active", "maintenance", "decommissioned")
ORGANISMS = (
    "phytoplankton",
    "rotifer",
    "artemia",
    "copepod",
    "infusoria",
    "macroalgae",
)
BATCH_STATUSES = ("growing", "ready", "harvesting", "crashed", "ended")
LIVE_BATCH_STATUSES = ("growing", "ready", "harvesting")
INPUT_KINDS = ("fertiliser", "feed", "water-change", "top-up", "inoculum")
COUNT_METHODS = ("haemocytometer", "sedgwick-rafter", "turbidity", "estimate")
CRASH_DROP_FRACTION = 0.6
DEFAULT_RESERVE_FRACTION = 0.2


# -- vessels ------------------------------------------------------------------------


def create_vessel(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "cone",
    volume_litres: float,
    location: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "vessel code")
    kind = validate_choice(kind, VESSEL_KINDS, "kind")
    volume = validate_float(volume_litres, "volume_litres", minimum=0.1)
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM culture_vessels WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"culture vessel {code} already exists", code="vessel_exists"
            )
        conn.execute(
            "INSERT INTO culture_vessels (code, name, kind, volume_litres,"
            " location, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                volume,
                optional_text(location, "location", max_len=120),
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "culture_vessel", code, kind)
    return get_vessel(store, code)


def get_vessel(store: Store, code: str) -> Row:
    code = validate_code(code, "vessel code")
    row = store.one("SELECT * FROM culture_vessels WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"culture vessel {code} does not exist", code="vessel_not_found"
        )
    row = dict(row)
    live = store.one(
        "SELECT code, organism, status FROM culture_batches"
        " WHERE vessel_code = ? AND status IN ('growing', 'ready',"
        " 'harvesting') ORDER BY started_on DESC LIMIT 1",
        (code,),
    )
    row["live_batch"] = live["code"] if live else None
    row["batch_count"] = store.scalar(
        "SELECT COUNT(*) FROM culture_batches WHERE vessel_code = ?", (code,)
    )
    return row


def list_vessels(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT code FROM culture_vessels WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, VESSEL_STATUSES, "status"))
    sql += " ORDER BY code"
    return [get_vessel(store, row["code"]) for row in store.all(sql, tuple(params))]


def set_vessel_status(store: Store, actor: str, code: str, status: str) -> Row:
    vessel = get_vessel(store, code)
    status = validate_choice(status, VESSEL_STATUSES, "status")
    if status != "active" and vessel["live_batch"]:
        raise ConflictError(
            f"vessel {vessel['code']} holds live batch"
            f" {vessel['live_batch']}; end it before taking the vessel"
            f" to {status}",
            code="vessel_occupied",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE culture_vessels SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), vessel["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "culture_vessel",
            vessel["code"],
            f"{vessel['status']}->{status}",
        )
    return get_vessel(store, vessel["code"])


# -- batches ------------------------------------------------------------------------


def start_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    organism: str,
    strain: str = "",
    started_on: str | None = None,
    inoculum_density: float = 0.0,
    target_density: float,
    volume_litres: float | None = None,
    feed_code: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "batch code")
    organism = validate_choice(organism, ORGANISMS, "organism")
    vessel = get_vessel(store, vessel_code)
    if vessel["status"] != "active":
        raise ConflictError(
            f"vessel {vessel['code']} is {vessel['status']};"
            " batches start only in active vessels",
            code="vessel_not_active",
        )
    if vessel["live_batch"]:
        raise ConflictError(
            f"vessel {vessel['code']} already holds live batch"
            f" {vessel['live_batch']}",
            code="vessel_occupied",
        )
    target = validate_float(target_density, "target_density", minimum=0.001)
    inoculum = validate_float(inoculum_density, "inoculum_density", minimum=0)
    if inoculum > target:
        raise ValidationError(
            "inoculum density is above the harvest target density",
            code="invalid_density",
        )
    volume = (
        validate_float(volume_litres, "volume_litres", minimum=0.1)
        if volume_litres is not None
        else float(vessel["volume_litres"])
    )
    if volume > float(vessel["volume_litres"]):
        raise ConflictError(
            f"batch volume {volume:g} L exceeds vessel"
            f" {vessel['code']} capacity {vessel['volume_litres']:g} L",
            code="vessel_capacity",
        )
    feed = None
    if feed_code:
        feed = feeding_mod.get_feed(store, feed_code)
        if feed["kind"] != "live":
            raise ConflictError(
                f"feed {feed['code']} is {feed['kind']}; cultures credit"
                " only live feed items",
                code="feed_not_live",
            )
    started = date_or_today(started_on, "started_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM culture_batches WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"culture batch {code} already exists", code="batch_exists"
            )
        conn.execute(
            "INSERT INTO culture_batches (code, vessel_code, organism,"
            " strain, status, started_on, inoculum_density,"
            " target_density, volume_litres, feed_code, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'growing', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                vessel["code"],
                organism,
                optional_text(strain, "strain", max_len=120),
                started,
                inoculum,
                target,
                volume,
                feed["code"] if feed else None,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        if inoculum > 0:
            conn.execute(
                "INSERT INTO culture_counts (batch_code, counted_on,"
                " density_per_ml, method, counted_by, notes, created_at)"
                " VALUES (?, ?, ?, 'estimate', ?, 'inoculum', ?)",
                (code, started, inoculum, actor, now),
            )
        store.audit(
            conn,
            actor,
            "batch-start",
            "culture_batch",
            code,
            f"{organism} in {vessel['code']} target {target:g}/ml",
        )
    return get_batch(store, code)


def _batch_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    latest = store.one(
        "SELECT * FROM culture_counts WHERE batch_code = ?"
        " ORDER BY counted_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["latest_density"] = latest["density_per_ml"] if latest else None
    row["latest_count_on"] = latest["counted_on"] if latest else None
    row["density_percent_of_target"] = (
        percent(float(latest["density_per_ml"]), float(row["target_density"]))
        if latest
        else 0.0
    )
    row["harvest_count"] = store.scalar(
        "SELECT COUNT(*) FROM culture_harvests WHERE batch_code = ?",
        (row["code"],),
    )
    row["harvested_litres"] = store.scalar(
        "SELECT COALESCE(SUM(volume_litres), 0) FROM culture_harvests"
        " WHERE batch_code = ?",
        (row["code"],),
    )
    row["age_days"] = (
        date.fromisoformat(today_iso()) - date.fromisoformat(row["started_on"])
    ).days
    return row


def get_batch(store: Store, code: str) -> Row:
    code = validate_code(code, "batch code")
    row = store.one("SELECT * FROM culture_batches WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"culture batch {code} does not exist", code="batch_not_found"
        )
    return _batch_extras(store, row)


def list_batches(
    store: Store,
    *,
    status: str | None = None,
    organism: str | None = None,
    vessel_code: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM culture_batches WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, BATCH_STATUSES, "status"))
    if organism:
        sql += " AND organism = ?"
        params.append(validate_choice(organism, ORGANISMS, "organism"))
    if vessel_code:
        sql += " AND vessel_code = ?"
        params.append(get_vessel(store, vessel_code)["code"])
    sql += " ORDER BY started_on DESC, code"
    return [_batch_extras(store, row) for row in store.all(sql, tuple(params))]


def end_batch(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    batch = get_batch(store, code)
    if batch["status"] == "ended":
        raise ConflictError(
            f"batch {batch['code']} is already ended", code="batch_final"
        )
    if not reason.strip():
        raise ValidationError("ending a batch needs a reason", code="reason_required")
    ended = date_or_today(on, "on")
    if ended < batch["started_on"]:
        raise ValidationError(
            "end date is before the batch started", code="invalid_range"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE culture_batches SET status = 'ended', ended_on = ?,"
            " end_reason = ?, updated_at = ? WHERE code = ?",
            (
                ended,
                validate_text(reason, "reason", max_len=300),
                now_iso(),
                batch["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "batch-end",
            "culture_batch",
            batch["code"],
            f"{batch['status']}->{reason}",
        )
    return get_batch(store, batch["code"])


# -- counts, growth and forecast ------------------------------------------------------


def record_count(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    density_per_ml: float,
    counted_on: str | None = None,
    method: str = "haemocytometer",
    notes: str = "",
) -> Row:
    batch = get_batch(store, batch_code)
    if batch["status"] in ("crashed", "ended"):
        raise ConflictError(
            f"batch {batch['code']} is {batch['status']};" " counts are closed",
            code="batch_final",
        )
    density = validate_float(density_per_ml, "density_per_ml", minimum=0)
    method = validate_choice(method, COUNT_METHODS, "method")
    counted = date_or_today(counted_on, "counted_on")
    if counted < batch["started_on"]:
        raise ValidationError(
            "count date is before the batch started", code="invalid_range"
        )
    previous = store.one(
        "SELECT * FROM culture_counts WHERE batch_code = ?"
        " ORDER BY counted_on DESC, id DESC LIMIT 1",
        (batch["code"],),
    )
    crashed = bool(
        previous
        and float(previous["density_per_ml"]) > 0
        and density <= float(previous["density_per_ml"]) * (1 - CRASH_DROP_FRACTION)
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO culture_counts (batch_code, counted_on,"
            " density_per_ml, method, counted_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                batch["code"],
                counted,
                density,
                method,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        count_id = int(cur.lastrowid or 0)
        if crashed:
            conn.execute(
                "UPDATE culture_batches SET status = 'crashed',"
                " updated_at = ? WHERE code = ?",
                (now, batch["code"]),
            )
        elif density >= float(batch["target_density"]) and batch["status"] in (
            "growing",
            "harvesting",
        ):
            conn.execute(
                "UPDATE culture_batches SET status = 'ready',"
                " updated_at = ? WHERE code = ?",
                (now, batch["code"]),
            )
        elif density < float(batch["target_density"]) and batch["status"] == "ready":
            conn.execute(
                "UPDATE culture_batches SET status = 'growing',"
                " updated_at = ? WHERE code = ?",
                (now, batch["code"]),
            )
        store.audit(
            conn,
            actor,
            "count",
            "culture_batch",
            batch["code"],
            f"{density:g}/ml" + (" CRASH" if crashed else ""),
        )
    row = store.one("SELECT * FROM culture_counts WHERE id = ?", (count_id,))
    row = require_row(row)
    row["batch_status"] = get_batch(store, batch["code"])["status"]
    row["crashed"] = crashed
    if previous and float(previous["density_per_ml"]) > 0 and density > 0:
        days = (
            date.fromisoformat(counted) - date.fromisoformat(previous["counted_on"])
        ).days
        row["growth_rate_per_day"] = (
            round(math.log(density / float(previous["density_per_ml"])) / days, 4)
            if days > 0
            else None
        )
    else:
        row["growth_rate_per_day"] = None
    return row


def list_counts(store: Store, batch_code: str) -> list[Row]:
    batch = get_batch(store, batch_code)
    return store.all(
        "SELECT * FROM culture_counts WHERE batch_code = ?" " ORDER BY counted_on, id",
        (batch["code"],),
    )


def growth_stats(store: Store, batch_code: str) -> Row:
    """Specific growth rate and doubling time from first to latest count."""
    batch = get_batch(store, batch_code)
    counts = [
        c for c in list_counts(store, batch["code"]) if float(c["density_per_ml"]) > 0
    ]
    result: Row = {
        "batch_code": batch["code"],
        "organism": batch["organism"],
        "status": batch["status"],
        "counts": len(counts),
        "latest_density": batch["latest_density"],
        "target_density": batch["target_density"],
        "growth_rate_per_day": None,
        "doubling_time_days": None,
        "forecast_ready_on": None,
        "days_to_target": None,
    }
    if len(counts) < 2:
        return result
    first, latest = counts[0], counts[-1]
    days = (
        date.fromisoformat(latest["counted_on"])
        - date.fromisoformat(first["counted_on"])
    ).days
    if days <= 0:
        return result
    rate = (
        math.log(float(latest["density_per_ml"]) / float(first["density_per_ml"]))
        / days
    )
    result["growth_rate_per_day"] = round(rate, 4)
    if rate > 0:
        result["doubling_time_days"] = round(math.log(2) / rate, 2)
        remaining = float(batch["target_density"]) / float(latest["density_per_ml"])
        if remaining > 1:
            days_to = math.log(remaining) / rate
            result["days_to_target"] = round(days_to, 1)
            result["forecast_ready_on"] = (
                date.fromisoformat(latest["counted_on"])
                + timedelta(days=math.ceil(days_to))
            ).isoformat()
        else:
            result["days_to_target"] = 0.0
            result["forecast_ready_on"] = latest["counted_on"]
    return result


# -- inputs and harvests ------------------------------------------------------


def record_input(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    kind: str,
    amount: float,
    unit: str = "ml",
    on: str | None = None,
    notes: str = "",
) -> Row:
    batch = get_batch(store, batch_code)
    if batch["status"] in ("crashed", "ended"):
        raise ConflictError(
            f"batch {batch['code']} is {batch['status']}; inputs are closed",
            code="batch_final",
        )
    kind = validate_choice(kind, INPUT_KINDS, "kind")
    amount = validate_float(amount, "amount", minimum=0.001)
    when = date_or_today(on, "on")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO culture_inputs (batch_code, kind, amount, unit,"
            " recorded_on, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch["code"],
                kind,
                amount,
                validate_text(unit, "unit", max_len=30),
                when,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        input_id = int(cur.lastrowid or 0)
        if kind in ("top-up", "water-change") and unit.strip().lower() in (
            "l",
            "litre",
            "litres",
            "liter",
            "liters",
        ):
            vessel = get_vessel(store, batch["vessel_code"])
            new_volume = min(
                float(batch["volume_litres"]) + amount,
                float(vessel["volume_litres"]),
            )
            conn.execute(
                "UPDATE culture_batches SET volume_litres = ?,"
                " updated_at = ? WHERE code = ?",
                (new_volume, now, batch["code"]),
            )
        store.audit(
            conn,
            actor,
            "input",
            "culture_batch",
            batch["code"],
            f"{kind} {amount:g} {unit}",
        )
    row = store.one("SELECT * FROM culture_inputs WHERE id = ?", (input_id,))
    row = require_row(row)
    row["batch_volume_litres"] = get_batch(store, batch["code"])["volume_litres"]
    return row


def list_inputs(store: Store, batch_code: str) -> list[Row]:
    batch = get_batch(store, batch_code)
    return store.all(
        "SELECT * FROM culture_inputs WHERE batch_code = ?" " ORDER BY recorded_on, id",
        (batch["code"],),
    )


def record_harvest(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    volume_litres: float,
    harvested_on: str | None = None,
    tank_code: str | None = None,
    credit_grams: float = 0.0,
    reserve_fraction: float = DEFAULT_RESERVE_FRACTION,
    notes: str = "",
) -> Row:
    batch = get_batch(store, batch_code)
    if batch["status"] == "crashed":
        raise ConflictError(
            f"batch {batch['code']} has crashed; it must not be harvested"
            " into animal tanks",
            code="batch_crashed",
        )
    if batch["status"] not in ("ready", "harvesting"):
        raise ConflictError(
            f"batch {batch['code']} is {batch['status']}; harvest waits"
            f" for target density {batch['target_density']:g}/ml"
            f" (latest {batch['latest_density']})",
            code="batch_not_ready",
        )
    volume = validate_float(volume_litres, "volume_litres", minimum=0.01)
    reserve = validate_float(
        reserve_fraction, "reserve_fraction", minimum=0, maximum=0.9
    )
    credit = validate_float(credit_grams, "credit_grams", minimum=0)
    if credit > 0 and not batch["feed_code"]:
        raise ValidationError(
            "credit_grams needs a batch linked to a live feed item",
            code="feed_not_linked",
        )
    vessel = get_vessel(store, batch["vessel_code"])
    reserve_litres = float(vessel["volume_litres"]) * reserve
    if float(batch["volume_litres"]) - volume < reserve_litres:
        raise ConflictError(
            f"harvesting {volume:g} L would leave"
            f" {float(batch['volume_litres']) - volume:g} L, below the"
            f" {reserve_litres:g} L reserve ({reserve:.0%} of vessel)",
            code="reserve_breach",
        )
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    harvested = date_or_today(harvested_on, "harvested_on")
    density = float(batch["latest_density"] or 0)
    estimated = int(volume * 1000 * density)
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO culture_harvests (batch_code, harvested_on,"
            " volume_litres, density_per_ml, estimated_count, tank_code,"
            " credit_grams, harvested_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch["code"],
                harvested,
                volume,
                density,
                estimated,
                tank["code"] if tank else None,
                credit,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        harvest_id = int(cur.lastrowid or 0)
        conn.execute(
            "UPDATE culture_batches SET volume_litres = volume_litres - ?,"
            " status = 'harvesting', updated_at = ? WHERE code = ?",
            (volume, now, batch["code"]),
        )
        if credit > 0 and batch["feed_code"]:
            # Credited live feed arrives as its own lot, so lot
            # traceability covers culture-grown stock too.
            feeding_mod.insert_lot(
                conn,
                str(batch["feed_code"]),
                lot_code=f"HARVEST-{harvest_id}",
                grams=credit,
                received_on=harvested,
                notes=f"culture batch {batch['code']} harvest #{harvest_id}",
            )
        store.audit(
            conn,
            actor,
            "harvest",
            "culture_batch",
            batch["code"],
            f"{volume:g} L ~{estimated} organisms"
            + (f" to {tank['code']}" if tank else "")
            + (f" credit {credit:g}g" if credit else ""),
        )
    row = store.one("SELECT * FROM culture_harvests WHERE id = ?", (harvest_id,))
    row = require_row(row)
    row["batch_volume_litres"] = get_batch(store, batch["code"])["volume_litres"]
    return row


def list_harvests(
    store: Store, *, batch_code: str | None = None, limit: int = 100
) -> list[Row]:
    sql = "SELECT * FROM culture_harvests WHERE 1 = 1"
    params: list[object] = []
    if batch_code:
        sql += " AND batch_code = ?"
        params.append(get_batch(store, batch_code)["code"])
    sql += " ORDER BY harvested_on DESC, id DESC LIMIT ?"
    params.append(validate_int(limit, "limit", minimum=1, maximum=1000))
    return store.all(sql, tuple(params))


# -- demand and reporting ----------------------------------------------------


def demand_report(store: Store, *, as_of: str | None = None) -> Row:
    """Live-feed demand from feeding plans vs the last week of harvests."""
    as_of = date_or_today(as_of, "as_of")
    week_ago = (date.fromisoformat(as_of) - timedelta(days=6)).isoformat()
    demand = store.all(
        "SELECT f.code AS feed_code, f.stock_grams,"
        " SUM(p.ration_grams * 1.0 / p.interval_days) AS grams_per_day"
        " FROM feeding_plans p JOIN feed_items f ON f.code = p.feed_code"
        " WHERE p.status = 'active' AND f.kind = 'live'"
        " GROUP BY f.code ORDER BY f.code"
    )
    harvested = store.all(
        "SELECT b.organism, COUNT(*) AS harvests,"
        " SUM(h.volume_litres) AS litres, SUM(h.credit_grams) AS grams,"
        " SUM(h.estimated_count) AS organisms"
        " FROM culture_harvests h"
        " JOIN culture_batches b ON b.code = h.batch_code"
        " WHERE h.harvested_on BETWEEN ? AND ?"
        " GROUP BY b.organism ORDER BY b.organism",
        (week_ago, as_of),
    )
    total_demand = sum(float(r["grams_per_day"]) for r in demand)
    total_credited = sum(float(r["grams"] or 0) for r in harvested)
    return {
        "as_of": as_of,
        "from": week_ago,
        "live_feed_demand": demand,
        "demand_grams_per_day": round(total_demand, 1),
        "demand_grams_per_week": round(total_demand * 7, 1),
        "harvested_last_week": harvested,
        "credited_grams_last_week": round(total_credited, 1),
        "coverage_percent": percent(total_credited, total_demand * 7),
    }


def culture_report(store: Store, *, as_of: str | None = None) -> Row:
    as_of = date_or_today(as_of, "as_of")
    batches = list_batches(store)
    vessels = list_vessels(store)
    ready = [b for b in batches if b["status"] == "ready"]
    crashed = [b for b in batches if b["status"] == "crashed"]
    forecasts = [
        growth_stats(store, b["code"])
        for b in batches
        if b["status"] in LIVE_BATCH_STATUSES
    ]
    return {
        "as_of": as_of,
        "vessels": len(vessels),
        "vessels_occupied": sum(1 for v in vessels if v["live_batch"]),
        "batches_by_status": {
            status: sum(1 for b in batches if b["status"] == status)
            for status in BATCH_STATUSES
            if any(b["status"] == status for b in batches)
        },
        "ready_batches": [b["code"] for b in ready],
        "crashed_batches": [b["code"] for b in crashed],
        "live_batches": [b for b in batches if b["status"] in LIVE_BATCH_STATUSES],
        "forecasts": forecasts,
        "demand": demand_report(store, as_of=as_of),
    }
