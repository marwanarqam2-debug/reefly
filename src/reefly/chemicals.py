"""Chemicals: hazardous inventory, segregation, dispensing and spills.

An aquarium stores acids, alkalis, oxidisers (hypochlorite), solvents
and treatments next to life-support plant, so chemicals are tracked as
containers in storage areas with rules, not as a shopping list:

* Every chemical carries a hazard class, signal word, PPE note, an
  SDS reference with a review interval, an optional maximum storage
  temperature and a reorder level. A chemical cannot retire while
  containers of it are still on site.
* Storage areas declare ventilation, bunding and maximum temperature.
  Receiving or transferring a container checks segregation against
  what already lives in the area (acids away from alkalis and
  oxidisers, oxidisers away from flammables), facility requirements
  (flammables need ventilation, corrosives and toxics need bunding)
  and temperature limits, inside the same transaction.
* Dispensing is attributed to a keeper, optionally against the tank
  or equipment the chemical is for; expired or quarantined stock
  cannot be dispensed, and a container cannot give more than it
  holds or take back more than it was received with.
* A spill is not a note: it decrements the container, quarantines
  what is left, and raises a chemical-spill safety incident (always
  regulator-reportable) linked from the movement. Disposal needs a
  method, and only general-class chemicals may go to drain.
* Physical counts reconcile against the book quantity; a variance
  over ten percent needs a written reason. The due list surfaces
  overdue SDS reviews, expiring and expired containers, quarantined
  stock and chemicals under their reorder level.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers, safety
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

HAZARD_CLASSES = (
    "corrosive-acid",
    "corrosive-alkali",
    "oxidiser",
    "flammable",
    "toxic",
    "environmental",
    "general",
)
# Hazard classes that must never share a storage area.
INCOMPATIBLE: tuple[tuple[str, str], ...] = (
    ("corrosive-acid", "corrosive-alkali"),
    ("corrosive-acid", "oxidiser"),
    ("oxidiser", "flammable"),
    ("corrosive-acid", "flammable"),
)
SIGNAL_WORDS = ("danger", "warning", "none")
UNITS = ("litre", "kg")
CONTAINER_STATUSES = ("in-stock", "in-use", "empty", "quarantined", "disposed")
MOVEMENT_KINDS = ("dispense", "return", "transfer", "dispose", "spill", "count")
DISPOSAL_METHODS = ("licensed-waste", "neutralised", "diluted-drain")
# Classes that require a bunded area / a ventilated area.
BUND_REQUIRED = ("corrosive-acid", "corrosive-alkali", "toxic", "oxidiser")
VENTILATION_REQUIRED = ("flammable", "toxic")
COUNT_VARIANCE_REASON_PERCENT = 10.0
EXPIRY_WARNING_DAYS = 30


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def incompatible(first: str, second: str) -> bool:
    return (first, second) in INCOMPATIBLE or (second, first) in INCOMPATIBLE


# -- chemicals ----------------------------------------------------------------------


def _chemical_row(store: Store, code: str) -> Row:
    code = validate_code(code, "chemical code")
    row = store.one("SELECT * FROM chemicals WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"chemical {code} does not exist", code="chemical_not_found"
        )
    return row


def _enrich_chemical(store: Store, chemical: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS containers,"
            " COALESCE(SUM(quantity), 0) AS on_hand"
            " FROM chemical_containers WHERE chemical_code = ?"
            " AND status IN ('in-stock', 'in-use', 'quarantined')",
            (chemical["code"],),
        ),
        "chemical totals",
    )
    chemical["containers_on_site"] = int(totals["containers"] or 0)
    chemical["on_hand"] = round(float(totals["on_hand"] or 0), 3)
    chemical["below_reorder"] = bool(
        chemical["status"] == "active"
        and float(chemical["reorder_level"]) > 0
        and chemical["on_hand"] < float(chemical["reorder_level"])
    )
    if chemical["sds_reviewed_on"]:
        chemical["sds_review_due_on"] = add_days(
            str(chemical["sds_reviewed_on"]),
            int(chemical["sds_review_interval_days"]),
        )
    else:
        chemical["sds_review_due_on"] = None
    chemical["sds_overdue"] = bool(
        chemical["status"] == "active"
        and (
            chemical["sds_review_due_on"] is None
            or chemical["sds_review_due_on"] < as_of
        )
    )
    return chemical


def create_chemical(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    hazard_class: str,
    unit: str,
    signal_word: str = "warning",
    ppe: str = "",
    sds_reference: str = "",
    sds_reviewed_on: str | None = None,
    sds_review_interval_days: int = 365,
    max_storage_temp_c: float | None = None,
    reorder_level: float = 0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "chemical code")
    name = validate_text(name, "name")
    hazard_class = validate_choice(hazard_class, HAZARD_CLASSES, "hazard_class")
    unit = validate_choice(unit, UNITS, "unit")
    signal_word = validate_choice(signal_word, SIGNAL_WORDS, "signal_word")
    if hazard_class in ("corrosive-acid", "corrosive-alkali", "toxic") and (
        signal_word == "none"
    ):
        raise ValidationError(
            f"a {hazard_class} chemical cannot carry signal word 'none'",
            code="signal_word_required",
        )
    ppe = optional_text(ppe, "ppe", max_len=300)
    sds_reference = optional_text(sds_reference, "sds_reference", max_len=200)
    sds_reviewed = (
        parse_date(sds_reviewed_on, "sds_reviewed_on") if sds_reviewed_on else None
    )
    sds_review_interval_days = validate_int(
        sds_review_interval_days,
        "sds_review_interval_days",
        minimum=30,
        maximum=1825,
    )
    if max_storage_temp_c is not None:
        max_storage_temp_c = validate_float(
            max_storage_temp_c, "max_storage_temp_c", minimum=-50, maximum=80
        )
    reorder_level = validate_float(
        reorder_level, "reorder_level", minimum=0, maximum=100000
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM chemicals WHERE code = ?", (code,)):
        raise ConflictError(f"chemical {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO chemicals (code, name, hazard_class, signal_word,"
            " unit, ppe, sds_reference, sds_reviewed_on,"
            " sds_review_interval_days, max_storage_temp_c, reorder_level,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                hazard_class,
                signal_word,
                unit,
                ppe,
                sds_reference,
                sds_reviewed,
                sds_review_interval_days,
                max_storage_temp_c,
                reorder_level,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "chemical.create", "chemical", code, hazard_class)
    return get_chemical(store, code)


def get_chemical(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_chemical(store, _chemical_row(store, code), day)


def list_chemicals(
    store: Store,
    *,
    hazard_class: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if hazard_class is not None:
        clauses.append("hazard_class = ?")
        params.append(validate_choice(hazard_class, HAZARD_CLASSES, "hazard_class"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM chemicals"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY hazard_class, code"
    return [_enrich_chemical(store, row, day) for row in store.all(sql, tuple(params))]


def record_sds_review(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    reviewed_on: str | None = None,
    sds_reference: str = "",
) -> Row:
    chemical = _chemical_row(store, code)
    keeper = _require_active_keeper(store, keeper_code, "review SDS documents")
    day = date_or_today(reviewed_on, "reviewed_on")
    if chemical["sds_reviewed_on"]:
        require_not_before(
            day,
            str(chemical["sds_reviewed_on"]),
            "reviewed_on",
            "sds_reviewed_on",
        )
    sds_reference = optional_text(sds_reference, "sds_reference", max_len=200)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemicals SET sds_reviewed_on = ?,"
            " sds_reference = CASE WHEN ? != '' THEN ?"
            " ELSE sds_reference END, updated_at = ? WHERE code = ?",
            (day, sds_reference, sds_reference, now_iso(), chemical["code"]),
        )
        store.audit(
            conn,
            actor,
            "chemical.sds_review",
            "chemical",
            str(chemical["code"]),
            f"by {keeper['code']} on {day}",
        )
    return get_chemical(store, str(chemical["code"]), as_of=day)


def retire_chemical(store: Store, actor: str, code: str, *, reason: str) -> Row:
    chemical = _chemical_row(store, code)
    if chemical["status"] == "retired":
        raise ConflictError(
            f"chemical {chemical['code']} is already retired",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    on_site = int(
        store.scalar(
            "SELECT COUNT(*) FROM chemical_containers"
            " WHERE chemical_code = ?"
            " AND status IN ('in-stock', 'in-use', 'quarantined')",
            (chemical["code"],),
        )
        or 0
    )
    if on_site:
        raise ConflictError(
            f"{on_site} container(s) of {chemical['code']} are still on"
            " site; dispose or empty them before retiring",
            code="containers_on_site",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemicals SET status = 'retired', updated_at = ?" " WHERE code = ?",
            (now_iso(), chemical["code"]),
        )
        store.audit(
            conn,
            actor,
            "chemical.retire",
            "chemical",
            str(chemical["code"]),
            reason,
        )
    return get_chemical(store, str(chemical["code"]))


# -- storage areas --------------------------------------------------------------------


def _area_row(store: Store, code: str) -> Row:
    code = validate_code(code, "storage area code")
    row = store.one("SELECT * FROM chemical_storage_areas WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"storage area {code} does not exist",
            code="storage_area_not_found",
        )
    return row


def _enrich_area(store: Store, area: Row) -> Row:
    area["ventilated"] = bool(area["ventilated"])
    area["bunded"] = bool(area["bunded"])
    area["containers"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM chemical_containers WHERE area_code = ?"
            " AND status IN ('in-stock', 'in-use', 'quarantined')",
            (area["code"],),
        )
        or 0
    )
    area["hazard_classes"] = [
        row["hazard_class"]
        for row in store.all(
            "SELECT DISTINCT c.hazard_class FROM chemical_containers cc"
            " JOIN chemicals c ON c.code = cc.chemical_code"
            " WHERE cc.area_code = ?"
            " AND cc.status IN ('in-stock', 'in-use', 'quarantined')"
            " ORDER BY c.hazard_class",
            (area["code"],),
        )
    ]
    return area


def create_area(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    location: str = "",
    ventilated: bool = False,
    bunded: bool = False,
    max_temp_c: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "storage area code")
    name = validate_text(name, "name")
    location = optional_text(location, "location", max_len=200)
    if max_temp_c is not None:
        max_temp_c = validate_float(max_temp_c, "max_temp_c", minimum=-50, maximum=80)
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM chemical_storage_areas WHERE code = ?", (code,)):
        raise ConflictError(
            f"storage area {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO chemical_storage_areas (code, name, location,"
            " ventilated, bunded, max_temp_c, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                location,
                1 if ventilated else 0,
                1 if bunded else 0,
                max_temp_c,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "chemical_area.create", "chemical_area", code)
    return get_area(store, code)


def get_area(store: Store, code: str) -> Row:
    return _enrich_area(store, _area_row(store, code))


def list_areas(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT * FROM chemical_storage_areas"
    params: tuple[object, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (validate_choice(status, ("active", "closed"), "status"),)
    sql += " ORDER BY code"
    return [_enrich_area(store, row) for row in store.all(sql, params)]


def close_area(store: Store, actor: str, code: str, *, reason: str) -> Row:
    area = _area_row(store, code)
    if area["status"] == "closed":
        raise ConflictError(
            f"storage area {area['code']} is already closed",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    present = int(
        store.scalar(
            "SELECT COUNT(*) FROM chemical_containers WHERE area_code = ?"
            " AND status IN ('in-stock', 'in-use', 'quarantined')",
            (area["code"],),
        )
        or 0
    )
    if present:
        raise ConflictError(
            f"storage area {area['code']} still holds {present}" " container(s)",
            code="area_not_empty",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_storage_areas SET status = 'closed',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), area["code"]),
        )
        store.audit(
            conn,
            actor,
            "chemical_area.close",
            "chemical_area",
            str(area["code"]),
            reason,
        )
    return get_area(store, str(area["code"]))


def _check_placement(
    store: Store, chemical: Row, area: Row, *, exclude_container: int | None
) -> None:
    """Segregation, facility and temperature rules for one container."""
    if area["status"] != "active":
        raise ConflictError(
            f"storage area {area['code']} is closed", code="area_closed"
        )
    hazard = str(chemical["hazard_class"])
    if hazard in BUND_REQUIRED and not area["bunded"]:
        raise ConflictError(
            f"{hazard} chemicals need a bunded area; {area['code']} is" " not bunded",
            code="bund_required",
        )
    if hazard in VENTILATION_REQUIRED and not area["ventilated"]:
        raise ConflictError(
            f"{hazard} chemicals need a ventilated area;"
            f" {area['code']} is not ventilated",
            code="ventilation_required",
        )
    if (
        chemical["max_storage_temp_c"] is not None
        and area["max_temp_c"] is not None
        and float(area["max_temp_c"]) > float(chemical["max_storage_temp_c"])
    ):
        raise ConflictError(
            f"{chemical['code']} must stay at or below"
            f" {float(chemical['max_storage_temp_c']):g} C but area"
            f" {area['code']} reaches {float(area['max_temp_c']):g} C",
            code="storage_too_warm",
        )
    present = store.all(
        "SELECT DISTINCT c.hazard_class, c.code FROM chemical_containers cc"
        " JOIN chemicals c ON c.code = cc.chemical_code"
        " WHERE cc.area_code = ?"
        " AND cc.status IN ('in-stock', 'in-use', 'quarantined')"
        " AND cc.id != ?",
        (area["code"], exclude_container or -1),
    )
    for other in present:
        if incompatible(hazard, str(other["hazard_class"])):
            raise ConflictError(
                f"{hazard} must be segregated from"
                f" {other['hazard_class']} ({other['code']} is already"
                f" in {area['code']})",
                code="segregation_violation",
            )


# -- containers -----------------------------------------------------------------------


def _container_row(store: Store, container_id: int) -> Row:
    row = store.one(
        "SELECT cc.*, c.name AS chemical_name, c.hazard_class, c.unit"
        " FROM chemical_containers cc"
        " JOIN chemicals c ON c.code = cc.chemical_code WHERE cc.id = ?",
        (validate_int(container_id, "container_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"chemical container {container_id} does not exist",
            code="container_not_found",
        )
    return row


def _enrich_container(row: Row, as_of: str) -> Row:
    row["expired"] = bool(
        row["expires_on"]
        and str(row["expires_on"]) < as_of
        and row["status"] in ("in-stock", "in-use", "quarantined")
    )
    row["expires_in_days"] = (
        days_between(as_of, str(row["expires_on"])) if row["expires_on"] else None
    )
    row["percent_remaining"] = percent(
        float(row["quantity"]), float(row["initial_quantity"])
    )
    return row


def receive_container(
    store: Store,
    actor: str,
    *,
    chemical_code: str,
    area_code: str,
    quantity: float,
    received_on: str | None = None,
    expires_on: str | None = None,
    label: str = "",
    supplier: str = "",
    cost_cents: int | None = None,
    notes: str = "",
) -> Row:
    chemical = _chemical_row(store, chemical_code)
    if chemical["status"] != "active":
        raise ConflictError(
            f"chemical {chemical['code']} is retired",
            code="chemical_retired",
        )
    area = _area_row(store, area_code)
    quantity = validate_float(quantity, "quantity", minimum=0.001, maximum=100000)
    received = date_or_today(received_on, "received_on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    if expires is not None and expires <= received:
        raise ValidationError(
            "expires_on must be after received_on; expired stock is not" " received",
            code="date_order",
        )
    label = optional_text(label, "label", max_len=100)
    supplier = optional_text(supplier, "supplier", max_len=100)
    if cost_cents is not None:
        cost_cents = validate_int(cost_cents, "cost_cents", minimum=0)
    notes = optional_text(notes, "notes")
    _check_placement(store, chemical, area, exclude_container=None)
    with store.mutate(actor) as conn:
        # Re-check inside the write transaction: another writer may
        # have placed an incompatible container since the read above.
        _check_placement(store, chemical, area, exclude_container=None)
        cursor = conn.execute(
            "INSERT INTO chemical_containers (chemical_code, area_code,"
            " label, initial_quantity, quantity, received_on, expires_on,"
            " supplier, cost_cents, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                chemical["code"],
                area["code"],
                label,
                quantity,
                quantity,
                received,
                expires,
                supplier,
                cost_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        container_id = int(require_row(cursor.lastrowid, "container id"))
        store.audit(
            conn,
            actor,
            "chemical_container.receive",
            "chemical",
            str(chemical["code"]),
            f"container {container_id}: {quantity:g} {chemical['unit']}"
            f" into {area['code']}",
        )
    return get_container(store, container_id, as_of=received)


def get_container(store: Store, container_id: int, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_container(_container_row(store, container_id), day)


def list_containers(
    store: Store,
    *,
    chemical_code: str | None = None,
    area_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if chemical_code is not None:
        chemical = _chemical_row(store, chemical_code)
        clauses.append("cc.chemical_code = ?")
        params.append(chemical["code"])
    if area_code is not None:
        area = _area_row(store, area_code)
        clauses.append("cc.area_code = ?")
        params.append(area["code"])
    if status is not None:
        clauses.append("cc.status = ?")
        params.append(validate_choice(status, CONTAINER_STATUSES, "status"))
    sql = (
        "SELECT cc.*, c.name AS chemical_name, c.hazard_class, c.unit"
        " FROM chemical_containers cc"
        " JOIN chemicals c ON c.code = cc.chemical_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY cc.chemical_code, cc.id"
    return [_enrich_container(row, day) for row in store.all(sql, tuple(params))]


def _movement(
    conn: sqlite3.Connection,
    *,
    container_id: int,
    kind: str,
    quantity: float,
    keeper_code: str,
    moved_on: str,
    tank_code: str | None = None,
    equipment_code: str | None = None,
    to_area_code: str | None = None,
    incident_id: int | None = None,
    method: str = "",
    variance: float | None = None,
    reason: str = "",
    notes: str = "",
) -> int:
    cursor = conn.execute(
        "INSERT INTO chemical_movements (container_id, kind, quantity,"
        " keeper_code, moved_on, tank_code, equipment_code, to_area_code,"
        " incident_id, method, variance, reason, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            container_id,
            kind,
            quantity,
            keeper_code,
            moved_on,
            tank_code,
            equipment_code,
            to_area_code,
            incident_id,
            method,
            variance,
            reason,
            notes,
            now_iso(),
        ),
    )
    return int(require_row(cursor.lastrowid, "movement id"))


def _usable_container(store: Store, container_id: int, day: str) -> Row:
    container = _container_row(store, container_id)
    if container["status"] == "quarantined":
        raise ConflictError(
            f"container {container_id} is quarantined and cannot be used"
            " until cleared",
            code="container_quarantined",
        )
    if container["status"] not in ("in-stock", "in-use"):
        raise ConflictError(
            f"container {container_id} is {container['status']}",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    return container


def dispense(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    quantity: float,
    moved_on: str | None = None,
    tank_code: str | None = None,
    equipment_code: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _usable_container(store, container_id, day)
    keeper = _require_active_keeper(store, keeper_code, "dispense chemicals")
    quantity = validate_float(quantity, "quantity", minimum=0.001, maximum=100000)
    if container["expires_on"] and str(container["expires_on"]) < day:
        raise ConflictError(
            f"container {container_id} expired on"
            f" {container['expires_on']} and cannot be dispensed",
            code="container_expired",
        )
    if quantity > float(container["quantity"]):
        raise ConflictError(
            f"container {container_id} holds"
            f" {float(container['quantity']):g} {container['unit']},"
            f" cannot dispense {quantity:g}",
            code="insufficient_quantity",
        )
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    equipment_row: Row | None = None
    if equipment_code is not None:
        equipment_row = store.one(
            "SELECT code FROM equipment WHERE code = ?",
            (validate_code(equipment_code, "equipment code"),),
        )
        if equipment_row is None:
            raise NotFoundError(
                f"equipment {equipment_code} does not exist",
                code="equipment_not_found",
            )
    notes = optional_text(notes, "notes")
    remaining = round(float(container["quantity"]) - quantity, 3)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET quantity = ?,"
            " status = ?, opened_on = COALESCE(opened_on, ?),"
            " updated_at = ? WHERE id = ?",
            (
                remaining,
                "empty" if remaining == 0 else "in-use",
                day,
                now_iso(),
                container_id,
            ),
        )
        _movement(
            conn,
            container_id=container_id,
            kind="dispense",
            quantity=quantity,
            keeper_code=str(keeper["code"]),
            moved_on=day,
            tank_code=str(tank["code"]) if tank else None,
            equipment_code=(str(equipment_row["code"]) if equipment_row else None),
            notes=notes,
        )
        store.audit(
            conn,
            actor,
            "chemical.dispense",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id}: {quantity:g} {container['unit']}"
            f" to {keeper['code']}",
        )
    return get_container(store, container_id, as_of=day)


def return_to_container(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    quantity: float,
    moved_on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _container_row(store, container_id)
    if container["status"] not in ("in-stock", "in-use"):
        raise ConflictError(
            f"container {container_id} is {container['status']} and"
            " cannot take returns",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    keeper = _require_active_keeper(store, keeper_code, "return chemicals")
    quantity = validate_float(quantity, "quantity", minimum=0.001, maximum=100000)
    new_quantity = round(float(container["quantity"]) + quantity, 3)
    if new_quantity > float(container["initial_quantity"]):
        raise ConflictError(
            f"returning {quantity:g} would take container"
            f" {container_id} to {new_quantity:g}, above the"
            f" {float(container['initial_quantity']):g} it was received"
            " with; decanted stock does not go back",
            code="over_return",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET quantity = ?, status = 'in-use',"
            " updated_at = ? WHERE id = ?",
            (new_quantity, now_iso(), container_id),
        )
        _movement(
            conn,
            container_id=container_id,
            kind="return",
            quantity=quantity,
            keeper_code=str(keeper["code"]),
            moved_on=day,
            notes=notes,
        )
        store.audit(
            conn,
            actor,
            "chemical.return",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id}: {quantity:g} returned",
        )
    return get_container(store, container_id, as_of=day)


def transfer_container(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    to_area_code: str,
    moved_on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _container_row(store, container_id)
    if container["status"] not in ("in-stock", "in-use", "quarantined"):
        raise ConflictError(
            f"container {container_id} is {container['status']}",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    keeper = _require_active_keeper(store, keeper_code, "move chemicals")
    area = _area_row(store, to_area_code)
    if area["code"] == container["area_code"]:
        raise ConflictError(
            f"container {container_id} is already in {area['code']}",
            code="already_there",
        )
    chemical = _chemical_row(store, str(container["chemical_code"]))
    _check_placement(store, chemical, area, exclude_container=container_id)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        _check_placement(store, chemical, area, exclude_container=container_id)
        conn.execute(
            "UPDATE chemical_containers SET area_code = ?, updated_at = ?"
            " WHERE id = ?",
            (area["code"], now_iso(), container_id),
        )
        _movement(
            conn,
            container_id=container_id,
            kind="transfer",
            quantity=float(container["quantity"]),
            keeper_code=str(keeper["code"]),
            moved_on=day,
            to_area_code=str(area["code"]),
            notes=notes,
        )
        store.audit(
            conn,
            actor,
            "chemical.transfer",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id}: {container['area_code']} ->" f" {area['code']}",
        )
    return get_container(store, container_id, as_of=day)


def dispose_container(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    method: str,
    moved_on: str | None = None,
    reason: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _container_row(store, container_id)
    if container["status"] in ("empty", "disposed"):
        raise ConflictError(
            f"container {container_id} is already {container['status']}",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    keeper = _require_active_keeper(store, keeper_code, "dispose of chemicals")
    method = validate_choice(method, DISPOSAL_METHODS, "method")
    if method == "diluted-drain" and container["hazard_class"] != "general":
        raise ConflictError(
            f"{container['hazard_class']} chemicals may not go to drain;"
            " use licensed waste or neutralise first",
            code="drain_forbidden",
        )
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET quantity = 0,"
            " status = 'disposed', updated_at = ? WHERE id = ?",
            (now_iso(), container_id),
        )
        _movement(
            conn,
            container_id=container_id,
            kind="dispose",
            quantity=float(container["quantity"]),
            keeper_code=str(keeper["code"]),
            moved_on=day,
            method=method,
            reason=reason,
        )
        store.audit(
            conn,
            actor,
            "chemical.dispose",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id} via {method}",
        )
    return get_container(store, container_id, as_of=day)


def _spill_severity(container: Row, quantity: float) -> str:
    hazard = str(container["hazard_class"])
    if hazard in ("toxic", "corrosive-acid", "corrosive-alkali"):
        if quantity >= 5:
            return "critical"
        if quantity >= 1:
            return "high"
        return "medium"
    if quantity >= 20:
        return "high"
    if quantity >= 5:
        return "medium"
    return "low"


def record_spill(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    quantity: float,
    moved_on: str | None = None,
    description: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _container_row(store, container_id)
    if container["status"] in ("empty", "disposed"):
        raise ConflictError(
            f"container {container_id} is {container['status']}",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    keeper = _require_active_keeper(store, keeper_code, "report spills")
    quantity = validate_float(quantity, "quantity", minimum=0.001, maximum=100000)
    if quantity > float(container["quantity"]):
        raise ConflictError(
            f"cannot spill {quantity:g} from container {container_id}"
            f" holding {float(container['quantity']):g}",
            code="insufficient_quantity",
        )
    description = optional_text(description, "description", max_len=1000)
    remaining = round(float(container["quantity"]) - quantity, 3)
    incident = safety.report_incident(
        store,
        actor,
        kind="chemical-spill",
        severity=_spill_severity(container, quantity),
        title=(
            f"Spill of {container['chemical_name']}" f" ({container['chemical_code']})"
        ),
        description=description
        or f"{quantity:g} {container['unit']} spilled from container"
        f" {container_id} in {container['area_code']}, reported by"
        f" {keeper['code']}",
        occurred_on=day,
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET quantity = ?, status = ?,"
            " updated_at = ? WHERE id = ?",
            (
                remaining,
                "empty" if remaining == 0 else "quarantined",
                now_iso(),
                container_id,
            ),
        )
        movement_id = _movement(
            conn,
            container_id=container_id,
            kind="spill",
            quantity=quantity,
            keeper_code=str(keeper["code"]),
            moved_on=day,
            incident_id=int(incident["id"]),
            notes=description,
        )
        store.audit(
            conn,
            actor,
            "chemical.spill",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id}: {quantity:g} spilled,"
            f" incident {incident['id']}",
        )
    result = get_container(store, container_id, as_of=day)
    result["incident_id"] = int(incident["id"])
    result["movement_id"] = movement_id
    return result


def clear_quarantine(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    reason: str,
) -> Row:
    container = _container_row(store, container_id)
    if container["status"] != "quarantined":
        raise ConflictError(
            f"container {container_id} is {container['status']}, not" " quarantined",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "clear quarantine")
    reason = validate_text(reason, "reason", max_len=500)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET status = 'in-use',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), container_id),
        )
        store.audit(
            conn,
            actor,
            "chemical.clear_quarantine",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id} cleared by {keeper['code']}:" f" {reason}",
        )
    return get_container(store, container_id)


def count_container(
    store: Store,
    actor: str,
    container_id: int,
    *,
    keeper_code: str,
    counted_quantity: float,
    moved_on: str | None = None,
    reason: str = "",
) -> Row:
    day = date_or_today(moved_on, "moved_on")
    container = _container_row(store, container_id)
    if container["status"] in ("empty", "disposed"):
        raise ConflictError(
            f"container {container_id} is {container['status']}",
            code="container_not_usable",
        )
    require_not_before(day, str(container["received_on"]), "moved_on", "received_on")
    keeper = _require_active_keeper(store, keeper_code, "count chemicals")
    counted_quantity = validate_float(
        counted_quantity, "counted_quantity", minimum=0, maximum=100000
    )
    if counted_quantity > float(container["initial_quantity"]):
        raise ConflictError(
            f"counted {counted_quantity:g} exceeds the"
            f" {float(container['initial_quantity']):g} container"
            f" {container_id} was received with",
            code="over_count",
        )
    book = float(container["quantity"])
    variance = round(counted_quantity - book, 3)
    reason = optional_text(reason, "reason", max_len=500)
    if (
        book > 0
        and abs(variance) / book * 100 > COUNT_VARIANCE_REASON_PERCENT
        and not reason
    ):
        raise ValidationError(
            f"variance of {variance:g} on a book quantity of {book:g}"
            " is over ten percent and needs a written reason",
            code="reason_required",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE chemical_containers SET quantity = ?, status = ?,"
            " updated_at = ? WHERE id = ?",
            (
                counted_quantity,
                "empty" if counted_quantity == 0 else container["status"],
                now_iso(),
                container_id,
            ),
        )
        _movement(
            conn,
            container_id=container_id,
            kind="count",
            quantity=counted_quantity,
            keeper_code=str(keeper["code"]),
            moved_on=day,
            variance=variance,
            reason=reason,
        )
        store.audit(
            conn,
            actor,
            "chemical.count",
            "chemical",
            str(container["chemical_code"]),
            f"container {container_id}: book {book:g} counted"
            f" {counted_quantity:g} variance {variance:g}",
        )
    result = get_container(store, container_id, as_of=day)
    result["variance"] = variance
    return result


def list_movements(
    store: Store,
    *,
    container_id: int | None = None,
    chemical_code: str | None = None,
    kind: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=500)
    clauses: list[str] = []
    params: list[object] = []
    if container_id is not None:
        _container_row(store, container_id)
        clauses.append("m.container_id = ?")
        params.append(container_id)
    if chemical_code is not None:
        chemical = _chemical_row(store, chemical_code)
        clauses.append("cc.chemical_code = ?")
        params.append(chemical["code"])
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(validate_choice(kind, MOVEMENT_KINDS, "kind"))
    sql = (
        "SELECT m.*, cc.chemical_code FROM chemical_movements m"
        " JOIN chemical_containers cc ON cc.id = m.container_id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY m.moved_on DESC, m.id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- due list and report


def due_chemicals(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []
    for chemical in list_chemicals(store, status="active", as_of=day):
        reasons = []
        if chemical["sds_overdue"]:
            reasons.append(
                "SDS review overdue"
                + (
                    f" since {chemical['sds_review_due_on']}"
                    if chemical["sds_review_due_on"]
                    else " (never reviewed)"
                )
            )
        if chemical["below_reorder"]:
            reasons.append(
                f"on hand {chemical['on_hand']:g} {chemical['unit']}"
                f" below reorder level"
                f" {float(chemical['reorder_level']):g}"
            )
        if reasons:
            rows.append(
                {
                    "code": chemical["code"],
                    "kind": "chemical",
                    "hazard_class": chemical["hazard_class"],
                    "reason": "; ".join(reasons),
                }
            )
    for container in list_containers(store, as_of=day):
        if container["status"] not in ("in-stock", "in-use", "quarantined"):
            continue
        reasons = []
        if container["expired"]:
            reasons.append(f"expired on {container['expires_on']}")
        elif (
            container["expires_in_days"] is not None
            and container["expires_in_days"] <= EXPIRY_WARNING_DAYS
        ):
            reasons.append(
                f"expires in {container['expires_in_days']} day(s) on"
                f" {container['expires_on']}"
            )
        if container["status"] == "quarantined":
            reasons.append("quarantined after a spill")
        if reasons:
            rows.append(
                {
                    "code": f"container-{container['id']}",
                    "kind": "container",
                    "hazard_class": container["hazard_class"],
                    "reason": (
                        f"{container['chemical_code']} in"
                        f" {container['area_code']}: " + "; ".join(reasons)
                    ),
                }
            )
    return rows


def chemical_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    since = add_days(day, -days + 1)
    by_hazard = store.all(
        "SELECT c.hazard_class, c.unit, COUNT(cc.id) AS containers,"
        " COALESCE(SUM(cc.quantity), 0) AS on_hand"
        " FROM chemicals c"
        " LEFT JOIN chemical_containers cc"
        "   ON cc.chemical_code = c.code"
        "  AND cc.status IN ('in-stock', 'in-use', 'quarantined')"
        " WHERE c.status = 'active'"
        " GROUP BY c.hazard_class, c.unit"
        " ORDER BY c.hazard_class, c.unit"
    )
    movements = store.all(
        "SELECT kind, COUNT(*) AS movements,"
        " COALESCE(SUM(quantity), 0) AS quantity"
        " FROM chemical_movements WHERE moved_on BETWEEN ? AND ?"
        " GROUP BY kind ORDER BY kind",
        (since, day),
    )
    return {
        "as_of": day,
        "days": days,
        "since": since,
        "chemicals": int(
            store.scalar("SELECT COUNT(*) FROM chemicals WHERE status = 'active'") or 0
        ),
        "containers_on_site": int(
            store.scalar(
                "SELECT COUNT(*) FROM chemical_containers"
                " WHERE status IN ('in-stock', 'in-use', 'quarantined')"
            )
            or 0
        ),
        "expired_containers": int(
            store.scalar(
                "SELECT COUNT(*) FROM chemical_containers"
                " WHERE status IN ('in-stock', 'in-use', 'quarantined')"
                " AND expires_on IS NOT NULL AND expires_on < ?",
                (day,),
            )
            or 0
        ),
        "quarantined_containers": int(
            store.scalar(
                "SELECT COUNT(*) FROM chemical_containers"
                " WHERE status = 'quarantined'"
            )
            or 0
        ),
        "sds_overdue": sum(
            1
            for chemical in list_chemicals(store, status="active", as_of=day)
            if chemical["sds_overdue"]
        ),
        "below_reorder": [
            chemical["code"]
            for chemical in list_chemicals(store, status="active", as_of=day)
            if chemical["below_reorder"]
        ],
        "spills": int(
            store.scalar(
                "SELECT COUNT(*) FROM chemical_movements"
                " WHERE kind = 'spill' AND moved_on BETWEEN ? AND ?",
                (since, day),
            )
            or 0
        ),
        "by_hazard_class": by_hazard,
        "movements_by_kind": movements,
        "areas": list_areas(store, status="active"),
    }
