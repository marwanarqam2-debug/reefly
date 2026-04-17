"""Catering and food safety (HACCP) for the aquarium cafe.

The cafe is a small food business inside a visitor attraction, and
its controls are the standard HACCP ones, made mechanical:

* **Cold and hot holding run on temperature bands.** Fridges hold
  0-5 C, freezers at or below -18 C, hot-hold at or above 63 C,
  cold display 0-8 C and dry stores 10-25 C. An out-of-band log
  opens a corrective action in the same transaction, and that
  action closes only on evidence: a later in-band reading for the
  same unit. Assertion alone never closes it, and food stored in a
  unit with an open excursion cannot be served.
* **The allergen matrix is derived, not asserted.** Menu items
  declare the allergens they contain and the ones they are free
  from (of the fourteen major allergens); ingredients carry their
  own allergens. An ingredient whose allergens are not declared on
  the item, or that contradicts a free-from claim, is refused, so
  the published matrix can never disagree with the recipe.
* **Batches carry a use-by clock.** A batch prepared for the cafe
  has a use-by date and a portion count; serving after use-by is
  refused outright, waste is recorded with a reason and a value,
  and remaining portions are always quantity minus what was served
  or wasted.
* **Cleaning runs on a schedule with sign-off.** Each area/task
  pair recurs at its interval; sign-off moves the clock, a verifier
  (where one signs) must be someone other than the cleaner, and
  overdue tasks surface by how late they are.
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
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

UNIT_KINDS = ("fridge", "freezer", "hot-hold", "cold-display", "dry-store")
UNIT_STATUSES = ("in-service", "out-of-service", "decommissioned")
ACTION_KINDS = ("temp-excursion", "repair", "discard-stock", "retrain")
ACTION_STATUSES = ("open", "completed", "cancelled")
SEVERITIES = ("low", "medium", "high", "critical")
MENU_CATEGORIES = ("main", "side", "dessert", "drink", "kids", "snack")
MENU_STATUSES = ("active", "retired")
BATCH_STATUSES = ("in-stock", "exhausted", "discarded")
BATCH_EVENT_KINDS = ("serve", "waste", "discard")
WASTE_REASONS = ("expired", "spoiled", "dropped", "over-prepared", "returned", "other")
SCHEDULE_STATUSES = ("active", "retired")

# The fourteen major allergens that must be declared (EU/UK list).
ALLERGENS = (
    "celery",
    "gluten",
    "crustaceans",
    "eggs",
    "fish",
    "lupin",
    "milk",
    "molluscs",
    "mustard",
    "nuts",
    "peanuts",
    "sesame",
    "soya",
    "sulphites",
)

# Inclusive (low, high) holding bands in Celsius; None is open-ended.
TEMP_BANDS: dict[str, tuple[float | None, float | None]] = {
    "fridge": (0.0, 5.0),
    "freezer": (None, -18.0),
    "hot-hold": (63.0, None),
    "cold-display": (0.0, 8.0),
    "dry-store": (10.0, 25.0),
}
ACTION_DUE_DAYS = {"critical": 1, "high": 3, "medium": 7, "low": 30}
# A reading this far outside its band is critical, not merely high:
# food in it is in the danger zone, not drifting towards it.
CRITICAL_EXCURSION_C = 5.0


def temperature_verdict(kind: str, temp_c: float) -> str:
    """Judge a holding temperature against its unit kind's band."""
    low, high = TEMP_BANDS[kind]
    if low is not None and temp_c < low:
        return "fail"
    if high is not None and temp_c > high:
        return "fail"
    return "pass"


def excursion_severity(kind: str, temp_c: float) -> str:
    """How bad an out-of-band reading is, by distance past the band."""
    low, high = TEMP_BANDS[kind]
    distance = 0.0
    if low is not None and temp_c < low:
        distance = low - temp_c
    elif high is not None and temp_c > high:
        distance = temp_c - high
    return "critical" if distance >= CRITICAL_EXCURSION_C else "high"


def _validate_allergens(values: list[str] | tuple[str, ...], field: str) -> list[str]:
    result: list[str] = []
    for value in values:
        allergen = validate_choice(value, ALLERGENS, field)
        if allergen not in result:
            result.append(allergen)
    return sorted(result)


def _split_allergens(stored: str) -> list[str]:
    return [part for part in stored.split(",") if part]


def _unit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "unit code")
    row = store.one("SELECT * FROM kitchen_units WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"kitchen unit {code} does not exist", code="unit_not_found"
        )
    return row


def create_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    location: str,
    check_interval_days: int = 1,
    installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "unit code")
    kind = validate_choice(kind, UNIT_KINDS, "kind")
    location = validate_text(location, "location")
    interval = validate_int(
        check_interval_days, "check_interval_days", minimum=1, maximum=30
    )
    installed = date_or_today(installed_on, "installed_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM kitchen_units WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"kitchen unit {code} already exists", code="unit_exists"
            )
        conn.execute(
            "INSERT INTO kitchen_units (code, kind, location,"
            " check_interval_days, status, installed_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?,"
            " 'in-service', ?, ?, ?, ?)",
            (code, kind, location, interval, installed, notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "kitchen_unit_created",
            "kitchen_unit",
            code,
            f"{kind} at {location}",
        )
    return get_unit(store, code)


def _decorate_unit(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    low, high = TEMP_BANDS[str(row["kind"])]
    row["band_low_c"] = low
    row["band_high_c"] = high
    last = store.one(
        "SELECT logged_on, temp_c, verdict FROM kitchen_temp_logs"
        " WHERE unit_code = ? ORDER BY logged_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_log"] = dict(last) if last else None
    row["check_due_on"] = add_days(
        str(last["logged_on"]) if last else str(row["installed_on"]),
        int(row["check_interval_days"]),
    )
    row["check_overdue"] = (
        row["status"] == "in-service" and str(row["check_due_on"]) < day
    )
    row["open_actions"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM catering_actions"
            " WHERE unit_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_unit(store: Store, code: str, *, as_of: str | None = None) -> Row:
    unit = _decorate_unit(store, _unit_row(store, code), as_of=as_of)
    unit["temp_logs"] = store.all(
        "SELECT * FROM kitchen_temp_logs WHERE unit_code = ?"
        " ORDER BY logged_on DESC, id DESC LIMIT 20",
        (unit["code"],),
    )
    unit["actions"] = list_actions(store, unit_code=code)
    return unit


def list_units(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM kitchen_units WHERE status = ? ORDER BY code",
            (validate_choice(status, UNIT_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM kitchen_units ORDER BY code")
    return [_decorate_unit(store, row, as_of=as_of) for row in rows]


def set_unit_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, UNIT_STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, code)
        if unit["status"] == status:
            raise ConflictError(
                f"unit {unit['code']} is already {status}", code="status_unchanged"
            )
        if status == "in-service":
            open_action = conn.execute(
                "SELECT id FROM catering_actions WHERE unit_code = ?"
                " AND kind = 'temp-excursion' AND status = 'open'",
                (unit["code"],),
            ).fetchone()
            if open_action:
                raise ConflictError(
                    f"unit {unit['code']} has an open temperature"
                    " excursion; it returns only once that action"
                    " closes on an in-band reading",
                    code="excursion_open",
                )
        conn.execute(
            "UPDATE kitchen_units SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), unit["code"]),
        )
        store.audit(
            conn,
            actor,
            "kitchen_unit_status",
            "kitchen_unit",
            str(unit["code"]),
            f"{unit['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_unit(store, code)


def _open_action(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    *,
    unit_code: str,
    kind: str,
    severity: str,
    reason: str,
    day: str,
) -> int:
    existing = conn.execute(
        "SELECT id FROM catering_actions WHERE unit_code = ?"
        " AND kind = ? AND status = 'open'",
        (unit_code, kind),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cursor = conn.execute(
        "INSERT INTO catering_actions (unit_code, kind, severity,"
        " reason, opened_on, due_on, status, completed_on,"
        " completed_by, evidence, cost_cents, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, NULL, '', 0, ?, ?)",
        (
            unit_code,
            kind,
            severity,
            reason,
            day,
            add_days(day, ACTION_DUE_DAYS[severity]),
            now_iso(),
            now_iso(),
        ),
    )
    store.audit(
        conn,
        actor,
        "catering_action_opened",
        "kitchen_unit",
        unit_code,
        f"{severity} {kind}: {reason}",
    )
    return int(cursor.lastrowid or 0)


def record_temp_log(
    store: Store,
    actor: str,
    unit_code: str,
    *,
    logged_by: str,
    temp_c: float,
    logged_on: str | None = None,
    notes: str = "",
) -> Row:
    logged_by = validate_text(logged_by, "logged_by", max_len=100)
    temp = validate_float(temp_c, "temp_c", minimum=-60, maximum=150)
    day = date_or_today(logged_on, "logged_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        unit = _unit_row(store, unit_code)
        if unit["status"] == "decommissioned":
            raise ConflictError(
                f"unit {unit['code']} is decommissioned", code="unit_decommissioned"
            )
        if day < str(unit["installed_on"]):
            raise ValidationError("log predates the unit", code="date_order")
        verdict = temperature_verdict(str(unit["kind"]), temp)
        cursor = conn.execute(
            "INSERT INTO kitchen_temp_logs (unit_code, logged_on,"
            " logged_by, temp_c, verdict, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (unit["code"], day, logged_by, temp, verdict, notes, now_iso()),
        )
        log_id = int(cursor.lastrowid or 0)
        action_id = None
        if verdict == "fail":
            low, high = TEMP_BANDS[str(unit["kind"])]
            action_id = _open_action(
                store,
                conn,
                actor,
                unit_code=str(unit["code"]),
                kind="temp-excursion",
                severity=excursion_severity(str(unit["kind"]), temp),
                reason=f"{unit['kind']} at {temp:g} C is outside"
                f" its {low}..{high} C band",
                day=day,
            )
        store.audit(
            conn,
            actor,
            "kitchen_temp_log",
            "kitchen_unit",
            str(unit["code"]),
            f"{temp:g} C: {verdict}",
        )
    row = store.one("SELECT * FROM kitchen_temp_logs WHERE id = ?", (log_id,))
    result = dict(row) if row else {}
    result["action_id"] = action_id
    return result


def list_actions(
    store: Store,
    *,
    unit_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if unit_code is not None:
        clauses.append("unit_code = ?")
        params.append(validate_code(unit_code, "unit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ACTION_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM catering_actions{where} ORDER BY due_on, id",  # noqa: S608
        tuple(params),
    )
    day = as_of or today_iso()
    result: list[Row] = []
    for row in rows:
        entry = dict(row)
        entry["days_overdue"] = (
            max(0, days_between(str(row["due_on"]), day))
            if row["status"] == "open"
            else 0
        )
        result.append(entry)
    return result


def complete_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    completed_by: str,
    evidence: str,
    completed_on: str | None = None,
    cost: str | int | None = None,
) -> Row:
    completed_by = validate_text(completed_by, "completed_by", max_len=100)
    evidence = validate_text(evidence, "evidence")
    day = date_or_today(completed_on, "completed_on")
    cost_cents = parse_money_cents(str(cost), "cost") if cost is not None else 0
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM catering_actions WHERE id = ?",
            (validate_int(action_id, "action_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"catering action {action_id} does not exist", code="action_not_found"
            )
        if row["status"] != "open":
            raise ConflictError(
                f"action {action_id} is {row['status']}", code="action_not_open"
            )
        if day < str(row["opened_on"]):
            raise ValidationError("completion predates the action", code="date_order")
        if row["kind"] == "temp-excursion":
            # Strictly after opening: the reading that opened the
            # action is not its own evidence of recovery.
            latest = conn.execute(
                "SELECT verdict FROM kitchen_temp_logs"
                " WHERE unit_code = ? AND logged_on > ?"
                " ORDER BY logged_on DESC, id DESC LIMIT 1",
                (row["unit_code"], row["opened_on"]),
            ).fetchone()
            if latest is None or latest["verdict"] != "pass":
                raise ConflictError(
                    "a temperature excursion closes only on a later"
                    " in-band reading for the unit",
                    code="in_band_evidence_required",
                )
        conn.execute(
            "UPDATE catering_actions SET status = 'completed',"
            " completed_on = ?, completed_by = ?, evidence = ?,"
            " cost_cents = ?, updated_at = ? WHERE id = ?",
            (day, completed_by, evidence, cost_cents, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "catering_action_completed",
            "kitchen_unit",
            str(row["unit_code"]),
            f"{row['kind']} completed by {completed_by}: {evidence}",
        )
    return next(r for r in list_actions(store) if int(r["id"]) == action_id)


def cancel_action(store: Store, actor: str, action_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM catering_actions WHERE id = ?",
            (validate_int(action_id, "action_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"catering action {action_id} does not exist", code="action_not_found"
            )
        if row["status"] != "open":
            raise ConflictError(
                f"action {action_id} is {row['status']}", code="action_not_open"
            )
        if row["severity"] in ("high", "critical"):
            raise ConflictError(
                "a high or critical catering action cannot be"
                " cancelled; complete it or decommission the unit",
                code="action_not_cancellable",
            )
        conn.execute(
            "UPDATE catering_actions SET status = 'cancelled',"
            " evidence = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "catering_action_cancelled",
            "kitchen_unit",
            str(row["unit_code"]),
            f"{row['kind']} cancelled: {reason}",
        )
    return next(r for r in list_actions(store) if int(r["id"]) == action_id)


# -- menu and allergens ----------------------------------------------------


def _menu_row(store: Store, code: str) -> Row:
    code = validate_code(code, "menu code")
    row = store.one("SELECT * FROM menu_items WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"menu item {code} does not exist", code="menu_not_found")
    return row


def create_menu_item(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    price: str | int,
    allergens: list[str] | tuple[str, ...] = (),
    free_from: list[str] | tuple[str, ...] = (),
    notes: str = "",
) -> Row:
    code = validate_code(code, "menu code")
    name = validate_text(name, "name")
    category = validate_choice(category, MENU_CATEGORIES, "category")
    price_cents = parse_money_cents(str(price), "price")
    if price_cents <= 0:
        raise ValidationError("price must be positive", code="invalid_money")
    declared = _validate_allergens(allergens, "allergens")
    free = _validate_allergens(free_from, "free_from")
    overlap = sorted(set(declared) & set(free))
    if overlap:
        raise ValidationError(
            f"item cannot both contain and be free from {', '.join(overlap)}",
            code="allergen_contradiction",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM menu_items WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"menu item {code} already exists", code="menu_exists")
        conn.execute(
            "INSERT INTO menu_items (code, name, category, price_cents,"
            " allergens, free_from, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                name,
                category,
                price_cents,
                ",".join(declared),
                ",".join(free),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "menu_item_created",
            "menu_item",
            code,
            f"{name} ({category}) contains "
            f"{','.join(declared) or 'no declared allergens'}",
        )
    return get_menu_item(store, code)


def _decorate_menu(store: Store, row: Row) -> Row:
    row = dict(row)
    declared = _split_allergens(str(row["allergens"]))
    free = _split_allergens(str(row["free_from"]))
    row["allergens"] = declared
    row["free_from"] = free
    row["allergen_matrix"] = {
        allergen: (
            "contains"
            if allergen in declared
            else "free"
            if allergen in free
            else "unknown"
        )
        for allergen in ALLERGENS
    }
    row["matrix_complete"] = len(declared) + len(free) == len(ALLERGENS)
    return row


def get_menu_item(store: Store, code: str) -> Row:
    item = _decorate_menu(store, _menu_row(store, code))
    ingredients = store.all(
        "SELECT * FROM menu_ingredients WHERE menu_code = ? ORDER BY ingredient",
        (item["code"],),
    )
    for ingredient in ingredients:
        ingredient["allergens"] = _split_allergens(str(ingredient["allergens"]))
    item["ingredients"] = ingredients
    return item


def list_menu_items(
    store: Store, *, status: str | None = None, free_from: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, MENU_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(f"SELECT * FROM menu_items{where} ORDER BY code", tuple(params))  # noqa: S608
    items = [_decorate_menu(store, row) for row in rows]
    if free_from is not None:
        allergen = validate_choice(free_from, ALLERGENS, "free_from")
        items = [i for i in items if allergen in i["free_from"]]
    return items


def add_ingredient(
    store: Store,
    actor: str,
    menu_code: str,
    *,
    ingredient: str,
    allergens: list[str] | tuple[str, ...] = (),
) -> Row:
    ingredient = validate_text(ingredient, "ingredient", max_len=100)
    carried = _validate_allergens(allergens, "allergens")
    with store.mutate(actor) as conn:
        item = _menu_row(store, menu_code)
        if item["status"] != "active":
            raise ConflictError(
                f"menu item {item['code']} is retired", code="menu_retired"
            )
        declared = set(_split_allergens(str(item["allergens"])))
        free = set(_split_allergens(str(item["free_from"])))
        contradicted = sorted(set(carried) & free)
        if contradicted:
            raise ConflictError(
                f"{ingredient} carries {', '.join(contradicted)}, which"
                f" {item['code']} claims to be free from; withdraw the"
                " claim before adding it",
                code="free_from_contradicted",
            )
        undeclared = sorted(set(carried) - declared)
        if undeclared:
            raise ConflictError(
                f"{ingredient} carries {', '.join(undeclared)}, not"
                f" declared on {item['code']}; update the allergen"
                " matrix before adding it",
                code="allergen_undeclared",
            )
        if conn.execute(
            "SELECT id FROM menu_ingredients WHERE menu_code = ?"
            " AND LOWER(ingredient) = LOWER(?)",
            (item["code"], ingredient),
        ).fetchone():
            raise ConflictError(
                f"{ingredient} is already an ingredient of {item['code']}",
                code="ingredient_exists",
            )
        conn.execute(
            "INSERT INTO menu_ingredients (menu_code, ingredient,"
            " allergens, created_at) VALUES (?, ?, ?, ?)",
            (item["code"], ingredient, ",".join(carried), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "menu_ingredient_added",
            "menu_item",
            str(item["code"]),
            f"{ingredient} ({','.join(carried) or 'no allergens'})",
        )
    return get_menu_item(store, menu_code)


def update_allergen_matrix(
    store: Store,
    actor: str,
    menu_code: str,
    *,
    allergens: list[str] | tuple[str, ...],
    free_from: list[str] | tuple[str, ...],
) -> Row:
    declared = _validate_allergens(allergens, "allergens")
    free = _validate_allergens(free_from, "free_from")
    overlap = sorted(set(declared) & set(free))
    if overlap:
        raise ValidationError(
            f"item cannot both contain and be free from {', '.join(overlap)}",
            code="allergen_contradiction",
        )
    with store.mutate(actor) as conn:
        item = _menu_row(store, menu_code)
        carried: set[str] = set()
        for row in conn.execute(
            "SELECT allergens FROM menu_ingredients WHERE menu_code = ?",
            (item["code"],),
        ):
            carried.update(_split_allergens(str(row["allergens"])))
        contradicted = sorted(carried & set(free))
        if contradicted:
            raise ConflictError(
                f"ingredients of {item['code']} carry"
                f" {', '.join(contradicted)}; it cannot claim to be"
                " free from them",
                code="free_from_contradicted",
            )
        undeclared = sorted(carried - set(declared))
        if undeclared:
            raise ConflictError(
                f"ingredients of {item['code']} carry"
                f" {', '.join(undeclared)}; the matrix must declare them",
                code="allergen_undeclared",
            )
        conn.execute(
            "UPDATE menu_items SET allergens = ?, free_from = ?,"
            " updated_at = ? WHERE code = ?",
            (",".join(declared), ",".join(free), now_iso(), item["code"]),
        )
        store.audit(
            conn,
            actor,
            "menu_matrix_updated",
            "menu_item",
            str(item["code"]),
            f"contains {','.join(declared) or '-'}; free from {','.join(free) or '-'}",
        )
    return get_menu_item(store, menu_code)


def set_menu_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, MENU_STATUSES, "status")
    with store.mutate(actor) as conn:
        item = _menu_row(store, code)
        if item["status"] == status:
            raise ConflictError(
                f"menu item {item['code']} is already {status}", code="status_unchanged"
            )
        conn.execute(
            "UPDATE menu_items SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), item["code"]),
        )
        store.audit(
            conn,
            actor,
            "menu_item_status",
            "menu_item",
            str(item["code"]),
            f"{item['status']} -> {status}",
        )
    return get_menu_item(store, code)


# -- food batches ----------------------------------------------------------


def _batch_row(store: Store, code: str) -> Row:
    code = validate_code(code, "batch code")
    row = store.one("SELECT * FROM food_batches WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"food batch {code} does not exist", code="batch_not_found")
    return row


def create_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    product: str,
    portions: int,
    use_by_on: str,
    menu_code: str | None = None,
    unit_code: str | None = None,
    prepared_on: str | None = None,
    unit_cost: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "batch code")
    product = validate_text(product, "product")
    portions = validate_int(portions, "portions", minimum=1, maximum=100_000)
    prepared = date_or_today(prepared_on, "prepared_on")
    use_by = date_or_today(use_by_on, "use_by_on")
    if use_by < prepared:
        raise ValidationError("use-by predates preparation", code="date_order")
    unit_cost_cents = (
        parse_money_cents(str(unit_cost), "unit_cost") if unit_cost is not None else 0
    )
    if unit_cost_cents < 0:
        raise ValidationError("unit_cost cannot be negative", code="invalid_money")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        menu = None
        if menu_code:
            menu = str(_menu_row(store, menu_code)["code"])
        unit = None
        if unit_code:
            unit_row = _unit_row(store, unit_code)
            if unit_row["status"] == "decommissioned":
                raise ConflictError(
                    f"unit {unit_row['code']} is decommissioned",
                    code="unit_decommissioned",
                )
            unit = str(unit_row["code"])
        if conn.execute(
            "SELECT code FROM food_batches WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"food batch {code} already exists", code="batch_exists"
            )
        conn.execute(
            "INSERT INTO food_batches (code, product, menu_code,"
            " unit_code, prepared_on, use_by_on, portions,"
            " remaining_portions, unit_cost_cents, status, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, 'in-stock', ?, ?, ?)",
            (
                code,
                product,
                menu,
                unit,
                prepared,
                use_by,
                portions,
                portions,
                unit_cost_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "food_batch_created",
            "food_batch",
            code,
            f"{portions} portions of {product}, use by {use_by}",
        )
    return get_batch(store, code)


def _decorate_batch(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["expired"] = row["status"] == "in-stock" and str(row["use_by_on"]) < day
    row["days_to_use_by"] = days_between(day, str(row["use_by_on"]))
    row["remaining_value_cents"] = int(row["remaining_portions"]) * int(
        row["unit_cost_cents"]
    )
    return row


def get_batch(store: Store, code: str, *, as_of: str | None = None) -> Row:
    batch = _decorate_batch(_batch_row(store, code), as_of=as_of)
    batch["events"] = store.all(
        "SELECT * FROM food_batch_events WHERE batch_code = ?"
        " ORDER BY event_on DESC, id DESC LIMIT 20",
        (batch["code"],),
    )
    return batch


def list_batches(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM food_batches WHERE status = ? ORDER BY use_by_on, code",
            (validate_choice(status, BATCH_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM food_batches ORDER BY use_by_on, code")
    return [_decorate_batch(row, as_of=as_of) for row in rows]


def _batch_event(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    kind: str,
    portions: int,
    event_by: str,
    event_on: str | None,
    reason: str,
) -> Row:
    portions = validate_int(portions, "portions", minimum=1, maximum=100_000)
    event_by = validate_text(event_by, "event_by", max_len=100)
    day = date_or_today(event_on, "event_on")
    with store.mutate(actor) as conn:
        batch = _batch_row(store, batch_code)
        if batch["status"] != "in-stock":
            raise ConflictError(
                f"batch {batch['code']} is {batch['status']}", code="batch_not_in_stock"
            )
        if day < str(batch["prepared_on"]):
            raise ValidationError("event predates the batch", code="date_order")
        if portions > int(batch["remaining_portions"]):
            raise ConflictError(
                f"batch {batch['code']} has {batch['remaining_portions']}"
                f" portions left, not {portions}",
                code="insufficient_portions",
            )
        if kind == "serve":
            if day > str(batch["use_by_on"]):
                raise ConflictError(
                    f"batch {batch['code']} passed its use-by"
                    f" {batch['use_by_on']}; expired food is wasted,"
                    " never served",
                    code="batch_expired",
                )
            if batch["unit_code"]:
                excursion = conn.execute(
                    "SELECT id FROM catering_actions WHERE unit_code = ?"
                    " AND kind = 'temp-excursion' AND status = 'open'",
                    (batch["unit_code"],),
                ).fetchone()
                if excursion:
                    raise ConflictError(
                        f"batch {batch['code']} is stored in"
                        f" {batch['unit_code']}, which has an open"
                        " temperature excursion; it cannot be served"
                        " until the unit is back in band",
                        code="storage_excursion",
                    )
            if batch["menu_code"]:
                menu = _menu_row(store, str(batch["menu_code"]))
                if menu["status"] != "active":
                    raise ConflictError(
                        f"menu item {menu['code']} is retired",
                        code="menu_retired",
                    )
        remaining = int(batch["remaining_portions"]) - portions
        status = "in-stock"
        if remaining == 0:
            status = "discarded" if kind == "discard" else "exhausted"
        elif kind == "discard":
            raise ConflictError(
                "discarding a batch discards all remaining portions;"
                f" pass {batch['remaining_portions']}",
                code="discard_all_remaining",
            )
        value_cents = portions * int(batch["unit_cost_cents"])
        cursor = conn.execute(
            "INSERT INTO food_batch_events (batch_code, kind, portions,"
            " event_on, event_by, reason, value_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch["code"],
                kind,
                portions,
                day,
                event_by,
                reason,
                value_cents,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE food_batches SET remaining_portions = ?, status = ?,"
            " updated_at = ? WHERE code = ?",
            (remaining, status, now_iso(), batch["code"]),
        )
        store.audit(
            conn,
            actor,
            f"food_batch_{kind}",
            "food_batch",
            str(batch["code"]),
            f"{portions} portions by {event_by}" + (f" ({reason})" if reason else ""),
        )
    row = store.one("SELECT * FROM food_batch_events WHERE id = ?", (event_id,))
    result = dict(row) if row else {}
    result["batch"] = get_batch(store, batch_code, as_of=day)
    return result


def serve_batch(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    portions: int,
    served_by: str,
    served_on: str | None = None,
) -> Row:
    return _batch_event(
        store,
        actor,
        batch_code,
        kind="serve",
        portions=portions,
        event_by=served_by,
        event_on=served_on,
        reason="",
    )


def record_waste(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    portions: int,
    wasted_by: str,
    reason: str,
    wasted_on: str | None = None,
) -> Row:
    reason = validate_choice(reason, WASTE_REASONS, "reason")
    return _batch_event(
        store,
        actor,
        batch_code,
        kind="waste",
        portions=portions,
        event_by=wasted_by,
        event_on=wasted_on,
        reason=reason,
    )


def discard_batch(
    store: Store,
    actor: str,
    batch_code: str,
    *,
    discarded_by: str,
    reason: str,
    discarded_on: str | None = None,
) -> Row:
    reason = validate_choice(reason, WASTE_REASONS, "reason")
    batch = _batch_row(store, batch_code)
    return _batch_event(
        store,
        actor,
        batch_code,
        kind="discard",
        portions=int(batch["remaining_portions"]),
        event_by=discarded_by,
        event_on=discarded_on,
        reason=reason,
    )


# -- cleaning schedules ----------------------------------------------------


def create_cleaning_schedule(
    store: Store,
    actor: str,
    *,
    code: str,
    area: str,
    task: str,
    frequency_days: int,
    responsible: str = "",
    starts_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "schedule code")
    area = validate_text(area, "area")
    task = validate_text(task, "task")
    frequency = validate_int(frequency_days, "frequency_days", minimum=1, maximum=365)
    responsible = optional_text(responsible, "responsible", max_len=100)
    starts = date_or_today(starts_on, "starts_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM cleaning_schedules WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"cleaning schedule {code} already exists", code="schedule_exists"
            )
        conn.execute(
            "INSERT INTO cleaning_schedules (code, area, task,"
            " frequency_days, responsible, status, starts_on,"
            " last_done_on, notes, created_at, updated_at) VALUES"
            " (?, ?, ?, ?, ?, 'active', ?, NULL, ?, ?, ?)",
            (
                code,
                area,
                task,
                frequency,
                responsible,
                starts,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "cleaning_schedule_created",
            "cleaning_schedule",
            code,
            f"{task} in {area} every {frequency} days",
        )
    return get_cleaning_schedule(store, code)


def _decorate_schedule(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    anchor = str(row["last_done_on"] or row["starts_on"])
    row["due_on"] = (
        add_days(anchor, int(row["frequency_days"])) if row["last_done_on"] else anchor
    )
    row["days_overdue"] = (
        max(0, days_between(str(row["due_on"]), day))
        if row["status"] == "active"
        else 0
    )
    row["overdue"] = row["status"] == "active" and str(row["due_on"]) < day
    return row


def get_cleaning_schedule(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "schedule code")
    row = store.one("SELECT * FROM cleaning_schedules WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"cleaning schedule {code} does not exist", code="schedule_not_found"
        )
    schedule = _decorate_schedule(row, as_of=as_of)
    schedule["signoffs"] = store.all(
        "SELECT * FROM cleaning_signoffs WHERE schedule_code = ?"
        " ORDER BY done_on DESC, id DESC LIMIT 20",
        (code,),
    )
    return schedule


def list_cleaning_schedules(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM cleaning_schedules WHERE status = ? ORDER BY area, code",
            (validate_choice(status, SCHEDULE_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM cleaning_schedules ORDER BY area, code")
    return [_decorate_schedule(row, as_of=as_of) for row in rows]


def sign_off_cleaning(
    store: Store,
    actor: str,
    schedule_code: str,
    *,
    done_by: str,
    done_on: str | None = None,
    verified_by: str = "",
    notes: str = "",
) -> Row:
    done_by = validate_text(done_by, "done_by", max_len=100)
    verified_by = optional_text(verified_by, "verified_by", max_len=100)
    if verified_by and verified_by.lower() == done_by.lower():
        raise ValidationError(
            "the verifier must be someone other than the cleaner",
            code="self_verification",
        )
    day = date_or_today(done_on, "done_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        schedule = get_cleaning_schedule(store, schedule_code)
        if schedule["status"] != "active":
            raise ConflictError(
                f"schedule {schedule['code']} is retired", code="schedule_retired"
            )
        if day < str(schedule["starts_on"]):
            raise ValidationError("sign-off predates the schedule", code="date_order")
        cursor = conn.execute(
            "INSERT INTO cleaning_signoffs (schedule_code, done_on,"
            " done_by, verified_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (schedule["code"], day, done_by, verified_by, notes, now_iso()),
        )
        signoff_id = int(cursor.lastrowid or 0)
        if not schedule["last_done_on"] or day > str(schedule["last_done_on"]):
            conn.execute(
                "UPDATE cleaning_schedules SET last_done_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), schedule["code"]),
            )
        store.audit(
            conn,
            actor,
            "cleaning_signed_off",
            "cleaning_schedule",
            str(schedule["code"]),
            f"{schedule['task']} in {schedule['area']} by {done_by}"
            + (f", verified by {verified_by}" if verified_by else ""),
        )
    row = store.one("SELECT * FROM cleaning_signoffs WHERE id = ?", (signoff_id,))
    result = dict(row) if row else {}
    result["schedule"] = get_cleaning_schedule(store, schedule_code, as_of=day)
    return result


def set_cleaning_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, SCHEDULE_STATUSES, "status")
    with store.mutate(actor) as conn:
        schedule = get_cleaning_schedule(store, code)
        if schedule["status"] == status:
            raise ConflictError(
                f"schedule {schedule['code']} is already {status}",
                code="status_unchanged",
            )
        conn.execute(
            "UPDATE cleaning_schedules SET status = ?, updated_at = ?"
            " WHERE code = ?",
            (status, now_iso(), schedule["code"]),
        )
        store.audit(
            conn,
            actor,
            "cleaning_schedule_status",
            "cleaning_schedule",
            str(schedule["code"]),
            f"{schedule['status']} -> {status}",
        )
    return get_cleaning_schedule(store, code)


def catering_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    units = list_units(store, as_of=day)
    batches = list_batches(store, status="in-stock", as_of=day)
    schedules = list_cleaning_schedules(store, status="active", as_of=day)
    actions = list_actions(store, status="open", as_of=day)
    return {
        "as_of": day,
        "temp_checks_overdue": [u for u in units if u["check_overdue"]],
        "actions_open": actions,
        "actions_overdue": [a for a in actions if int(a["days_overdue"]) > 0],
        "batches_expired": [b for b in batches if b["expired"]],
        "batches_expiring_soon": [
            b for b in batches if not b["expired"] and int(b["days_to_use_by"]) <= 1
        ],
        "cleaning_overdue": [s for s in schedules if s["overdue"]],
        "cleaning_due_today": [s for s in schedules if s["due_on"] == day],
    }


def catering_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    units = list_units(store, as_of=day)
    in_service = [u for u in units if u["status"] == "in-service"]
    logs = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(verdict = 'pass'), 0) AS passed"
        " FROM kitchen_temp_logs"
    )
    menu = list_menu_items(store, status="active")
    batches = list_batches(store, as_of=day)
    waste = store.one(
        "SELECT COALESCE(SUM(portions), 0) AS portions,"
        " COALESCE(SUM(value_cents), 0) AS value"
        " FROM food_batch_events WHERE kind IN ('waste', 'discard')"
    )
    served = store.one(
        "SELECT COALESCE(SUM(portions), 0) AS portions"
        " FROM food_batch_events WHERE kind = 'serve'"
    )
    schedules = list_cleaning_schedules(store, status="active", as_of=day)
    due = catering_due(store, as_of=day)
    costs = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total"
        " FROM catering_actions WHERE status = 'completed'"
    )
    return {
        "as_of": day,
        "units_in_service": len(in_service),
        "temp_check_compliance_percent": percent(
            len([u for u in in_service if not u["check_overdue"]]), len(in_service)
        ),
        "temp_logs_total": int(logs["total"]) if logs else 0,
        "temp_pass_percent": percent(
            int(logs["passed"]) if logs else 0, int(logs["total"]) if logs else 0
        ),
        "actions_open": len(due["actions_open"]),
        "actions_overdue": len(due["actions_overdue"]),
        "action_cost_cents_total": int(costs["total"]) if costs else 0,
        "menu_items_active": len(menu),
        "allergen_matrix_complete_percent": percent(
            len([m for m in menu if m["matrix_complete"]]), len(menu)
        ),
        "batches_in_stock": len([b for b in batches if b["status"] == "in-stock"]),
        "batches_expired_in_stock": len(due["batches_expired"]),
        "portions_served": int(served["portions"]) if served else 0,
        "portions_wasted": int(waste["portions"]) if waste else 0,
        "waste_value_cents": int(waste["value"]) if waste else 0,
        "cleaning_schedules_active": len(schedules),
        "cleaning_compliance_percent": percent(
            len([s for s in schedules if not s["overdue"]]), len(schedules)
        ),
        "cleaning_overdue": len(due["cleaning_overdue"]),
    }
