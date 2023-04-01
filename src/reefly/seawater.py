"""Artificial seawater and source-water batches.

``watercare.py`` knows how much salt a water change needs and keeps
the salt stock; this module is the water itself, from intake to the
tank it ends up in:

* Source water is registered by origin (municipal, RO/DI, well, sea
  intake, rainwater, delivered) with its native salinity, and mixed
  or stored in a named storage vessel. One live batch per vessel:
  topping a vessel up with a second batch would destroy the
  traceability the whole exercise exists for.
* A batch has a kind (artificial seawater, natural seawater,
  brackish, RO water, freshwater), a target salinity inside that
  kind's plausible band, a volume that may not exceed its vessel,
  and a shelf life. Mixing artificial or brackish water draws the
  salt it needs from the shared salt stock and refuses when the
  stock cannot cover it.
* Nothing is released on trust. QC tests judge salinity against the
  target, pH against the kind's band, and ammonia/nitrite/nitrate/
  dissolved oxygen against husbandry bands; missing measurements
  fail. Adjusting a batch with salt or water starts a new QC epoch,
  so a pass from before the adjustment cannot release it, and the
  releasing pass must be fresh.
* Allocation delivers a released, unexpired batch to a tank with
  volume accounting on both sides: the batch cannot give more than
  it holds, a tank cannot receive more than it holds, the batch kind
  must suit the tank's salinity class, and the predicted salinity
  after the change -- from the tank's latest test -- may not swing
  further than a water change safely may.
* Batches expire and are swept; a recalled batch flags every tank
  that received it until each flag is acknowledged with the action
  taken, so a bad mix can be traced to every animal it touched.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly import watercare
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

SOURCE_KINDS = (
    "municipal",
    "ro-di",
    "well",
    "sea-intake",
    "rainwater",
    "delivered",
)
STORAGE_STATUSES = ("in-service", "cleaning", "out-of-service")
BATCH_KINDS = (
    "artificial-seawater",
    "natural-seawater",
    "brackish-water",
    "ro-water",
    "freshwater",
)
BATCH_STATUSES = (
    "mixing",
    "qc-pending",
    "released",
    "quarantined",
    "recalled",
    "expired",
    "exhausted",
    "discarded",
)
# Statuses in which a batch physically occupies its storage vessel.
OCCUPYING_STATUSES = ("mixing", "qc-pending", "released", "quarantined", "recalled")
ALLOCATION_PURPOSES = ("water-change", "top-off", "fill", "quarantine", "other")
# kind -> (min target salinity, max target salinity, default shelf days,
#          pH band, tank salinity classes it may be delivered to)
_KIND_RULES: dict[
    str, tuple[float, float, int, tuple[float, float], tuple[str, ...]]
] = {
    "artificial-seawater": (30.0, 38.0, 14, (7.8, 8.5), ("marine",)),
    "natural-seawater": (28.0, 38.0, 7, (7.8, 8.5), ("marine",)),
    "brackish-water": (5.0, 25.0, 14, (7.0, 8.5), ("brackish",)),
    # RO water is the universal top-off: it carries no salt anywhere.
    "ro-water": (0.0, 0.5, 30, (6.0, 8.0), ("fresh", "brackish", "marine")),
    "freshwater": (0.0, 1.0, 30, (6.5, 8.0), ("fresh", "brackish")),
}
# Kinds whose mixing consumes salt from the shared stock.
_SALTED_KINDS = ("artificial-seawater", "brackish-water")
# Salinity must land within this of the target to pass QC.
SALINITY_TOLERANCE_PPT = 0.5
# A releasing QC pass must be no older than this.
QC_FRESH_DAYS = 2
# Largest predicted salinity swing one allocation may cause, matching
# the routine water-change rail in watercare.py.
MAX_SALINITY_SWING_PPT = 2.0


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _days_between(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _draw_salt(store: Store, conn: sqlite3.Connection, kg: float, what: str) -> None:
    stock = watercare.salt_stock(store)
    if float(stock["kg"]) < kg:
        raise ConflictError(
            f"{what} needs {kg:.1f} kg of salt but only"
            f" {float(stock['kg']):.1f} kg is in stock; restock salt"
            " or mix without drawing stock",
            code="insufficient_salt",
        )
    conn.execute(
        "UPDATE salt_stock SET kg = kg - ?, updated_at = ? WHERE id = 1",
        (kg, now_iso()),
    )


# -- sources and storage ------------------------------------------------------


def get_source(store: Store, code: str) -> Row:
    code = validate_code(code, "source code")
    row = store.one("SELECT * FROM water_sources WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"water source {code} does not exist", code="source_not_found"
        )
    return row


def create_source(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    salinity_ppt: float = 0.0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "source code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, SOURCE_KINDS, "kind")
    salinity = validate_float(salinity_ppt, "salinity_ppt", minimum=0, maximum=45)
    if kind == "ro-di" and salinity > 0.5:
        raise ValidationError(
            "RO/DI water should measure under 0.5 ppt; check the"
            " membrane or the reading",
            code="source_salinity_implausible",
        )
    if kind == "sea-intake" and salinity < 25:
        raise ValidationError(
            "sea intake water under 25 ppt is not seawater; check the"
            " intake or the reading",
            code="source_salinity_implausible",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM water_sources WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"water source {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO water_sources (code, name, kind, salinity_ppt,"
            " status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'active', ?, ?, ?)",
            (code, name, kind, salinity, notes, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "create",
            "water_source",
            code,
            f"{kind} at {salinity:g} ppt",
        )
    return get_source(store, code)


def list_sources(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT * FROM water_sources WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, ("active", "inactive"), "status"))
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def set_source_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, ("active", "inactive"), "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        source = get_source(store, code)
        if source["status"] == status:
            raise ConflictError(
                f"water source {code} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE water_sources SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), source["code"]),
        )
        store.audit(
            conn,
            actor,
            f"source-{status}",
            "water_source",
            str(source["code"]),
            reason,
        )
    return get_source(store, code)


def _storage_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    live = store.one(
        "SELECT code, kind, status, remaining_litres FROM seawater_batches"
        " WHERE storage_code = ? AND status IN"
        " ('mixing', 'qc-pending', 'released', 'quarantined', 'recalled')"
        " ORDER BY mixed_on DESC LIMIT 1",
        (row["code"],),
    )
    row["live_batch"] = live
    row["occupied_litres"] = float(live["remaining_litres"]) if live else 0.0
    return row


def get_storage(store: Store, code: str) -> Row:
    code = validate_code(code, "storage code")
    row = store.one("SELECT * FROM seawater_storage WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"seawater storage {code} does not exist",
            code="storage_not_found",
        )
    return _storage_extras(store, row)


def create_storage(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    capacity_litres: float,
    location: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "storage code")
    name = validate_text(name, "name")
    capacity = validate_float(
        capacity_litres, "capacity_litres", minimum=1, maximum=10_000_000
    )
    location = optional_text(location, "location", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM seawater_storage WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"seawater storage {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO seawater_storage (code, name, capacity_litres,"
            " location, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'in-service', ?, ?, ?)",
            (code, name, capacity, location, notes, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "create",
            "seawater_storage",
            code,
            f"{capacity:g} L at {location or 'unspecified'}",
        )
    return get_storage(store, code)


def list_storage(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT * FROM seawater_storage WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, STORAGE_STATUSES, "status"))
    sql += " ORDER BY code"
    return [_storage_extras(store, r) for r in store.all(sql, tuple(params))]


def set_storage_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, STORAGE_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        storage = get_storage(store, code)
        if storage["status"] == status:
            raise ConflictError(f"storage {code} is already {status}", code="no_change")
        if status != "in-service" and storage["live_batch"]:
            raise ConflictError(
                f"storage {code} still holds batch"
                f" {storage['live_batch']['code']}; empty or discard it"
                " before taking the vessel out of service",
                code="storage_occupied",
            )
        conn.execute(
            "UPDATE seawater_storage SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), storage["code"]),
        )
        store.audit(
            conn,
            actor,
            f"storage-{status}",
            "seawater_storage",
            str(storage["code"]),
            reason,
        )
    return get_storage(store, code)


# -- batches ------------------------------------------------------------------


def _batch_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    reference = as_of or today_iso()
    allocated = require_row(
        store.one(
            "SELECT COALESCE(SUM(volume_litres), 0) AS litres,"
            " COUNT(*) AS n FROM batch_allocations WHERE batch_code = ?",
            (row["code"],),
        )
    )
    row["allocated_litres"] = round(float(allocated["litres"]), 2)
    row["allocation_count"] = int(allocated["n"])
    row["days_to_expiry"] = _days_between(reference, str(row["expires_on"]))
    row["expired"] = bool(
        row["status"] in OCCUPYING_STATUSES and reference > str(row["expires_on"])
    )
    row["usable"] = bool(row["status"] == "released" and not row["expired"])
    latest_qc = store.one(
        "SELECT * FROM batch_qc_tests WHERE batch_code = ?"
        " ORDER BY tested_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["latest_qc"] = latest_qc
    row["qc_passed_current_epoch"] = bool(
        latest_qc
        and latest_qc["outcome"] == "pass"
        and int(latest_qc["qc_epoch"]) == int(row["qc_epoch"])
    )
    return row


def get_batch(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "batch code")
    row = store.one("SELECT * FROM seawater_batches WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"seawater batch {code} does not exist", code="batch_not_found"
        )
    return _batch_extras(store, row, as_of=as_of)


def _raw_batch(store: Store, code: str) -> Row:
    code = validate_code(code, "batch code")
    row = store.one("SELECT * FROM seawater_batches WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"seawater batch {code} does not exist", code="batch_not_found"
        )
    return row


def list_batches(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    usable_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM seawater_batches WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, BATCH_STATUSES, "status"))
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, BATCH_KINDS, "kind"))
    sql += " ORDER BY expires_on, code"
    rows = [_batch_extras(store, r, as_of=as_of) for r in store.all(sql, tuple(params))]
    if usable_only:
        rows = [r for r in rows if r["usable"]]
    return rows


def mix_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    source_code: str,
    storage_code: str,
    kind: str,
    volume_litres: float,
    target_salinity_ppt: float,
    mixed_on: str | None = None,
    shelf_life_days: int | None = None,
    use_salt_stock: bool = True,
    notes: str = "",
) -> Row:
    code = validate_code(code, "batch code")
    kind = validate_choice(kind, BATCH_KINDS, "kind")
    volume = validate_float(
        volume_litres, "volume_litres", minimum=1, maximum=10_000_000
    )
    target = validate_float(
        target_salinity_ppt, "target_salinity_ppt", minimum=0, maximum=45
    )
    low, high, default_shelf, _ph, _classes = _KIND_RULES[kind]
    if not low <= target <= high:
        raise ValidationError(
            f"a {kind} batch targets {low:g}-{high:g} ppt;"
            f" {target:g} ppt is outside that band",
            code="target_salinity_out_of_band",
        )
    mixed = _date_or_today(mixed_on, "mixed_on")
    shelf = (
        validate_int(shelf_life_days, "shelf_life_days", minimum=1, maximum=90)
        if shelf_life_days is not None
        else default_shelf
    )
    expires = (date.fromisoformat(mixed) + timedelta(days=shelf)).isoformat()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM seawater_batches WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"seawater batch {code} already exists", code="duplicate"
            )
        source = get_source(store, source_code)
        if source["status"] != "active":
            raise ConflictError(
                f"water source {source['code']} is {source['status']}",
                code="source_inactive",
            )
        storage = get_storage(store, storage_code)
        if storage["status"] != "in-service":
            raise ConflictError(
                f"storage {storage['code']} is {storage['status']}",
                code="storage_not_in_service",
            )
        if storage["live_batch"]:
            raise ConflictError(
                f"storage {storage['code']} already holds batch"
                f" {storage['live_batch']['code']}"
                f" ({storage['live_batch']['status']}); one live batch"
                " per vessel keeps batches traceable",
                code="storage_occupied",
            )
        if volume > float(storage["capacity_litres"]):
            raise ConflictError(
                f"{volume:g} L does not fit storage {storage['code']}"
                f" ({float(storage['capacity_litres']):g} L)",
                code="volume_exceeds_storage",
            )
        salt_kg = 0.0
        if kind in _SALTED_KINDS:
            # Source water may already carry some salt; only the
            # deficit is drawn from stock.
            deficit = max(0.0, target - float(source["salinity_ppt"]))
            salt_kg = round(watercare.salt_kg_for(volume, deficit), 3)
            if use_salt_stock and salt_kg > 0:
                _draw_salt(store, conn, salt_kg, f"mixing {code}")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO seawater_batches (code, source_code,"
            " storage_code, kind, status, target_salinity_ppt,"
            " volume_litres, remaining_litres, salt_kg_used, mixed_on,"
            " expires_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'mixing', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                source["code"],
                storage["code"],
                kind,
                target,
                volume,
                volume,
                salt_kg,
                mixed,
                expires,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "mix",
            "seawater_batch",
            code,
            f"{kind} {volume:g} L at {target:g} ppt from"
            f" {source['code']} in {storage['code']};"
            f" salt {salt_kg:g} kg; expires {expires}",
        )
    return get_batch(store, code)


def adjust_batch(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    amount: float,
    reason: str,
    on: str | None = None,
    use_salt_stock: bool = True,
) -> Row:
    """Correct a batch with salt (kg) or water (litres).

    Either correction starts a new QC epoch: any earlier pass judged
    different water and cannot release the adjusted batch.
    """
    kind = validate_choice(kind, ("salt", "water"), "kind")
    amount = validate_float(amount, "amount", minimum=0.001)
    reason = validate_text(reason, "reason", max_len=300)
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] not in ("mixing", "qc-pending", "quarantined"):
            raise ConflictError(
                f"batch {code} is {batch['status']} and can no longer" " be adjusted",
                code="batch_not_adjustable",
            )
        if kind == "salt" and batch["kind"] not in _SALTED_KINDS:
            raise ConflictError(
                f"adding salt to a {batch['kind']} batch defeats its" " purpose",
                code="adjustment_not_applicable",
            )
        if kind == "water":
            storage = get_storage(store, str(batch["storage_code"]))
            new_volume = float(batch["volume_litres"]) + amount
            if new_volume > float(storage["capacity_litres"]):
                raise ConflictError(
                    f"adding {amount:g} L would take batch {code} to"
                    f" {new_volume:g} L over storage"
                    f" {storage['code']}'s"
                    f" {float(storage['capacity_litres']):g} L",
                    code="volume_exceeds_storage",
                )
            conn.execute(
                "UPDATE seawater_batches SET volume_litres = ?,"
                " remaining_litres = remaining_litres + ?,"
                " qc_epoch = qc_epoch + 1, status = 'qc-pending',"
                " updated_at = ? WHERE code = ?",
                (new_volume, amount, now_iso(), code),
            )
        else:
            if use_salt_stock:
                _draw_salt(store, conn, amount, f"adjusting {code}")
            conn.execute(
                "UPDATE seawater_batches SET"
                " salt_kg_used = salt_kg_used + ?,"
                " qc_epoch = qc_epoch + 1, status = 'qc-pending',"
                " updated_at = ? WHERE code = ?",
                (amount, now_iso(), code),
            )
        conn.execute(
            "INSERT INTO batch_adjustments (batch_code, kind, amount,"
            " reason, adjusted_on, adjusted_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, kind, amount, reason, day, actor, now_iso()),
        )
        store.audit(
            conn,
            actor,
            f"adjust-{kind}",
            "seawater_batch",
            code,
            f"+{amount:g} {'kg salt' if kind == 'salt' else 'L water'}:" f" {reason}",
        )
    return get_batch(store, code)


def list_adjustments(store: Store, code: str) -> list[Row]:
    batch = _raw_batch(store, code)
    return store.all(
        "SELECT * FROM batch_adjustments WHERE batch_code = ?"
        " ORDER BY adjusted_on, id",
        (batch["code"],),
    )


# -- QC and release -----------------------------------------------------------

_QC_COLUMNS = {
    "salinity": ("salinity_ppt", 0.0, 45.0),
    "temperature": ("temperature_c", -2.0, 40.0),
    "ph": ("ph", 0.0, 14.0),
    "ammonia": ("ammonia_mg_l", 0.0, 50.0),
    "nitrite": ("nitrite_mg_l", 0.0, 50.0),
    "nitrate": ("nitrate_mg_l", 0.0, 500.0),
    "alkalinity": ("alkalinity_dkh", 0.0, 30.0),
    "calcium": ("calcium_mg_l", 0.0, 1000.0),
    "dissolved_oxygen": ("dissolved_oxygen_mg_l", 0.0, 20.0),
}
_QC_REQUIRED = ("salinity", "ph", "ammonia", "nitrite")


def evaluate_qc(batch: Row, readings: dict[str, float]) -> list[str]:
    """Judge QC readings for a batch; empty list is a pass."""
    failures: list[str] = []
    for name in _QC_REQUIRED:
        if name not in readings:
            failures.append(f"{name} was not measured")
    if "salinity" in readings:
        target = float(batch["target_salinity_ppt"])
        if abs(readings["salinity"] - target) > SALINITY_TOLERANCE_PPT:
            failures.append(
                f"salinity {readings['salinity']:g} ppt is more than"
                f" {SALINITY_TOLERANCE_PPT:g} ppt from the"
                f" {target:g} ppt target"
            )
    if "ph" in readings:
        low, high = _KIND_RULES[str(batch["kind"])][3]
        if not low <= readings["ph"] <= high:
            failures.append(
                f"pH {readings['ph']:g} is outside the {low:g}-{high:g}"
                f" band for {batch['kind']}"
            )
    bands = {
        "ammonia": (None, 0.02),
        "nitrite": (None, 0.05),
        "nitrate": (None, 40.0),
        "dissolved_oxygen": (5.0, None),
    }
    for name, (band_low, band_high) in bands.items():
        if name not in readings:
            continue
        value = readings[name]
        if band_low is not None and value < band_low:
            failures.append(f"{name} {value:g} is below {band_low:g}")
        if band_high is not None and value > band_high:
            failures.append(f"{name} {value:g} exceeds {band_high:g}")
    if batch["kind"] in ("artificial-seawater", "natural-seawater"):
        if "alkalinity" in readings and not 7.0 <= readings["alkalinity"] <= 12.0:
            failures.append(
                f"alkalinity {readings['alkalinity']:g} dKH is outside"
                " the 7-12 reef band"
            )
        if "calcium" in readings and not 380.0 <= readings["calcium"] <= 480.0:
            failures.append(
                f"calcium {readings['calcium']:g} mg/L is outside the"
                " 380-480 reef band"
            )
    return failures


def record_qc(
    store: Store,
    actor: str,
    code: str,
    *,
    tested_on: str | None = None,
    notes: str = "",
    **readings: float | None,
) -> Row:
    clean: dict[str, float] = {}
    for name, value in readings.items():
        if value is None:
            continue
        if name not in _QC_COLUMNS:
            raise ValidationError(f"unknown QC parameter {name!r}")
        _column, low, high = _QC_COLUMNS[name]
        clean[name] = validate_float(value, name, minimum=low, maximum=high)
    if not clean:
        raise ValidationError(
            "a QC test needs at least one measured parameter",
            code="empty_test",
        )
    tested = _date_or_today(tested_on, "tested_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] not in ("mixing", "qc-pending", "quarantined"):
            raise ConflictError(
                f"batch {code} is {batch['status']}; QC belongs to"
                " batches still being proven",
                code="batch_not_in_qc",
            )
        if tested < str(batch["mixed_on"]):
            raise ValidationError(
                "a QC test cannot predate the batch being mixed",
                code="invalid_range",
            )
        failures = evaluate_qc(batch, clean)
        outcome = "pass" if not failures else "fail"
        columns = [_QC_COLUMNS[name][0] for name in clean]
        placeholders = ", ".join("?" for _ in columns)
        cursor = conn.execute(
            # Column names come only from the fixed _QC_COLUMNS map.
            "INSERT INTO batch_qc_tests (batch_code, qc_epoch,"  # noqa: S608
            f" tested_on, tester, {', '.join(columns)}, outcome,"
            f" failures, notes, created_at)"
            f" VALUES (?, ?, ?, ?, {placeholders}, ?, ?, ?, ?)",
            (
                code,
                int(batch["qc_epoch"]),
                tested,
                actor,
                *clean.values(),
                outcome,
                "; ".join(failures),
                notes,
                now_iso(),
            ),
        )
        qc_id = int(cursor.lastrowid or 0)
        if batch["status"] == "mixing":
            conn.execute(
                "UPDATE seawater_batches SET status = 'qc-pending',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), code),
            )
        store.audit(
            conn,
            actor,
            f"qc-{outcome}",
            "seawater_batch",
            code,
            "; ".join(failures) if failures else "QC passed",
        )
    row = require_row(store.one("SELECT * FROM batch_qc_tests WHERE id = ?", (qc_id,)))
    row["failure_list"] = failures
    return row


def list_qc(store: Store, code: str) -> list[Row]:
    batch = _raw_batch(store, code)
    return store.all(
        "SELECT * FROM batch_qc_tests WHERE batch_code = ?" " ORDER BY tested_on, id",
        (batch["code"],),
    )


def release_batch(store: Store, actor: str, code: str, *, on: str | None = None) -> Row:
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] not in ("qc-pending", "quarantined"):
            raise ConflictError(
                f"batch {code} is {batch['status']} and cannot be" " released",
                code="batch_not_releasable",
            )
        if day > str(batch["expires_on"]):
            raise ConflictError(
                f"batch {code} expired on {batch['expires_on']};"
                " stale water is not released",
                code="batch_expired",
            )
        latest = store.one(
            "SELECT * FROM batch_qc_tests WHERE batch_code = ?"
            " AND qc_epoch = ? ORDER BY tested_on DESC, id DESC"
            " LIMIT 1",
            (code, int(batch["qc_epoch"])),
        )
        if latest is None:
            raise ConflictError(
                f"batch {code} has no QC test since its last"
                " adjustment; test it before release",
                code="qc_missing",
            )
        if latest["outcome"] != "pass":
            raise ConflictError(
                f"batch {code}'s latest QC failed:" f" {latest['failures']}",
                code="qc_failed",
            )
        age = _days_between(str(latest["tested_on"]), day)
        if age < 0 or age > QC_FRESH_DAYS:
            raise ConflictError(
                f"batch {code}'s passing QC is from"
                f" {latest['tested_on']}; release within"
                f" {QC_FRESH_DAYS} days of the pass or retest",
                code="qc_stale",
            )
        conn.execute(
            "UPDATE seawater_batches SET status = 'released',"
            " released_on = ?, released_by = ?, status_reason = '',"
            " updated_at = ? WHERE code = ?",
            (day, actor, now_iso(), code),
        )
        store.audit(
            conn,
            actor,
            "release",
            "seawater_batch",
            code,
            f"{float(batch['remaining_litres']):g} L released;"
            f" QC pass {latest['tested_on']}",
        )
    return get_batch(store, code, as_of=day)


def quarantine_batch(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] not in ("mixing", "qc-pending", "released"):
            raise ConflictError(
                f"batch {code} is {batch['status']} and cannot be" " quarantined",
                code="invalid_batch_transition",
            )
        conn.execute(
            "UPDATE seawater_batches SET status = 'quarantined',"
            " status_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), code),
        )
        store.audit(conn, actor, "quarantine", "seawater_batch", code, reason)
    return get_batch(store, code)


def discard_batch(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] in ("exhausted", "discarded"):
            raise ConflictError(
                f"batch {code} is already {batch['status']}",
                code="invalid_batch_transition",
            )
        written_off = float(batch["remaining_litres"])
        conn.execute(
            "UPDATE seawater_batches SET status = 'discarded',"
            " remaining_litres = 0, status_reason = ?, updated_at = ?"
            " WHERE code = ?",
            (reason, now_iso(), code),
        )
        store.audit(
            conn,
            actor,
            "discard",
            "seawater_batch",
            code,
            f"{written_off:g} L written off: {reason}",
        )
    result = get_batch(store, code)
    result["written_off_litres"] = written_off
    return result


# -- allocation, expiry, recall -----------------------------------------------


def allocate(
    store: Store,
    actor: str,
    code: str,
    tank_code: str,
    *,
    volume_litres: float,
    purpose: str = "water-change",
    on: str | None = None,
    notes: str = "",
) -> Row:
    volume = validate_float(volume_litres, "volume_litres", minimum=0.1)
    purpose = validate_choice(purpose, ALLOCATION_PURPOSES, "purpose")
    day = _date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] != "released":
            raise ConflictError(
                f"batch {code} is {batch['status']}; only released"
                " batches may be delivered to a tank",
                code="batch_not_released",
            )
        if day > str(batch["expires_on"]):
            raise ConflictError(
                f"batch {code} expired on {batch['expires_on']}",
                code="batch_expired",
            )
        if volume > float(batch["remaining_litres"]):
            raise ConflictError(
                f"batch {code} holds"
                f" {float(batch['remaining_litres']):g} L; cannot"
                f" deliver {volume:g} L",
                code="insufficient_batch_volume",
            )
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        classes = _KIND_RULES[str(batch["kind"])][4]
        if tank["salinity_class"] not in classes:
            raise ConflictError(
                f"a {batch['kind']} batch cannot go into"
                f" {tank['code']}, a {tank['salinity_class']} tank",
                code="batch_tank_mismatch",
            )
        if volume > float(tank["volume_litres"]):
            raise ConflictError(
                f"{volume:g} L is more than tank {tank['code']}"
                f" holds ({float(tank['volume_litres']):g} L)",
                code="volume_exceeds_tank",
            )
        predicted: float | None = None
        latest_test = store.one(
            "SELECT salinity_ppt FROM water_tests WHERE tank_code = ?"
            " AND salinity_ppt IS NOT NULL"
            " ORDER BY tested_at DESC, id DESC LIMIT 1",
            (tank["code"],),
        )
        if latest_test is not None and purpose != "top-off":
            fraction = volume / float(tank["volume_litres"])
            current = float(latest_test["salinity_ppt"])
            predicted = round(
                watercare.diluted_value(
                    current, float(batch["target_salinity_ppt"]), fraction
                ),
                3,
            )
            swing = abs(predicted - current)
            if swing > MAX_SALINITY_SWING_PPT:
                raise ConflictError(
                    f"delivering {volume:g} L at"
                    f" {float(batch['target_salinity_ppt']):g} ppt"
                    f" would swing {tank['code']} from {current:g}"
                    f" to {predicted:g} ppt, over the"
                    f" {MAX_SALINITY_SWING_PPT:g} ppt safe swing",
                    code="salinity_swing",
                )
        cursor = conn.execute(
            "INSERT INTO batch_allocations (batch_code, tank_code,"
            " volume_litres, purpose, allocated_on, allocated_by,"
            " predicted_salinity_ppt, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                volume,
                purpose,
                day,
                actor,
                predicted,
                notes,
                now_iso(),
            ),
        )
        allocation_id = int(cursor.lastrowid or 0)
        remaining = round(float(batch["remaining_litres"]) - volume, 3)
        conn.execute(
            "UPDATE seawater_batches SET remaining_litres = ?,"
            " status = CASE WHEN ? <= 0 THEN 'exhausted'"
            " ELSE status END, updated_at = ? WHERE code = ?",
            (max(remaining, 0.0), remaining, now_iso(), code),
        )
        store.audit(
            conn,
            actor,
            "allocate",
            "seawater_batch",
            code,
            f"{volume:g} L to {tank['code']} ({purpose});"
            f" {max(remaining, 0.0):g} L left",
        )
    row = require_row(
        store.one(
            "SELECT * FROM batch_allocations WHERE id = ?",
            (allocation_id,),
        )
    )
    row["batch_remaining_litres"] = max(remaining, 0.0)
    return row


def list_allocations(
    store: Store,
    *,
    batch_code: str | None = None,
    tank_code: str | None = None,
    recall_outstanding: bool = False,
) -> list[Row]:
    sql = "SELECT * FROM batch_allocations WHERE 1 = 1"
    params: list[object] = []
    if batch_code:
        sql += " AND batch_code = ?"
        params.append(validate_code(batch_code, "batch code"))
    if tank_code:
        sql += " AND tank_code = ?"
        params.append(validate_code(tank_code, "tank code"))
    if recall_outstanding:
        sql += " AND recall_flagged = 1 AND recall_acknowledged_on IS NULL"
    sql += " ORDER BY allocated_on, id"
    return store.all(sql, tuple(params))


def sweep_expired(store: Store, actor: str, *, as_of: str | None = None) -> Row:
    """Mark batches past their shelf life expired, writing off stock."""
    reference = _date_or_today(as_of, "as_of")
    with store.mutate(actor) as conn:
        stale = store.all(
            "SELECT code, remaining_litres, expires_on"
            " FROM seawater_batches WHERE status IN"
            " ('mixing', 'qc-pending', 'released', 'quarantined')"
            " AND expires_on < ? ORDER BY code",
            (reference,),
        )
        for batch in stale:
            conn.execute(
                "UPDATE seawater_batches SET status = 'expired',"
                " remaining_litres = 0, status_reason = ?,"
                " updated_at = ? WHERE code = ?",
                (
                    f"expired on {batch['expires_on']}",
                    now_iso(),
                    batch["code"],
                ),
            )
            store.audit(
                conn,
                actor,
                "expire",
                "seawater_batch",
                str(batch["code"]),
                f"{float(batch['remaining_litres']):g} L written off",
            )
    return {
        "as_of": reference,
        "expired_batches": [str(b["code"]) for b in stale],
        "written_off_litres": round(
            sum(float(b["remaining_litres"]) for b in stale), 2
        ),
    }


def recall_batch(
    store: Store, actor: str, code: str, *, reason: str, on: str | None = None
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        batch = _raw_batch(store, code)
        if batch["status"] in ("recalled", "discarded", "exhausted"):
            raise ConflictError(
                f"batch {code} is {batch['status']} and cannot be" " recalled",
                code="invalid_batch_transition",
            )
        conn.execute(
            "UPDATE seawater_batches SET status = 'recalled',"
            " status_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), code),
        )
        cursor = conn.execute(
            "UPDATE batch_allocations SET recall_flagged = 1" " WHERE batch_code = ?",
            (code,),
        )
        flagged = cursor.rowcount
        store.audit(
            conn,
            actor,
            "recall",
            "seawater_batch",
            code,
            f"{reason}; {flagged} allocation(s) flagged on {day}",
        )
    result = get_batch(store, code, as_of=day)
    affected = list_allocations(store, batch_code=code)
    result["recall_reason"] = reason
    result["flagged_allocations"] = flagged
    result["affected_tanks"] = sorted({str(a["tank_code"]) for a in affected})
    result["affected_litres"] = round(
        sum(float(a["volume_litres"]) for a in affected), 2
    )
    return result


def acknowledge_recall(
    store: Store,
    actor: str,
    allocation_id: int,
    *,
    action: str,
    on: str | None = None,
) -> Row:
    allocation_id = validate_int(allocation_id, "allocation_id", minimum=1)
    action = validate_text(action, "action", max_len=300)
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        allocation = store.one(
            "SELECT * FROM batch_allocations WHERE id = ?",
            (allocation_id,),
        )
        if allocation is None:
            raise NotFoundError(
                f"batch allocation {allocation_id} does not exist",
                code="allocation_not_found",
            )
        if not allocation["recall_flagged"]:
            raise ConflictError(
                f"allocation {allocation_id} is not under recall",
                code="not_recalled",
            )
        if allocation["recall_acknowledged_on"]:
            raise ConflictError(
                f"allocation {allocation_id} was already acknowledged"
                f" on {allocation['recall_acknowledged_on']}",
                code="recall_already_acknowledged",
            )
        conn.execute(
            "UPDATE batch_allocations SET recall_acknowledged_by = ?,"
            " recall_acknowledged_on = ?, recall_action = ?"
            " WHERE id = ?",
            (actor, day, action, allocation_id),
        )
        store.audit(
            conn,
            actor,
            "recall-ack",
            "seawater_batch",
            str(allocation["batch_code"]),
            f"tank {allocation['tank_code']}: {action}",
        )
    return require_row(
        store.one(
            "SELECT * FROM batch_allocations WHERE id = ?",
            (allocation_id,),
        )
    )


def seawater_report(
    store: Store, *, as_of: str | None = None, within_days: int = 3
) -> Row:
    reference = _date_or_today(as_of, "as_of")
    within_days = validate_int(within_days, "within_days", minimum=0, maximum=365)
    batches = list_batches(store, as_of=reference)
    horizon = (date.fromisoformat(reference) + timedelta(days=within_days)).isoformat()
    qc = require_row(
        store.one(
            "SELECT COUNT(*) AS total,"
            " COALESCE(SUM(outcome = 'pass'), 0) AS passed"
            " FROM batch_qc_tests"
        )
    )
    outstanding = list_allocations(store, recall_outstanding=True)
    return {
        "as_of": reference,
        "batches_by_status": {
            status: sum(1 for b in batches if b["status"] == status)
            for status in BATCH_STATUSES
            if any(b["status"] == status for b in batches)
        },
        "available_litres_by_kind": {
            kind: round(
                sum(
                    float(b["remaining_litres"])
                    for b in batches
                    if b["usable"] and b["kind"] == kind
                ),
                2,
            )
            for kind in BATCH_KINDS
            if any(b["usable"] and b["kind"] == kind for b in batches)
        },
        "available_litres": round(
            sum(float(b["remaining_litres"]) for b in batches if b["usable"]),
            2,
        ),
        "expiring_soon": [
            {
                "code": b["code"],
                "kind": b["kind"],
                "status": b["status"],
                "expires_on": b["expires_on"],
                "remaining_litres": b["remaining_litres"],
            }
            for b in batches
            if b["status"] in OCCUPYING_STATUSES
            and reference <= str(b["expires_on"]) <= horizon
        ],
        "expired_unswept": [str(b["code"]) for b in batches if b["expired"]],
        "qc_tests": int(qc["total"]),
        "qc_pass_percent": percent(int(qc["passed"]), int(qc["total"])),
        "salt_kg_used_total": round(sum(float(b["salt_kg_used"]) for b in batches), 2),
        "salt_stock_kg": float(watercare.salt_stock(store)["kg"]),
        "allocations_by_tank": {
            str(r["tank_code"]): round(float(r["litres"]), 2)
            for r in store.all(
                "SELECT tank_code, SUM(volume_litres) AS litres"
                " FROM batch_allocations GROUP BY tank_code"
                " ORDER BY tank_code"
            )
        },
        "recall_outstanding": outstanding,
        "recall_outstanding_count": len(outstanding),
    }
