"""Coral propagation: mother colonies, fragging, grow-out, disposition.

A reef gallery that frags its own corals is farming, and farming has
rules a specimen register does not know:

* A mother colony is a resident specimen enrolled for propagation
  with a growth form, a per-cutting frag cap and a recovery period.
  Cutting before the recovery date, cutting more frags than the cap,
  or cutting a colony in poor health is refused -- the mother is the
  asset, the frags are the yield.
* A cutting creates a batch of individually labelled frags in a
  grow-out tank. The tank must fit the species (salinity class and
  temperature band, the same check placement uses) and hold rack
  space: live frags are capped by tank volume, so a frag rack cannot
  be silently overfilled.
* Frags heal before they grow: no frag is saleable before the
  batch healing period has passed, whatever it looks like. Health
  observations record size, polyp extension, tissue loss and algae
  cover; heavy tissue loss marks a frag diseased on the spot, and
  growth rate (mm/month) is derived from the observation history,
  not declared.
* Readiness is earned against criteria -- age, size, latest health
  and tissue loss -- and only ready frags may be sold or transferred
  out. Sales carry a price in integer cents; deaths and discards
  carry a reason. A batch closes itself when its last frag is
  dispositioned.
* Survival and yield are reported per colony, species and batch, so
  a mother that produces frags that die is visible as a cost, not
  hidden as activity.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers, specimens, tanks
from reefly import species as species_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_money_cents,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

GROWTH_FORMS = ("branching", "plating", "encrusting", "massive", "soft", "mushroom")
COLONY_STATUSES = ("active", "retired")
COLONY_HEALTH = ("thriving", "stable", "stressed", "diseased")
CUT_METHODS = ("bone-cutters", "bandsaw", "dremel", "scalpel", "natural-break")
PLUG_TYPES = ("ceramic-plug", "frag-tile", "live-rock", "sand-bed", "none")
BATCH_STATUSES = ("healing", "grow-out", "closed")
FRAG_STATUSES = (
    "healing",
    "growing",
    "ready",
    "sold",
    "transferred",
    "dead",
    "discarded",
)
LIVE_FRAG_STATUSES = ("healing", "growing", "ready")
OBSERVED_HEALTH = ("thriving", "stable", "stressed", "diseased")
DISPOSITIONS = ("sold", "transferred", "dead", "discarded")
# One frag rack slot per this many litres of grow-out tank.
LITRES_PER_FRAG = 50.0
# Tissue loss at or above this percent is disease, whatever was claimed.
DISEASE_TISSUE_LOSS_PERCENT = 50.0
# Readiness rails.
MAX_READY_TISSUE_LOSS_PERCENT = 10.0
MIN_READY_POLYP_EXTENSION = 3
# Frags unobserved for this long surface in the due list.
OBSERVATION_INTERVAL_DAYS = 14


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def rack_capacity(tank: Row) -> int:
    """Live frags a grow-out tank may hold, from its volume."""
    return max(1, int(float(tank["volume_litres"]) // LITRES_PER_FRAG))


# -- colonies -------------------------------------------------------------------


def _colony_row(store: Store, code: str) -> Row:
    code = validate_code(code, "colony code")
    row = store.one(
        "SELECT c.*, sp.species_code, sp.tank_code, sp.status AS specimen_status,"
        " s.common_name FROM coral_colonies c"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE c.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"coral colony {code} does not exist", code="colony_not_found"
        )
    return row


def _enrich_colony(store: Store, colony: Row, as_of: str) -> Row:
    stats = require_row(
        store.one(
            "SELECT COUNT(DISTINCT b.code) AS batches,"
            " COUNT(f.id) AS frags_cut,"
            " COALESCE(SUM(f.status IN ('healing', 'growing', 'ready')), 0)"
            "   AS frags_live,"
            " COALESCE(SUM(f.status IN ('sold', 'transferred')), 0)"
            "   AS frags_dispositioned,"
            " COALESCE(SUM(f.status IN ('dead', 'discarded')), 0)"
            "   AS frags_lost,"
            " COALESCE(SUM(f.sale_price_cents), 0) AS revenue_cents"
            " FROM coral_colonies c"
            " LEFT JOIN frag_batches b ON b.colony_code = c.code"
            " LEFT JOIN frags f ON f.batch_code = b.code"
            " WHERE c.code = ?",
            (colony["code"],),
        ),
        "colony stats",
    )
    colony.update(stats)
    decided = int(stats["frags_dispositioned"]) + int(stats["frags_lost"])
    colony["survival_percent"] = (
        percent(int(stats["frags_dispositioned"]), decided) if decided else None
    )
    colony["revenue"] = format_money(int(stats["revenue_cents"]))
    colony["recovering"] = bool(
        colony["next_cut_on"] and str(colony["next_cut_on"]) > as_of
    )
    colony["cuttable"] = bool(
        colony["status"] == "active"
        and colony["specimen_status"] == "resident"
        and colony["health"] in ("thriving", "stable")
        and not colony["recovering"]
    )
    return colony


def create_colony(
    store: Store,
    actor: str,
    *,
    code: str,
    specimen_code: str,
    growth_form: str,
    max_frags_per_cutting: int = 20,
    recovery_days: int = 90,
    health: str = "stable",
    enrolled_on: str | None = None,
    notes: str = "",
) -> Row:
    """Enrol a resident specimen as a mother colony."""
    code = validate_code(code, "colony code")
    growth_form = validate_choice(growth_form, GROWTH_FORMS, "growth_form")
    max_frags_per_cutting = validate_int(
        max_frags_per_cutting, "max_frags_per_cutting", minimum=1, maximum=500
    )
    recovery_days = validate_int(recovery_days, "recovery_days", minimum=7, maximum=730)
    health = validate_choice(health, COLONY_HEALTH, "health")
    enrolled = date_or_today(enrolled_on, "enrolled_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = specimens.get_specimen(store, specimen_code)
        if specimen["status"] != "resident":
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " only a resident animal can be a mother colony",
                code="specimen_not_resident",
            )
        if conn.execute(
            "SELECT 1 FROM coral_colonies WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"coral colony {code} already exists", code="duplicate")
        if conn.execute(
            "SELECT 1 FROM coral_colonies WHERE specimen_code = ?",
            (specimen["code"],),
        ).fetchone():
            raise ConflictError(
                f"specimen {specimen['code']} is already enrolled as a"
                " mother colony",
                code="colony_exists",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO coral_colonies (code, specimen_code, growth_form,"
            " max_frags_per_cutting, recovery_days, health, status,"
            " enrolled_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                code,
                specimen["code"],
                growth_form,
                max_frags_per_cutting,
                recovery_days,
                health,
                enrolled,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "coral-colony",
            code,
            f"{specimen['code']} ({specimen['species_code']}) enrolled,"
            f" {growth_form}, up to {max_frags_per_cutting} frags per"
            f" cutting, {recovery_days}d recovery",
        )
    return get_colony(store, code, as_of=enrolled)


def get_colony(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_colony(store, _colony_row(store, code), day)


def list_colonies(
    store: Store,
    *,
    status: str | None = None,
    species_code: str | None = None,
    cuttable_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("c.status = ?")
        params.append(validate_choice(status, COLONY_STATUSES, "status"))
    if species_code is not None:
        clauses.append("sp.species_code = ?")
        params.append(validate_code(species_code, "species code"))
    sql = (
        "SELECT c.*, sp.species_code, sp.tank_code,"
        " sp.status AS specimen_status, s.common_name"
        " FROM coral_colonies c"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY c.code"
    colonies = [
        _enrich_colony(store, row, day) for row in store.all(sql, tuple(params))
    ]
    if cuttable_only:
        colonies = [colony for colony in colonies if colony["cuttable"]]
    return colonies


def set_colony_health(
    store: Store,
    actor: str,
    code: str,
    *,
    health: str,
    assessed_by: str,
    assessed_on: str | None = None,
    notes: str = "",
) -> Row:
    health = validate_choice(health, COLONY_HEALTH, "health")
    day = date_or_today(assessed_on, "assessed_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        colony = _colony_row(store, code)
        keeper = _require_active_keeper(store, assessed_by, "assess colonies")
        conn.execute(
            "UPDATE coral_colonies SET health = ?, updated_at = ?" " WHERE code = ?",
            (health, now_iso(), colony["code"]),
        )
        store.audit(
            conn,
            actor,
            "health",
            "coral-colony",
            str(colony["code"]),
            f"health {colony['health']} -> {health} by {keeper['code']}"
            f" on {day}" + (f": {notes}" if notes else ""),
        )
    return get_colony(store, code, as_of=day)


def retire_colony(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        colony = _colony_row(store, code)
        if colony["status"] == "retired":
            raise ConflictError(
                f"colony {colony['code']} is already retired", code="colony_retired"
            )
        conn.execute(
            "UPDATE coral_colonies SET status = 'retired',"
            " retire_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), colony["code"]),
        )
        store.audit(conn, actor, "retire", "coral-colony", str(colony["code"]), reason)
    return get_colony(store, code)


# -- cutting --------------------------------------------------------------------


def _batch_row(store: Store, code: str) -> Row:
    code = validate_code(code, "batch code")
    row = store.one(
        "SELECT b.*, c.specimen_code, sp.species_code"
        " FROM frag_batches b"
        " JOIN coral_colonies c ON c.code = b.colony_code"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " WHERE b.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"frag batch {code} does not exist", code="batch_not_found")
    return row


def _enrich_batch(store: Store, batch: Row, as_of: str) -> Row:
    stats = require_row(
        store.one(
            "SELECT COUNT(*) AS frags,"
            " COALESCE(SUM(status IN ('healing', 'growing', 'ready')), 0)"
            "   AS live,"
            " COALESCE(SUM(status = 'ready'), 0) AS ready,"
            " COALESCE(SUM(status IN ('sold', 'transferred')), 0)"
            "   AS dispositioned,"
            " COALESCE(SUM(status IN ('dead', 'discarded')), 0) AS lost,"
            " COALESCE(SUM(sale_price_cents), 0) AS revenue_cents"
            " FROM frags WHERE batch_code = ?",
            (batch["code"],),
        ),
        "batch stats",
    )
    batch.update(stats)
    batch["revenue"] = format_money(int(stats["revenue_cents"]))
    batch["age_days"] = days_between(str(batch["cut_on"]), as_of)
    batch["healed"] = as_of >= str(batch["healed_on"])
    decided = int(stats["dispositioned"]) + int(stats["lost"])
    batch["survival_percent"] = (
        percent(int(stats["dispositioned"]), decided) if decided else None
    )
    return batch


def cut_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    colony_code: str,
    keeper_code: str,
    grow_out_tank_code: str,
    frag_count: int,
    method: str = "bone-cutters",
    plug_type: str = "ceramic-plug",
    cut_on: str | None = None,
    healing_days: int = 21,
    ready_size_cm: float = 3.0,
    initial_size_cm: float = 2.0,
    notes: str = "",
) -> Row:
    """Cut a batch of frags from a mother colony into a grow-out tank."""
    code = validate_code(code, "batch code")
    frag_count = validate_int(frag_count, "frag_count", minimum=1, maximum=500)
    method = validate_choice(method, CUT_METHODS, "method")
    plug_type = validate_choice(plug_type, PLUG_TYPES, "plug_type")
    day = date_or_today(cut_on, "cut_on")
    healing_days = validate_int(healing_days, "healing_days", minimum=1, maximum=180)
    ready_size_cm = validate_float(
        ready_size_cm, "ready_size_cm", minimum=0.5, maximum=100
    )
    initial_size_cm = validate_float(
        initial_size_cm, "initial_size_cm", minimum=0.1, maximum=100
    )
    if initial_size_cm > ready_size_cm:
        raise ValidationError(
            "initial_size_cm cannot exceed ready_size_cm; frags are cut"
            " smaller than sale size",
            code="invalid_range",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        colony = _colony_row(store, colony_code)
        keeper = _require_active_keeper(store, keeper_code, "frag corals")
        if colony["status"] != "active":
            raise ConflictError(
                f"colony {colony['code']} is retired and may not be cut",
                code="colony_retired",
            )
        if colony["specimen_status"] != "resident":
            raise ConflictError(
                f"mother specimen {colony['specimen_code']} is"
                f" {colony['specimen_status']}; only resident colonies"
                " are cut",
                code="specimen_not_resident",
            )
        if colony["health"] not in ("thriving", "stable"):
            raise ConflictError(
                f"colony {colony['code']} is {colony['health']}; a"
                " stressed or diseased mother is treated, not fragged",
                code="colony_unhealthy",
            )
        if colony["next_cut_on"] and day < str(colony["next_cut_on"]):
            raise ConflictError(
                f"colony {colony['code']} is recovering until"
                f" {colony['next_cut_on']} (last cut"
                f" {colony['last_cut_on']}); cutting on {day} is too soon",
                code="colony_recovering",
            )
        if frag_count > int(colony["max_frags_per_cutting"]):
            raise ConflictError(
                f"{frag_count} frags exceeds colony {colony['code']}'s"
                f" cap of {colony['max_frags_per_cutting']} per cutting",
                code="frag_cap_exceeded",
            )
        tank = tanks.get_tank(store, grow_out_tank_code)
        if tank["status"] not in ("active", "quarantine"):
            raise ConflictError(
                f"grow-out tank {tank['code']} is {tank['status']};"
                " frags need an active or quarantine system",
                code="tank_not_available",
            )
        species = species_mod.get_species(store, str(colony["species_code"]))
        problems = species_mod.check_tank_fit(species, tank)
        if problems:
            raise ConflictError(
                f"{species['code']} cannot grow out in {tank['code']}:"
                + "; ".join(problems),
                code="tank_fit",
            )
        live_frags = int(
            store.scalar(
                "SELECT COUNT(*) FROM frags f"
                " JOIN frag_batches b ON b.code = f.batch_code"
                " WHERE b.grow_out_tank_code = ?"
                " AND f.status IN ('healing', 'growing', 'ready')",
                (tank["code"],),
            )
            or 0
        )
        capacity = rack_capacity(tank)
        if live_frags + frag_count > capacity:
            raise ConflictError(
                f"grow-out tank {tank['code']} holds {live_frags} live"
                f" frag(s) of {capacity} rack slots"
                f" ({LITRES_PER_FRAG:g} L per frag); {frag_count} more"
                " will not fit",
                code="rack_full",
            )
        if conn.execute(
            "SELECT 1 FROM frag_batches WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"frag batch {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO frag_batches (code, colony_code, keeper_code,"
            " grow_out_tank_code, method, plug_type, status, cut_on,"
            " healing_days, healed_on, ready_size_cm, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'healing', ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                code,
                colony["code"],
                keeper["code"],
                tank["code"],
                method,
                plug_type,
                day,
                healing_days,
                add_days(day, healing_days),
                ready_size_cm,
                notes,
                stamp,
                stamp,
            ),
        )
        for index in range(1, frag_count + 1):
            conn.execute(
                "INSERT INTO frags (batch_code, label, status,"
                " initial_size_cm, current_size_cm, created_at,"
                " updated_at) VALUES (?, ?, 'healing', ?, ?, ?, ?)",
                (
                    code,
                    f"F-{index:02d}",
                    initial_size_cm,
                    initial_size_cm,
                    stamp,
                    stamp,
                ),
            )
        next_cut = add_days(day, int(colony["recovery_days"]))
        conn.execute(
            "UPDATE coral_colonies SET last_cut_on = ?, next_cut_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, next_cut, stamp, colony["code"]),
        )
        store.audit(
            conn,
            actor,
            "cut",
            "frag-batch",
            code,
            f"{frag_count} frag(s) cut from {colony['code']} by"
            f" {keeper['code']} ({method}) into {tank['code']};"
            f" healed {add_days(day, healing_days)}, mother recovers"
            f" until {next_cut}",
        )
    return get_batch(store, code, as_of=day)


def get_batch(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    batch = _enrich_batch(store, _batch_row(store, code), day)
    batch["frags_detail"] = list_frags(store, batch_code=code, as_of=day)
    return batch


def list_batches(
    store: Store,
    *,
    status: str | None = None,
    colony_code: str | None = None,
    tank_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("b.status = ?")
        params.append(validate_choice(status, BATCH_STATUSES, "status"))
    if colony_code is not None:
        clauses.append("b.colony_code = ?")
        params.append(validate_code(colony_code, "colony code"))
    if tank_code is not None:
        clauses.append("b.grow_out_tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    sql = (
        "SELECT b.*, c.specimen_code, sp.species_code FROM frag_batches b"
        " JOIN coral_colonies c ON c.code = b.colony_code"
        " JOIN specimens sp ON sp.code = c.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY b.cut_on DESC, b.code"
    return [_enrich_batch(store, row, day) for row in store.all(sql, tuple(params))]


# -- frags and observations -------------------------------------------------------


def _frag_row(store: Store, frag_id: int) -> Row:
    frag_id = validate_int(frag_id, "frag_id", minimum=1)
    row = store.one(
        "SELECT f.*, b.colony_code, b.grow_out_tank_code, b.cut_on,"
        " b.healed_on, b.ready_size_cm, b.status AS batch_status,"
        " sp.species_code"
        " FROM frags f"
        " JOIN frag_batches b ON b.code = f.batch_code"
        " JOIN coral_colonies c ON c.code = b.colony_code"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " WHERE f.id = ?",
        (frag_id,),
    )
    if row is None:
        raise NotFoundError(f"frag {frag_id} does not exist", code="frag_not_found")
    return row


def _enrich_frag(store: Store, frag: Row, as_of: str) -> Row:
    observations = store.all(
        "SELECT * FROM frag_observations WHERE frag_id = ?" " ORDER BY observed_on, id",
        (frag["id"],),
    )
    frag["observations"] = len(observations)
    frag["age_days"] = days_between(str(frag["cut_on"]), as_of)
    frag["healed"] = as_of >= str(frag["healed_on"])
    if observations:
        latest = observations[-1]
        frag["last_observed_on"] = latest["observed_on"]
        frag["last_health"] = latest["health"]
        frag["last_tissue_loss_percent"] = latest["tissue_loss_percent"]
        frag["last_polyp_extension"] = latest["polyp_extension"]
        frag["days_since_observation"] = days_between(str(latest["observed_on"]), as_of)
        span = days_between(str(frag["cut_on"]), str(latest["observed_on"]))
        if span > 0:
            growth_mm = (float(latest["size_cm"]) - float(frag["initial_size_cm"])) * 10
            frag["growth_mm_per_month"] = round(growth_mm * 30.0 / span, 2)
        else:
            frag["growth_mm_per_month"] = None
    else:
        frag["last_observed_on"] = None
        frag["last_health"] = None
        frag["last_tissue_loss_percent"] = None
        frag["last_polyp_extension"] = None
        frag["days_since_observation"] = frag["age_days"]
        frag["growth_mm_per_month"] = None
    frag["ready_blockers"] = _ready_blockers(frag, as_of)
    frag["ready_eligible"] = (
        frag["status"] in ("healing", "growing") and not frag["ready_blockers"]
    )
    return frag


def _ready_blockers(frag: Row, as_of: str) -> list[str]:
    blockers: list[str] = []
    if as_of < str(frag["healed_on"]):
        blockers.append(f"healing until {frag['healed_on']}")
    if float(frag["current_size_cm"]) < float(frag["ready_size_cm"]):
        blockers.append(
            f"size {frag['current_size_cm']}cm under ready size"
            f" {frag['ready_size_cm']}cm"
        )
    if frag.get("last_health") not in ("thriving", "stable"):
        blockers.append(
            "no thriving/stable health observation"
            if frag.get("last_health") is None
            else f"latest health is {frag['last_health']}"
        )
    tissue = frag.get("last_tissue_loss_percent")
    if tissue is not None and float(tissue) >= MAX_READY_TISSUE_LOSS_PERCENT:
        blockers.append(f"tissue loss {tissue}% is at or over 10%")
    polyp = frag.get("last_polyp_extension")
    if polyp is not None and int(polyp) < MIN_READY_POLYP_EXTENSION:
        blockers.append(f"polyp extension {polyp}/5 under 3")
    return blockers


def list_frags(
    store: Store,
    *,
    batch_code: str | None = None,
    status: str | None = None,
    tank_code: str | None = None,
    species_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if batch_code is not None:
        clauses.append("f.batch_code = ?")
        params.append(validate_code(batch_code, "batch code"))
    if status is not None:
        clauses.append("f.status = ?")
        params.append(validate_choice(status, FRAG_STATUSES, "status"))
    if tank_code is not None:
        clauses.append("b.grow_out_tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if species_code is not None:
        clauses.append("sp.species_code = ?")
        params.append(validate_code(species_code, "species code"))
    sql = (
        "SELECT f.*, b.colony_code, b.grow_out_tank_code, b.cut_on,"
        " b.healed_on, b.ready_size_cm, b.status AS batch_status,"
        " sp.species_code FROM frags f"
        " JOIN frag_batches b ON b.code = f.batch_code"
        " JOIN coral_colonies c ON c.code = b.colony_code"
        " JOIN specimens sp ON sp.code = c.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY f.batch_code, f.label"
    return [_enrich_frag(store, row, day) for row in store.all(sql, tuple(params))]


def get_frag(store: Store, frag_id: int, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    frag = _enrich_frag(store, _frag_row(store, frag_id), day)
    frag["observation_history"] = store.all(
        "SELECT * FROM frag_observations WHERE frag_id = ?" " ORDER BY observed_on, id",
        (frag_id,),
    )
    return frag


def record_observation(
    store: Store,
    actor: str,
    frag_id: int,
    *,
    keeper_code: str,
    size_cm: float,
    polyp_extension: int = 3,
    tissue_loss_percent: float = 0.0,
    algae_percent: float = 0.0,
    health: str = "stable",
    observed_on: str | None = None,
    notes: str = "",
) -> Row:
    """Record a frag health observation; heavy tissue loss is disease."""
    size_cm = validate_float(size_cm, "size_cm", minimum=0.1, maximum=200)
    polyp_extension = validate_int(
        polyp_extension, "polyp_extension", minimum=0, maximum=5
    )
    tissue_loss_percent = validate_float(
        tissue_loss_percent, "tissue_loss_percent", minimum=0, maximum=100
    )
    algae_percent = validate_float(
        algae_percent, "algae_percent", minimum=0, maximum=100
    )
    health = validate_choice(health, OBSERVED_HEALTH, "health")
    day = date_or_today(observed_on, "observed_on")
    notes = optional_text(notes, "notes")
    if tissue_loss_percent >= DISEASE_TISSUE_LOSS_PERCENT:
        health = "diseased"
    with store.mutate(actor) as conn:
        frag = _frag_row(store, frag_id)
        keeper = _require_active_keeper(store, keeper_code, "observe frags")
        if frag["status"] not in LIVE_FRAG_STATUSES:
            raise ConflictError(
                f"frag {frag['batch_code']}/{frag['label']} is"
                f" {frag['status']}; only live frags are observed",
                code="frag_not_live",
            )
        require_not_before(day, str(frag["cut_on"]), "observed_on", "cut_on")
        last = store.one(
            "SELECT MAX(observed_on) AS latest FROM frag_observations"
            " WHERE frag_id = ?",
            (frag["id"],),
        )
        if last and last["latest"] and day < str(last["latest"]):
            raise ValidationError(
                f"observed_on {day} is before the latest observation"
                f" {last['latest']}; observations are chronological",
                code="date_order",
            )
        conn.execute(
            "INSERT INTO frag_observations (frag_id, keeper_code,"
            " observed_on, size_cm, polyp_extension,"
            " tissue_loss_percent, algae_percent, health, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                frag["id"],
                keeper["code"],
                day,
                size_cm,
                polyp_extension,
                tissue_loss_percent,
                algae_percent,
                health,
                notes,
                now_iso(),
            ),
        )
        # A healed frag under observation is growing, not healing;
        # a ready frag that turns diseased drops back to growing.
        new_status = str(frag["status"])
        if day >= str(frag["healed_on"]) and new_status == "healing":
            new_status = "growing"
        if health == "diseased" and new_status == "ready":
            new_status = "growing"
        conn.execute(
            "UPDATE frags SET current_size_cm = ?, status = ?,"
            " updated_at = ? WHERE id = ?",
            (size_cm, new_status, now_iso(), frag["id"]),
        )
        _refresh_batch_status(conn, str(frag["batch_code"]), day)
        store.audit(
            conn,
            actor,
            "observe",
            "frag",
            f"{frag['batch_code']}/{frag['label']}",
            f"{size_cm}cm, polyp {polyp_extension}/5, tissue loss"
            f" {tissue_loss_percent}%, algae {algae_percent}%,"
            f" {health} by {keeper['code']} on {day}",
        )
    return get_frag(store, frag_id, as_of=day)


def _refresh_batch_status(conn: sqlite3.Connection, batch_code: str, day: str) -> None:
    batch = conn.execute(
        "SELECT status, healed_on FROM frag_batches WHERE code = ?",
        (batch_code,),
    ).fetchone()
    if batch is None or batch[0] == "closed":
        return
    live = conn.execute(
        "SELECT COUNT(*) FROM frags WHERE batch_code = ?"
        " AND status IN ('healing', 'growing', 'ready')",
        (batch_code,),
    ).fetchone()[0]
    if live == 0:
        conn.execute(
            "UPDATE frag_batches SET status = 'closed', closed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, now_iso(), batch_code),
        )
    elif day >= str(batch[1]) and batch[0] == "healing":
        conn.execute(
            "UPDATE frag_batches SET status = 'grow-out', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), batch_code),
        )


def mark_ready(
    store: Store,
    actor: str,
    *,
    batch_code: str | None = None,
    frag_id: int | None = None,
    as_of: str | None = None,
) -> Row:
    """Promote every eligible frag in a batch (or one frag) to ready."""
    day = date_or_today(as_of, "as_of")
    if (batch_code is None) == (frag_id is None):
        raise ValidationError(
            "name exactly one of batch_code or frag_id", code="target_required"
        )
    with store.mutate(actor) as conn:
        if frag_id is not None:
            candidates = [_enrich_frag(store, _frag_row(store, frag_id), day)]
            label = f"frag {candidates[0]['batch_code']}/{candidates[0]['label']}"
        elif batch_code is not None:
            _batch_row(store, batch_code)
            candidates = list_frags(store, batch_code=batch_code, as_of=day)
            label = f"batch {batch_code}"
        else:  # pragma: no cover - guarded above
            raise ValidationError("target required", code="target_required")
        promoted: list[str] = []
        blocked: list[Row] = []
        for frag in candidates:
            if frag["status"] not in ("healing", "growing"):
                continue
            if frag["ready_blockers"]:
                blocked.append(
                    {
                        "frag_id": frag["id"],
                        "label": frag["label"],
                        "blockers": frag["ready_blockers"],
                    }
                )
                continue
            conn.execute(
                "UPDATE frags SET status = 'ready', ready_on = ?,"
                " updated_at = ? WHERE id = ?",
                (day, now_iso(), frag["id"]),
            )
            promoted.append(str(frag["label"]))
        if frag_id is not None and not promoted:
            frag = candidates[0]
            if frag["status"] == "ready":
                raise ConflictError("frag is already ready", code="no_change")
            if frag["status"] not in ("healing", "growing"):
                raise ConflictError(
                    f"frag is {frag['status']} and cannot become ready",
                    code="frag_not_live",
                )
            raise ConflictError(
                "frag is not ready: " + "; ".join(frag["ready_blockers"]),
                code="frag_not_ready",
            )
        store.audit(
            conn,
            actor,
            "ready",
            "frag-batch" if batch_code else "frag",
            batch_code or str(frag_id),
            f"{label}: {len(promoted)} frag(s) marked ready on {day}"
            + (f" ({', '.join(promoted)})" if promoted else ""),
        )
        result: Row = {
            "as_of": day,
            "promoted": promoted,
            "promoted_count": len(promoted),
            "blocked": blocked,
        }
    return result


def dispose_frag(
    store: Store,
    actor: str,
    frag_id: int,
    *,
    disposition: str,
    keeper_code: str,
    disposed_on: str | None = None,
    price: str | None = None,
    recipient: str = "",
    reason: str = "",
) -> Row:
    """Sell, transfer, or write off one frag.

    Only ready frags leave alive; a sale needs a positive price and
    a recipient, a death or discard needs a reason.
    """
    disposition = validate_choice(disposition, DISPOSITIONS, "disposition")
    day = date_or_today(disposed_on, "disposed_on")
    recipient = optional_text(recipient, "recipient", max_len=200)
    reason = optional_text(reason, "reason", max_len=300)
    price_cents: int | None = None
    if disposition == "sold":
        if price is None:
            raise ValidationError("a sale needs --price", code="price_required")
        price_cents = parse_money_cents(price, "price")
        if price_cents <= 0:
            raise ValidationError("price must be positive", code="invalid_money")
        if not recipient:
            raise ValidationError(
                "a sale needs a recipient (buyer)", code="recipient_required"
            )
    if disposition == "transferred" and not recipient:
        raise ValidationError(
            "a transfer needs a recipient institution",
            code="recipient_required",
        )
    if disposition in ("dead", "discarded") and not reason:
        raise ValidationError(
            f"a {disposition} frag needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        frag = _frag_row(store, frag_id)
        keeper = _require_active_keeper(store, keeper_code, "dispose of frags")
        if frag["status"] not in LIVE_FRAG_STATUSES:
            raise ConflictError(
                f"frag {frag['batch_code']}/{frag['label']} is already"
                f" {frag['status']}",
                code="frag_not_live",
            )
        require_not_before(day, str(frag["cut_on"]), "disposed_on", "cut_on")
        if disposition in ("sold", "transferred") and frag["status"] != "ready":
            enriched = _enrich_frag(store, dict(frag), day)
            raise ConflictError(
                f"frag {frag['batch_code']}/{frag['label']} is"
                f" {frag['status']}, not ready; only ready frags are"
                " sold or transferred"
                + (
                    " (" + "; ".join(enriched["ready_blockers"]) + ")"
                    if enriched["ready_blockers"]
                    else ""
                ),
                code="frag_not_ready",
            )
        conn.execute(
            "UPDATE frags SET status = ?, disposed_on = ?,"
            " sale_price_cents = ?, recipient = ?,"
            " disposition_reason = ?, updated_at = ? WHERE id = ?",
            (
                disposition,
                day,
                price_cents,
                recipient,
                reason,
                now_iso(),
                frag["id"],
            ),
        )
        _refresh_batch_status(conn, str(frag["batch_code"]), day)
        detail = f"{disposition} by {keeper['code']} on {day}"
        if price_cents is not None:
            detail += f" for {format_money(price_cents)} to {recipient}"
        elif recipient:
            detail += f" to {recipient}"
        if reason:
            detail += f": {reason}"
        store.audit(
            conn,
            actor,
            "dispose",
            "frag",
            f"{frag['batch_code']}/{frag['label']}",
            detail,
        )
    return get_frag(store, frag_id, as_of=day)


# -- reporting --------------------------------------------------------------------


def due_observations(
    store: Store,
    *,
    as_of: str | None = None,
    interval_days: int = OBSERVATION_INTERVAL_DAYS,
) -> list[Row]:
    """Live frags whose last observation is stale (or never taken)."""
    day = date_or_today(as_of, "as_of")
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=365)
    frags = [
        frag
        for frag in list_frags(store, as_of=day)
        if frag["status"] in LIVE_FRAG_STATUSES
        and int(frag["days_since_observation"]) > interval_days
    ]
    frags.sort(key=lambda f: -int(f["days_since_observation"]))
    for frag in frags:
        frag["overdue_days"] = int(frag["days_since_observation"]) - interval_days
    return frags


def propagation_report(
    store: Store, *, as_of: str | None = None, days: int = 365
) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    from reefly.values import add_days as _add

    since = _add(day, -days)
    batches = store.all(
        "SELECT * FROM frag_batches WHERE cut_on BETWEEN ? AND ?",
        (since, day),
    )
    frags = store.all(
        "SELECT f.*, sp.species_code FROM frags f"
        " JOIN frag_batches b ON b.code = f.batch_code"
        " JOIN coral_colonies c ON c.code = b.colony_code"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " WHERE b.cut_on BETWEEN ? AND ?",
        (since, day),
    )
    by_status: dict[str, int] = {}
    for frag in frags:
        by_status[str(frag["status"])] = by_status.get(str(frag["status"]), 0) + 1
    sold = [frag for frag in frags if frag["status"] == "sold"]
    revenue_cents = sum(int(frag["sale_price_cents"] or 0) for frag in sold)
    decided = sum(1 for frag in frags if frag["status"] in DISPOSITIONS)
    survived = sum(1 for frag in frags if frag["status"] in ("sold", "transferred"))
    by_species: dict[str, Row] = {}
    for frag in frags:
        entry = by_species.setdefault(
            str(frag["species_code"]),
            {
                "species_code": frag["species_code"],
                "frags": 0,
                "live": 0,
                "ready": 0,
                "sold": 0,
                "lost": 0,
                "revenue_cents": 0,
            },
        )
        entry["frags"] = int(entry["frags"]) + 1
        if frag["status"] in LIVE_FRAG_STATUSES:
            entry["live"] = int(entry["live"]) + 1
        if frag["status"] == "ready":
            entry["ready"] = int(entry["ready"]) + 1
        if frag["status"] == "sold":
            entry["sold"] = int(entry["sold"]) + 1
            entry["revenue_cents"] = int(entry["revenue_cents"]) + int(
                frag["sale_price_cents"] or 0
            )
        if frag["status"] in ("dead", "discarded"):
            entry["lost"] = int(entry["lost"]) + 1
    growth = [
        float(frag["growth_mm_per_month"])
        for frag in list_frags(store, as_of=day)
        if frag["growth_mm_per_month"] is not None
        and frag["status"] in LIVE_FRAG_STATUSES
    ]
    colonies = list_colonies(store, as_of=day)
    return {
        "as_of": day,
        "days": days,
        "colonies": len(colonies),
        "colonies_cuttable": sum(1 for c in colonies if c["cuttable"]),
        "colonies_recovering": sum(1 for c in colonies if c["recovering"]),
        "batches_cut": len(batches),
        "frags": len(frags),
        "by_status": by_status,
        "survival_percent": percent(survived, decided) if decided else None,
        "revenue_cents": revenue_cents,
        "revenue": format_money(revenue_cents),
        "average_sale_cents": revenue_cents // len(sold) if sold else None,
        "ready_inventory": by_status.get("ready", 0),
        "observations_due": len(due_observations(store, as_of=day)),
        "mean_growth_mm_per_month": (
            round(sum(growth) / len(growth), 2) if growth else None
        ),
        "by_species": sorted(by_species.values(), key=lambda e: str(e["species_code"])),
    }
