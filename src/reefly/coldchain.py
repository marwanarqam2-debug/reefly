"""Cold chain: freezer/fridge monitoring for feed and medication.

Frozen feed and refrigerated medication are only as good as the
temperature they were kept at. This module watches the units, the
stock inside them, and what happens when the two disagree:

* A storage unit (freezer, fridge, cold room, ultra-low) has a
  temperature band, a check interval and a calibration due date.
  Readings are attributed and chronological; a unit nobody has
  checked inside its interval surfaces in :func:`due_checks`, and
  an overdue calibration surfaces beside it.
* A reading outside the band opens an excursion (or extends the
  open one, tracking the worst deviation). A small excursion is a
  warning; a deviation over two degrees is critical and quarantines
  every stored item in the unit on the spot.
* Quarantine bites where the stock is used: feed and medication
  stock is a single pool per item, so while any stored quantity of
  it sits quarantined, feeding plans and treatment doses refuse it
  (see :func:`assert_feed_usable` / :func:`assert_medication_usable`).
  A quarantined item is released back to storage by a named keeper
  with a reason, or discarded -- discarding deducts the quantity
  from the feed/medication stock pool in the same transaction.
* An excursion resolves only with a corrective action and a later
  in-range reading proving the unit recovered; acknowledging an
  alarm is recorded but does not resolve it. Resolving an excursion
  does not release quarantined stock -- that decision is per item.
* Decommissioning a unit with stock inside is refused; expired
  stored items and units drifting toward their band edge are
  visible in the report before they become excursions.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_range,
    validate_text,
)

UNIT_KINDS = ("freezer", "fridge", "cold-room", "ultra-low")
UNIT_STATUSES = ("active", "maintenance", "decommissioned")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "decommissioned"),
    "maintenance": ("active", "decommissioned"),
    "decommissioned": (),
}
# Plausible bands per kind, so a typo cannot define a warm freezer.
KIND_BAND_RAILS: dict[str, tuple[float, float]] = {
    "freezer": (-40.0, -5.0),
    "fridge": (-2.0, 12.0),
    "cold-room": (-5.0, 15.0),
    "ultra-low": (-100.0, -40.0),
}
ITEM_KINDS = ("feed", "medication", "other")
ITEM_STATUSES = ("stored", "quarantined", "discarded", "removed")
READING_SOURCES = ("manual", "logger", "alarm")
EXCURSION_STATUSES = ("open", "acknowledged", "resolved")
# Deviation beyond the band that turns a warning into a quarantine.
CRITICAL_DEVIATION_C = 2.0
DEFAULT_CHECK_INTERVAL_DAYS = 1
DEFAULT_CALIBRATION_INTERVAL_DAYS = 180


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


# -- units ------------------------------------------------------------------------


def _unit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "storage unit code")
    row = store.one("SELECT * FROM storage_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"storage unit {code} does not exist", code="storage_unit_not_found"
        )
    return row


def _enrich_unit(store: Store, unit: Row, as_of: str) -> Row:
    latest = store.one(
        "SELECT * FROM temperature_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, read_minutes DESC, id DESC LIMIT 1",
        (unit["code"],),
    )
    unit["last_reading_on"] = latest["read_on"] if latest else None
    unit["last_temp_c"] = latest["temp_c"] if latest else None
    unit["last_reading_in_range"] = (
        bool(
            float(unit["temp_min_c"])
            <= float(latest["temp_c"])
            <= float(unit["temp_max_c"])
        )
        if latest
        else None
    )
    unit["days_since_check"] = (
        days_between(str(latest["read_on"]), as_of) if latest else None
    )
    unit["check_overdue"] = bool(
        unit["status"] == "active"
        and (
            latest is None
            or int(unit["days_since_check"]) > int(unit["check_interval_days"])
        )
    )
    unit["calibration_overdue"] = bool(
        unit["status"] != "decommissioned"
        and unit["calibration_due_on"]
        and str(unit["calibration_due_on"]) < as_of
    )
    counts = require_row(
        store.one(
            "SELECT COALESCE(SUM(status = 'stored'), 0) AS stored_items,"
            " COALESCE(SUM(status = 'quarantined'), 0)"
            "   AS quarantined_items"
            " FROM stored_items WHERE unit_code = ?",
            (unit["code"],),
        ),
        "unit item counts",
    )
    unit.update(counts)
    unit["open_excursions"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM temperature_excursions"
            " WHERE unit_code = ? AND status != 'resolved'",
            (unit["code"],),
        )
        or 0
    )
    return unit


def create_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    temp_min_c: float,
    temp_max_c: float,
    location: str = "",
    check_interval_days: int = DEFAULT_CHECK_INTERVAL_DAYS,
    calibration_interval_days: int = DEFAULT_CALIBRATION_INTERVAL_DAYS,
    commissioned_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "storage unit code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, UNIT_KINDS, "kind")
    temp_min_c = validate_float(temp_min_c, "temp_min_c", minimum=-120, maximum=40)
    temp_max_c = validate_float(temp_max_c, "temp_max_c", minimum=-120, maximum=40)
    validate_range(temp_min_c, temp_max_c, "temperature band")
    rail_low, rail_high = KIND_BAND_RAILS[kind]
    if temp_min_c < rail_low or temp_max_c > rail_high:
        raise ValidationError(
            f"a {kind} band of {temp_min_c}..{temp_max_c}C is outside"
            f" the plausible {rail_low}..{rail_high}C for its kind",
            code="implausible_band",
        )
    location = optional_text(location, "location", max_len=200)
    check_interval_days = validate_int(
        check_interval_days, "check_interval_days", minimum=1, maximum=30
    )
    calibration_interval_days = validate_int(
        calibration_interval_days,
        "calibration_interval_days",
        minimum=7,
        maximum=3650,
    )
    commissioned = date_or_today(commissioned_on, "commissioned_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM storage_units WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"storage unit {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO storage_units (code, name, kind, location,"
            " temp_min_c, temp_max_c, check_interval_days,"
            " calibration_interval_days, calibration_due_on, status,"
            " commissioned_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                location,
                temp_min_c,
                temp_max_c,
                check_interval_days,
                calibration_interval_days,
                add_days(commissioned, calibration_interval_days),
                commissioned,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "storage-unit",
            code,
            f"{kind} {name} band {temp_min_c}..{temp_max_c}C,"
            f" checked every {check_interval_days}d",
        )
    return get_unit(store, code, as_of=commissioned)


def get_unit(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    unit = _enrich_unit(store, _unit_row(store, code), day)
    unit["items"] = list_items(store, unit_code=code, as_of=day)
    unit["excursions"] = list_excursions(store, unit_code=code, as_of=day)
    return unit


def list_units(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, UNIT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, UNIT_KINDS, "kind"))
    sql = "SELECT * FROM storage_units"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_unit(store, row, day) for row in store.all(sql, tuple(params))]


def set_unit_status(
    store: Store, actor: str, code: str, new_status: str, *, reason: str = ""
) -> Row:
    new_status = validate_choice(new_status, UNIT_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        unit = _unit_row(store, code)
        if new_status not in UNIT_TRANSITIONS[str(unit["status"])]:
            raise ConflictError(
                f"storage unit {unit['code']} is {unit['status']}; it"
                f" cannot become {new_status}",
                code="invalid_transition",
            )
        if new_status == "decommissioned":
            held = store.scalar(
                "SELECT COUNT(*) FROM stored_items WHERE unit_code = ?"
                " AND status IN ('stored', 'quarantined')",
                (unit["code"],),
            )
            if held:
                raise ConflictError(
                    f"storage unit {unit['code']} still holds {held}"
                    " item(s); empty it before decommissioning",
                    code="unit_not_empty",
                )
            open_excursions = store.scalar(
                "SELECT COUNT(*) FROM temperature_excursions"
                " WHERE unit_code = ? AND status != 'resolved'",
                (unit["code"],),
            )
            if open_excursions:
                raise ConflictError(
                    f"storage unit {unit['code']} has an unresolved"
                    " excursion; resolve it before decommissioning",
                    code="excursion_open",
                )
        conn.execute(
            "UPDATE storage_units SET status = ?, updated_at = ?" " WHERE code = ?",
            (new_status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "storage-unit",
            str(unit["code"]),
            f"{unit['status']} -> {new_status}" + (f": {reason}" if reason else ""),
        )
    return get_unit(store, code)


def record_calibration(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    calibrated_on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(calibrated_on, "calibrated_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, code)
        keeper = _require_active_keeper(store, keeper_code, "calibrate units")
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"storage unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        due = add_days(day, int(unit["calibration_interval_days"]))
        conn.execute(
            "UPDATE storage_units SET last_calibrated_on = ?,"
            " calibration_due_on = ?, updated_at = ? WHERE code = ?",
            (day, due, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "calibrate",
            "storage-unit",
            str(unit["code"]),
            f"calibrated by {keeper['code']} on {day}, next due {due}"
            + (f": {notes}" if notes else ""),
        )
    return get_unit(store, code, as_of=day)


# -- stored items -----------------------------------------------------------------


def _item_row(store: Store, item_id: int) -> Row:
    item_id = validate_int(item_id, "item_id", minimum=1)
    row = store.one("SELECT * FROM stored_items WHERE id = ?", (item_id,))
    if row is None:
        raise NotFoundError(
            f"stored item {item_id} does not exist", code="stored_item_not_found"
        )
    return row


def _enrich_item(item: Row, as_of: str) -> Row:
    item["expired"] = bool(item["expires_on"] and str(item["expires_on"]) < as_of)
    item["days_to_expiry"] = (
        days_between(as_of, str(item["expires_on"])) if item["expires_on"] else None
    )
    return item


def store_item(
    store: Store,
    actor: str,
    *,
    unit_code: str,
    item_kind: str,
    quantity: float,
    unit_label: str,
    feed_code: str | None = None,
    medication_code: str | None = None,
    label: str = "",
    stored_on: str | None = None,
    expires_on: str | None = None,
    notes: str = "",
) -> Row:
    """Place feed, medication or other stock into a storage unit."""
    item_kind = validate_choice(item_kind, ITEM_KINDS, "item_kind")
    quantity = validate_float(quantity, "quantity", minimum=0.001, maximum=1e9)
    unit_label = validate_text(unit_label, "unit_label", max_len=30)
    label = optional_text(label, "label", max_len=200)
    day = date_or_today(stored_on, "stored_on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    if expires:
        require_not_before(expires, day, "expires_on", "stored_on")
    notes = optional_text(notes, "notes")
    if item_kind == "feed" and not feed_code:
        raise ValidationError("a feed item needs --feed CODE", code="feed_required")
    if item_kind == "medication" and not medication_code:
        raise ValidationError(
            "a medication item needs --medication CODE",
            code="medication_required",
        )
    if item_kind == "other" and not label:
        raise ValidationError(
            "an 'other' item needs a --label saying what it is",
            code="label_required",
        )
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        if unit["status"] != "active":
            raise ConflictError(
                f"storage unit {unit['code']} is {unit['status']};"
                " stock goes into active units",
                code="unit_not_active",
            )
        feed = medication = None
        if feed_code:
            from reefly import feeding

            feed = feeding.get_feed(store, feed_code)
            if quantity > float(feed["stock_grams"]):
                raise ConflictError(
                    f"feed {feed['code']} has {feed['stock_grams']:g}g"
                    f" in stock; cannot store {quantity:g}g of it",
                    code="quantity_exceeded",
                )
            label = label or str(feed["name"])
            expires = expires or (
                str(feed["expires_on"]) if feed["expires_on"] else None
            )
        if medication_code:
            from reefly import health

            medication = health.get_medication(store, medication_code)
            if quantity > float(medication["stock_amount"]):
                raise ConflictError(
                    f"medication {medication['code']} has"
                    f" {medication['stock_amount']:g}{medication['unit']}"
                    f" in stock; cannot store {quantity:g}",
                    code="quantity_exceeded",
                )
            label = label or str(medication["name"])
            expires = expires or (
                str(medication["expires_on"]) if medication["expires_on"] else None
            )
        cursor = conn.execute(
            "INSERT INTO stored_items (unit_code, item_kind, feed_code,"
            " medication_code, label, quantity, unit_label, status,"
            " stored_on, expires_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'stored', ?, ?, ?, ?, ?)",
            (
                unit["code"],
                item_kind,
                feed["code"] if feed else None,
                medication["code"] if medication else None,
                label,
                quantity,
                unit_label,
                day,
                expires,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        item_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "store",
            "storage-unit",
            str(unit["code"]),
            f"{quantity:g}{unit_label} {label} stored on {day}",
        )
    return _enrich_item(_item_row(store, item_id), day)


def list_items(
    store: Store,
    *,
    unit_code: str | None = None,
    status: str | None = None,
    item_kind: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "storage unit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ITEM_STATUSES, "status"))
    if item_kind is not None:
        clauses.append("item_kind = ?")
        params.append(validate_choice(item_kind, ITEM_KINDS, "item_kind"))
    sql = "SELECT * FROM stored_items"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY unit_code, id"
    return [_enrich_item(row, day) for row in store.all(sql, tuple(params))]


def remove_item(store: Store, actor: str, item_id: int, *, reason: str = "") -> Row:
    """Take stock out of a unit for use; quarantined stock stays put."""
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        item = _item_row(store, item_id)
        if item["status"] == "quarantined":
            raise ConflictError(
                "quarantined stock cannot be removed for use; release"
                " or discard it through the excursion decision",
                code="item_quarantined",
            )
        if item["status"] != "stored":
            raise ConflictError(
                f"stored item {item_id} is already {item['status']}",
                code="item_not_stored",
            )
        conn.execute(
            "UPDATE stored_items SET status = 'removed', updated_at = ?"
            " WHERE id = ?",
            (now_iso(), item["id"]),
        )
        store.audit(
            conn,
            actor,
            "remove",
            "storage-unit",
            str(item["unit_code"]),
            f"{item['quantity']:g}{item['unit_label']} {item['label']}"
            " removed" + (f": {reason}" if reason else ""),
        )
    return _enrich_item(_item_row(store, item_id), date_or_today(None, "as_of"))


def decide_quarantined_item(
    store: Store,
    actor: str,
    item_id: int,
    *,
    decision: str,
    keeper_code: str,
    reason: str,
    decided_on: str | None = None,
) -> Row:
    """Release quarantined stock back to storage, or discard it.

    Discarding deducts the quantity from the feed/medication stock
    pool, so the register and the freezer agree afterwards.
    """
    decision = validate_choice(decision, ("release", "discard"), "decision")
    reason = validate_text(reason, "reason", max_len=500)
    day = date_or_today(decided_on, "decided_on")
    with store.mutate(actor) as conn:
        item = _item_row(store, item_id)
        keeper = _require_active_keeper(store, keeper_code, "decide quarantined stock")
        if item["status"] != "quarantined":
            raise ConflictError(
                f"stored item {item_id} is {item['status']}, not" " quarantined",
                code="item_not_quarantined",
            )
        if decision == "release":
            conn.execute(
                "UPDATE stored_items SET status = 'stored',"
                " quarantine_excursion_id = NULL, decision_reason = ?,"
                " decided_by = ?, decided_on = ?, updated_at = ?"
                " WHERE id = ?",
                (reason, keeper["code"], day, now_iso(), item["id"]),
            )
            detail = "released back to storage"
        else:
            deducted = _deduct_stock(conn, item)
            conn.execute(
                "UPDATE stored_items SET status = 'discarded',"
                " decision_reason = ?, decided_by = ?, decided_on = ?,"
                " updated_at = ? WHERE id = ?",
                (reason, keeper["code"], day, now_iso(), item["id"]),
            )
            detail = f"discarded ({deducted:g}{item['unit_label']} written off)"
        store.audit(
            conn,
            actor,
            "quarantine-decision",
            "storage-unit",
            str(item["unit_code"]),
            f"{item['label']} {detail} by {keeper['code']}: {reason}",
        )
    return _enrich_item(_item_row(store, item_id), day)


def _deduct_stock(conn: sqlite3.Connection, item: Row) -> float:
    quantity = float(item["quantity"])
    if item["feed_code"]:
        row = conn.execute(
            "SELECT stock_grams FROM feed_items WHERE code = ?",
            (item["feed_code"],),
        ).fetchone()
        available = float(row[0]) if row else 0.0
        deducted = min(quantity, available)
        conn.execute(
            "UPDATE feed_items SET stock_grams = stock_grams - ?,"
            " updated_at = ? WHERE code = ?",
            (deducted, now_iso(), item["feed_code"]),
        )
        return deducted
    if item["medication_code"]:
        row = conn.execute(
            "SELECT stock_amount FROM medications WHERE code = ?",
            (item["medication_code"],),
        ).fetchone()
        available = float(row[0]) if row else 0.0
        deducted = min(quantity, available)
        conn.execute(
            "UPDATE medications SET stock_amount = stock_amount - ?,"
            " updated_at = ? WHERE code = ?",
            (deducted, now_iso(), item["medication_code"]),
        )
        return deducted
    return quantity


def _quarantined_quantity(
    store: Store, column: str, code: str
) -> tuple[float, list[Row]]:
    rows = store.all(
        f"SELECT * FROM stored_items WHERE {column} = ?"  # noqa: S608
        " AND status = 'quarantined' ORDER BY id",
        (code,),
    )
    return sum(float(row["quantity"]) for row in rows), rows


def assert_feed_usable(store: Store, feed_code: str) -> None:
    """Refuse feeding from a pool with quarantined stored stock."""
    quantity, rows = _quarantined_quantity(store, "feed_code", feed_code)
    if rows:
        units = ", ".join(sorted({str(row["unit_code"]) for row in rows}))
        raise ConflictError(
            f"feed {feed_code} has {quantity:g}g quarantined in"
            f" {units} after a temperature excursion; release or"
            " discard it before feeding from this stock",
            code="feed_quarantined",
        )


def assert_medication_usable(store: Store, medication_code: str) -> None:
    """Refuse dosing from a pool with quarantined stored stock."""
    quantity, rows = _quarantined_quantity(store, "medication_code", medication_code)
    if rows:
        units = ", ".join(sorted({str(row["unit_code"]) for row in rows}))
        raise ConflictError(
            f"medication {medication_code} has {quantity:g} quarantined"
            f" in {units} after a temperature excursion; release or"
            " discard it before dosing from this stock",
            code="medication_quarantined",
        )


# -- readings and excursions --------------------------------------------------------


def _deviation(unit: Row, temp_c: float) -> float:
    if temp_c < float(unit["temp_min_c"]):
        return float(unit["temp_min_c"]) - temp_c
    if temp_c > float(unit["temp_max_c"]):
        return temp_c - float(unit["temp_max_c"])
    return 0.0


def record_reading(
    store: Store,
    actor: str,
    *,
    unit_code: str,
    keeper_code: str,
    temp_c: float,
    read_on: str | None = None,
    read_time: str = "09:00",
    source: str = "manual",
    notes: str = "",
) -> Row:
    """Record a temperature reading; out-of-band opens an excursion."""
    temp_c = validate_float(temp_c, "temp_c", minimum=-120, maximum=60)
    day = date_or_today(read_on, "read_on")
    minutes = parse_time_minutes(read_time, "read_time")
    source = validate_choice(source, READING_SOURCES, "source")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        keeper = _require_active_keeper(store, keeper_code, "take readings")
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"storage unit {unit['code']} is decommissioned",
                code="unit_decommissioned",
            )
        require_not_before(
            day, str(unit["commissioned_on"]), "read_on", "commissioned_on"
        )
        last = store.one(
            "SELECT read_on, read_minutes FROM temperature_readings"
            " WHERE unit_code = ? ORDER BY read_on DESC,"
            " read_minutes DESC, id DESC LIMIT 1",
            (unit["code"],),
        )
        if last and (day, minutes) < (str(last["read_on"]), int(last["read_minutes"])):
            raise ValidationError(
                f"reading at {day} {read_time} is before the latest"
                f" reading {last['read_on']}"
                f" {format_minutes(int(last['read_minutes']))};"
                " readings are chronological",
                code="date_order",
            )
        deviation = _deviation(unit, temp_c)
        in_range = deviation == 0.0
        cursor = conn.execute(
            "INSERT INTO temperature_readings (unit_code, keeper_code,"
            " read_on, read_minutes, temp_c, in_range, source, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit["code"],
                keeper["code"],
                day,
                minutes,
                temp_c,
                1 if in_range else 0,
                source,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        excursion_id: int | None = None
        quarantined = 0
        if not in_range:
            excursion_id, quarantined = _open_or_extend_excursion(
                store, conn, actor, unit, deviation, temp_c, day, minutes
            )
        store.audit(
            conn,
            actor,
            "reading",
            "storage-unit",
            str(unit["code"]),
            f"{temp_c:g}C on {day} {read_time} by {keeper['code']}"
            f" ({source})"
            + (
                " in range"
                if in_range
                else f" OUT OF RANGE by {deviation:g}C"
                f" (excursion #{excursion_id}"
                + (f", {quarantined} item(s) quarantined" if quarantined else "")
                + ")"
            ),
        )
    row = require_row(
        store.one("SELECT * FROM temperature_readings WHERE id = ?", (reading_id,)),
        "temperature reading",
    )
    row["read_time"] = format_minutes(int(row["read_minutes"]))
    row["excursion_id"] = excursion_id
    row["items_quarantined"] = quarantined
    return row


def _open_or_extend_excursion(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    unit: Row,
    deviation: float,
    temp_c: float,
    day: str,
    minutes: int,
) -> tuple[int, int]:
    severity = "critical" if deviation > CRITICAL_DEVIATION_C else "warning"
    existing = store.one(
        "SELECT * FROM temperature_excursions WHERE unit_code = ?"
        " AND status != 'resolved' ORDER BY id DESC LIMIT 1",
        (unit["code"],),
    )
    if existing:
        excursion_id = int(existing["id"])
        worst = max(float(existing["worst_deviation_c"]), deviation)
        new_severity = (
            "critical" if worst > CRITICAL_DEVIATION_C else str(existing["severity"])
        )
        conn.execute(
            "UPDATE temperature_excursions SET worst_deviation_c = ?,"
            " severity = ?, reading_count = reading_count + 1,"
            " last_reading_on = ?, updated_at = ? WHERE id = ?",
            (worst, new_severity, day, now_iso(), excursion_id),
        )
        became_critical = (
            new_severity == "critical" and existing["severity"] != "critical"
        )
    else:
        cursor = conn.execute(
            "INSERT INTO temperature_excursions (unit_code, status,"
            " severity, started_on, started_minutes,"
            " worst_deviation_c, reading_count, last_reading_on,"
            " created_at, updated_at) VALUES (?, 'open', ?, ?, ?, ?, 1,"
            " ?, ?, ?)",
            (
                unit["code"],
                severity,
                day,
                minutes,
                deviation,
                day,
                now_iso(),
                now_iso(),
            ),
        )
        excursion_id = int(cursor.lastrowid or 0)
        became_critical = severity == "critical"
    quarantined = 0
    if became_critical:
        cursor = conn.execute(
            "UPDATE stored_items SET status = 'quarantined',"
            " quarantine_excursion_id = ?, updated_at = ?"
            " WHERE unit_code = ? AND status = 'stored'",
            (excursion_id, now_iso(), unit["code"]),
        )
        quarantined = cursor.rowcount
        if quarantined:
            store.audit(
                conn,
                actor,
                "quarantine",
                "storage-unit",
                str(unit["code"]),
                f"critical excursion #{excursion_id} ({temp_c:g}C,"
                f" {deviation:g}C out of band) quarantined"
                f" {quarantined} stored item(s)",
            )
    return excursion_id, quarantined


def list_readings(store: Store, *, unit_code: str, limit: int = 50) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    _unit_row(store, unit_code)
    rows = store.all(
        "SELECT * FROM temperature_readings WHERE unit_code = ?"
        " ORDER BY read_on DESC, read_minutes DESC, id DESC LIMIT ?",
        (validate_code(unit_code, "storage unit code"), limit),
    )
    for row in rows:
        row["read_time"] = format_minutes(int(row["read_minutes"]))
    return rows


def _excursion_row(store: Store, excursion_id: int) -> Row:
    excursion_id = validate_int(excursion_id, "excursion_id", minimum=1)
    row = store.one(
        "SELECT * FROM temperature_excursions WHERE id = ?", (excursion_id,)
    )
    if row is None:
        raise NotFoundError(
            f"excursion {excursion_id} does not exist",
            code="excursion_not_found",
        )
    return row


def _enrich_excursion(store: Store, excursion: Row, as_of: str) -> Row:
    excursion["started_time"] = format_minutes(int(excursion["started_minutes"]))
    end = excursion["resolved_on"] or as_of
    excursion["duration_days"] = days_between(str(excursion["started_on"]), str(end))
    excursion["quarantined_items"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM stored_items"
            " WHERE quarantine_excursion_id = ?"
            " AND status = 'quarantined'",
            (excursion["id"],),
        )
        or 0
    )
    return excursion


def list_excursions(
    store: Store,
    *,
    unit_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "storage unit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, EXCURSION_STATUSES, "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, ("warning", "critical"), "severity"))
    sql = "SELECT * FROM temperature_excursions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY started_on DESC, id DESC"
    return [_enrich_excursion(store, row, day) for row in store.all(sql, tuple(params))]


def acknowledge_excursion(
    store: Store,
    actor: str,
    excursion_id: int,
    *,
    keeper_code: str,
    acknowledged_on: str | None = None,
) -> Row:
    day = date_or_today(acknowledged_on, "acknowledged_on")
    with store.mutate(actor) as conn:
        excursion = _excursion_row(store, excursion_id)
        keeper = _require_active_keeper(store, keeper_code, "acknowledge excursions")
        if excursion["status"] != "open":
            raise ConflictError(
                f"excursion {excursion_id} is {excursion['status']};"
                " only an open excursion is acknowledged",
                code="excursion_not_open",
            )
        require_not_before(
            day, str(excursion["started_on"]), "acknowledged_on", "started_on"
        )
        conn.execute(
            "UPDATE temperature_excursions SET status = 'acknowledged',"
            " acknowledged_by = ?, acknowledged_on = ?, updated_at = ?"
            " WHERE id = ?",
            (keeper["code"], day, now_iso(), excursion_id),
        )
        store.audit(
            conn,
            actor,
            "acknowledge",
            "storage-unit",
            str(excursion["unit_code"]),
            f"excursion #{excursion_id} acknowledged by" f" {keeper['code']} on {day}",
        )
    return _enrich_excursion(store, _excursion_row(store, excursion_id), day)


def resolve_excursion(
    store: Store,
    actor: str,
    excursion_id: int,
    *,
    keeper_code: str,
    corrective_action: str,
    resolved_on: str | None = None,
) -> Row:
    """Resolve with a corrective action and proof of recovery.

    Proof is an in-range reading taken after the excursion's last
    out-of-range reading; quarantined stock stays quarantined until
    each item is decided separately.
    """
    corrective_action = validate_text(
        corrective_action, "corrective_action", max_len=500
    )
    day = date_or_today(resolved_on, "resolved_on")
    with store.mutate(actor) as conn:
        excursion = _excursion_row(store, excursion_id)
        keeper = _require_active_keeper(store, keeper_code, "resolve excursions")
        if excursion["status"] == "resolved":
            raise ConflictError(
                f"excursion {excursion_id} is already resolved",
                code="excursion_resolved",
            )
        require_not_before(
            day, str(excursion["started_on"]), "resolved_on", "started_on"
        )
        recovery = store.one(
            "SELECT * FROM temperature_readings WHERE unit_code = ?"
            " AND in_range = 1 AND read_on >= ?"
            " AND read_on > ? ORDER BY read_on, read_minutes, id"
            " LIMIT 1",
            (
                excursion["unit_code"],
                excursion["started_on"],
                excursion["last_reading_on"],
            ),
        )
        if recovery is None:
            # Same-day recovery counts when it follows the last bad
            # reading in time; the query above covers later days.
            recovery = store.one(
                "SELECT * FROM temperature_readings WHERE unit_code = ?"
                " AND in_range = 1 AND read_on = ? AND id >"
                " (SELECT MAX(id) FROM temperature_readings"
                "  WHERE unit_code = ? AND in_range = 0)"
                " ORDER BY id LIMIT 1",
                (
                    excursion["unit_code"],
                    excursion["last_reading_on"],
                    excursion["unit_code"],
                ),
            )
        if recovery is None:
            raise ConflictError(
                "no in-range reading after the excursion's last"
                " out-of-range reading; prove the unit recovered"
                " before resolving",
                code="recovery_unproven",
            )
        conn.execute(
            "UPDATE temperature_excursions SET status = 'resolved',"
            " resolved_by = ?, resolved_on = ?,"
            " corrective_action = ?, updated_at = ? WHERE id = ?",
            (keeper["code"], day, corrective_action, now_iso(), excursion_id),
        )
        store.audit(
            conn,
            actor,
            "resolve-excursion",
            "storage-unit",
            str(excursion["unit_code"]),
            f"excursion #{excursion_id} resolved by {keeper['code']}"
            f" on {day}: {corrective_action}",
        )
    return _enrich_excursion(store, _excursion_row(store, excursion_id), day)


# -- reporting ----------------------------------------------------------------------


def due_checks(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Active units overdue a temperature check or calibration."""
    day = date_or_today(as_of, "as_of")
    units = [
        unit
        for unit in list_units(store, as_of=day)
        if unit["check_overdue"] or unit["calibration_overdue"]
    ]
    for unit in units:
        reasons = []
        if unit["check_overdue"]:
            reasons.append(
                "never checked"
                if unit["last_reading_on"] is None
                else f"last checked {unit['days_since_check']}d ago"
                f" (interval {unit['check_interval_days']}d)"
            )
        if unit["calibration_overdue"]:
            reasons.append(f"calibration due {unit['calibration_due_on']}")
        unit["reason"] = "; ".join(reasons)
    units.sort(key=lambda u: str(u["code"]))
    return units


def coldchain_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    since = add_days(day, -days)
    units = list_units(store, as_of=day)
    readings = store.all(
        "SELECT * FROM temperature_readings WHERE read_on BETWEEN ? AND ?",
        (since, day),
    )
    in_range = sum(1 for row in readings if row["in_range"])
    excursions = store.all(
        "SELECT * FROM temperature_excursions" " WHERE started_on BETWEEN ? AND ?",
        (since, day),
    )
    items = list_items(store, as_of=day)
    by_unit: list[Row] = []
    for unit in units:
        unit_readings = [row for row in readings if row["unit_code"] == unit["code"]]
        temps = [float(row["temp_c"]) for row in unit_readings]
        by_unit.append(
            {
                "unit_code": unit["code"],
                "kind": unit["kind"],
                "status": unit["status"],
                "readings": len(unit_readings),
                "in_range_percent": (
                    percent(
                        sum(1 for row in unit_readings if row["in_range"]),
                        len(unit_readings),
                    )
                    if unit_readings
                    else None
                ),
                "mean_temp_c": round(sum(temps) / len(temps), 2) if temps else None,
                "min_temp_c": min(temps) if temps else None,
                "max_temp_c": max(temps) if temps else None,
                "stored_items": unit["stored_items"],
                "quarantined_items": unit["quarantined_items"],
                "check_overdue": unit["check_overdue"],
                "calibration_overdue": unit["calibration_overdue"],
            }
        )
    return {
        "as_of": day,
        "days": days,
        "units": len(units),
        "readings": len(readings),
        "in_range_percent": percent(in_range, len(readings)) if readings else None,
        "excursions": len(excursions),
        "excursions_open": sum(1 for row in excursions if row["status"] != "resolved"),
        "excursions_critical": sum(
            1 for row in excursions if row["severity"] == "critical"
        ),
        "quarantined_items": sum(
            1 for item in items if item["status"] == "quarantined"
        ),
        "expired_stored_items": sum(
            1
            for item in items
            if item["status"] in ("stored", "quarantined") and item["expired"]
        ),
        "checks_due": len(due_checks(store, as_of=day)),
        "by_unit": by_unit,
    }
