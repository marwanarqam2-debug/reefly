"""Uniforms and PPE: issue, laundry cycles, damage charges.

Keepers work in branded uniform and issued protective kit, and
every item is tracked as an individual garment with a life:

* **Garments have a wash life.** A garment type fixes the maximum
  washes, the laundry cycle and the replacement charge; each
  garment counts its washes and retires when the count reaches
  the limit -- it cannot be issued again, however clean it looks.
* **Issue is bounded.** Only in-stock garments issue, only to
  active keepers, and a keeper may hold only so many items of a
  category at once, so stock does not vanish into lockers.
* **Returns are judged.** A return records condition: good goes
  to laundry (wash count up, back in stock when laundered),
  damaged is charged pro-rata to the wash life remaining, lost
  is charged in full. A charge can be waived only by someone
  other than the person who issued the garment.
* **Stock is watched.** Each type carries a minimum in-stock
  level per size; ``uniform due`` surfaces overdue issues,
  laundry past its cycle, garments near their wash limit and
  sizes below minimum, and the report values outstanding charges.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_money_cents,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

CATEGORIES = ("uniform", "ppe", "footwear")
SIZES = ("XS", "S", "M", "L", "XL", "XXL", "one-size")
GARMENT_STATUSES = ("in-stock", "issued", "laundry", "damaged", "retired", "lost")
RETURN_CONDITIONS = ("good", "damaged", "lost")
ISSUE_STATUSES = ("out", "returned", "charged", "waived")

# How many items of a category one keeper may hold at once.
HOLD_LIMITS = {"uniform": 5, "ppe": 3, "footwear": 2}
# Default loan length before an issue is overdue.
DEFAULT_LOAN_DAYS = 180
# A garment this many washes from its limit surfaces in due.
WASH_LIMIT_WARNING = 5


def damage_charge_cents(
    replacement_cents: int, wash_count: int, max_washes: int, condition: str
) -> int:
    """Charge for a damaged or lost garment.

    Lost is the full replacement charge; damaged is pro-rata to
    the wash life the garment had left.
    """
    if condition == "lost":
        return replacement_cents
    if condition != "damaged" or max_washes <= 0:
        return 0
    remaining = max(0, max_washes - wash_count)
    return round(replacement_cents * remaining / max_washes)


def _type_row(store: Store, code: str) -> Row:
    code = validate_code(code, "garment type code")
    row = store.one("SELECT * FROM garment_types WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"garment type {code} does not exist", code="garment_type_not_found"
        )
    return row


def create_type(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    replacement_charge: str | int,
    max_washes: int = 50,
    laundry_cycle_days: int = 7,
    min_stock_per_size: int = 2,
    notes: str = "",
) -> Row:
    code = validate_code(code, "garment type code")
    name = validate_text(name, "name", max_len=120)
    category = validate_choice(category, CATEGORIES, "category")
    charge_cents = parse_money_cents(str(replacement_charge), "replacement_charge")
    if charge_cents < 0:
        raise ValidationError(
            "replacement charge cannot be negative", code="invalid_money"
        )
    max_washes = validate_int(max_washes, "max_washes", minimum=1, maximum=500)
    laundry_cycle_days = validate_int(
        laundry_cycle_days, "laundry_cycle_days", minimum=1, maximum=60
    )
    min_stock_per_size = validate_int(
        min_stock_per_size, "min_stock_per_size", minimum=0, maximum=100
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM garment_types WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"garment type {code} already exists", code="garment_type_exists"
            )
        conn.execute(
            "INSERT INTO garment_types (code, name, category,"
            " replacement_charge_cents, max_washes, laundry_cycle_days,"
            " min_stock_per_size, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                category,
                charge_cents,
                max_washes,
                laundry_cycle_days,
                min_stock_per_size,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "garment_type_created",
            "garment_type",
            code,
            f"{name} ({category}), replacement {format_money(charge_cents)},"
            f" {max_washes} washes",
        )
    return get_type(store, code)


def _decorate_type(store: Store, row: Row) -> Row:
    row = dict(row)
    counts = store.all(
        "SELECT size, status, COUNT(*) AS n FROM garments"
        " WHERE type_code = ? GROUP BY size, status",
        (row["code"],),
    )
    by_size: dict[str, dict[str, int]] = {}
    for entry in counts:
        by_size.setdefault(str(entry["size"]), {})[str(entry["status"])] = int(
            entry["n"]
        )
    row["stock_by_size"] = by_size
    row["garments_total"] = sum(sum(s.values()) for s in by_size.values())
    row["in_stock"] = sum(s.get("in-stock", 0) for s in by_size.values())
    row["issued"] = sum(s.get("issued", 0) for s in by_size.values())
    return row


def get_type(store: Store, code: str) -> Row:
    return _decorate_type(store, _type_row(store, code))


def list_types(store: Store, *, category: str | None = None) -> list[Row]:
    if category is not None:
        category = validate_choice(category, CATEGORIES, "category")
        rows = store.all(
            "SELECT * FROM garment_types WHERE category = ? ORDER BY code",
            (category,),
        )
    else:
        rows = store.all("SELECT * FROM garment_types ORDER BY code")
    return [_decorate_type(store, row) for row in rows]


def _garment_row(store: Store, code: str) -> Row:
    code = validate_code(code, "garment code")
    row = store.one("SELECT * FROM garments WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"garment {code} does not exist", code="garment_not_found")
    return row


def add_garment(
    store: Store,
    actor: str,
    *,
    code: str,
    type_code: str,
    size: str,
    notes: str = "",
) -> Row:
    code = validate_code(code, "garment code")
    size = size.strip().upper() if size.strip().lower() != "one-size" else "one-size"
    if size not in SIZES:
        raise ValidationError(
            f"size must be one of {', '.join(SIZES)}; got {size!r}",
            code="invalid_choice",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        garment_type = _type_row(store, type_code)
        if conn.execute("SELECT code FROM garments WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"garment {code} already exists", code="garment_exists")
        conn.execute(
            "INSERT INTO garments (code, type_code, size, status,"
            " wash_count, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'in-stock', 0, ?, ?, ?)",
            (code, garment_type["code"], size, notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "garment_added",
            "garment",
            code,
            f"{garment_type['code']} size {size} into stock",
        )
    return get_garment(store, code)


def _decorate_garment(store: Store, row: Row) -> Row:
    row = dict(row)
    garment_type = _type_row(store, str(row["type_code"]))
    row["category"] = garment_type["category"]
    row["max_washes"] = garment_type["max_washes"]
    row["washes_remaining"] = max(
        0, int(garment_type["max_washes"]) - int(row["wash_count"])
    )
    open_issue = store.one(
        "SELECT id, keeper_code, issued_on, due_back_on"
        " FROM garment_issues WHERE garment_code = ? AND status = 'out'",
        (row["code"],),
    )
    row["open_issue"] = dict(open_issue) if open_issue else None
    return row


def get_garment(store: Store, code: str) -> Row:
    return _decorate_garment(store, _garment_row(store, code))


def list_garments(
    store: Store,
    *,
    type_code: str | None = None,
    status: str | None = None,
    size: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if type_code is not None:
        clauses.append("type_code = ?")
        params.append(validate_code(type_code, "garment type code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, GARMENT_STATUSES, "status"))
    if size is not None:
        clauses.append("size = ?")
        params.append(size.strip().upper())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM garments{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_garment(store, row) for row in rows]


# -- issue and return ---------------------------------------------------------


def issue_garment(
    store: Store,
    actor: str,
    *,
    garment_code: str,
    keeper_code: str,
    issued_on: str | None = None,
    loan_days: int = DEFAULT_LOAN_DAYS,
) -> Row:
    day = date_or_today(issued_on, "issued_on")
    loan_days = validate_int(loan_days, "loan_days", minimum=1, maximum=730)
    with store.mutate(actor) as conn:
        garment = _garment_row(store, garment_code)
        if garment["status"] != "in-stock":
            raise ConflictError(
                f"garment {garment['code']} is {garment['status']}," " not in stock",
                code="garment_not_in_stock",
            )
        keeper_code = validate_code(keeper_code, "keeper code")
        keeper = store.one("SELECT * FROM keepers WHERE code = ?", (keeper_code,))
        if keeper is None:
            raise NotFoundError(
                f"keeper {keeper_code} does not exist", code="keeper_not_found"
            )
        if keeper["status"] != "active":
            raise ConflictError(
                f"keeper {keeper_code} is {keeper['status']};"
                " kit issues to active keepers",
                code="keeper_not_active",
            )
        garment_type = _type_row(store, str(garment["type_code"]))
        category = str(garment_type["category"])
        held = int(
            store.scalar(
                "SELECT COUNT(*) FROM garment_issues i"
                " JOIN garments g ON g.code = i.garment_code"
                " JOIN garment_types t ON t.code = g.type_code"
                " WHERE i.keeper_code = ? AND i.status = 'out'"
                " AND t.category = ?",
                (keeper_code, category),
            )
            or 0
        )
        if held >= HOLD_LIMITS[category]:
            raise ConflictError(
                f"keeper {keeper_code} already holds {held}"
                f" {category} items (limit {HOLD_LIMITS[category]})",
                code="hold_limit",
            )
        cursor = conn.execute(
            "INSERT INTO garment_issues (garment_code, keeper_code,"
            " issued_by, issued_on, due_back_on, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, 'out', ?, ?)",
            (
                garment["code"],
                keeper_code,
                actor,
                day,
                add_days(day, loan_days),
                now_iso(),
                now_iso(),
            ),
        )
        issue_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE garments SET status = 'issued', updated_at = ?" " WHERE code = ?",
            (now_iso(), garment["code"]),
        )
        store.audit(
            conn,
            actor,
            "garment_issued",
            "garment",
            str(garment["code"]),
            f"issued to {keeper_code} until {add_days(day, loan_days)}",
        )
    return get_issue(store, issue_id)


def get_issue(store: Store, issue_id: int) -> Row:
    issue_id = validate_int(issue_id, "issue_id", minimum=1)
    row = store.one("SELECT * FROM garment_issues WHERE id = ?", (issue_id,))
    if row is None:
        raise NotFoundError(
            f"garment issue {issue_id} does not exist", code="issue_not_found"
        )
    return dict(row)


def list_issues(
    store: Store,
    *,
    keeper_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if keeper_code is not None:
        clauses.append("keeper_code = ?")
        params.append(validate_code(keeper_code, "keeper code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ISSUE_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM garment_issues{where} ORDER BY id",  # noqa: S608
        tuple(params),
    )


def return_garment(
    store: Store,
    actor: str,
    issue_id: int,
    *,
    condition: str = "good",
    returned_on: str | None = None,
) -> Row:
    condition = validate_choice(condition, RETURN_CONDITIONS, "condition")
    day = date_or_today(returned_on, "returned_on")
    with store.mutate(actor) as conn:
        issue = get_issue(store, issue_id)
        if issue["status"] != "out":
            raise ConflictError(
                f"issue {issue_id} is {issue['status']}, not out",
                code="issue_not_out",
            )
        if day < str(issue["issued_on"]):
            raise ValidationError(
                "garment cannot return before it was issued", code="date_order"
            )
        garment = _garment_row(store, str(issue["garment_code"]))
        garment_type = _type_row(store, str(garment["type_code"]))
        charge = damage_charge_cents(
            int(garment_type["replacement_charge_cents"]),
            int(garment["wash_count"]),
            int(garment_type["max_washes"]),
            condition,
        )
        if condition == "good":
            garment_status = "laundry"
            issue_status = "returned"
        elif condition == "damaged":
            garment_status = "damaged"
            issue_status = "charged" if charge else "returned"
        else:
            garment_status = "lost"
            issue_status = "charged" if charge else "returned"
        conn.execute(
            "UPDATE garment_issues SET status = ?, returned_on = ?,"
            " return_condition = ?, charge_cents = ?, updated_at = ?"
            " WHERE id = ?",
            (issue_status, day, condition, charge, now_iso(), issue_id),
        )
        conn.execute(
            "UPDATE garments SET status = ?, laundry_since = ?,"
            " updated_at = ? WHERE code = ?",
            (
                garment_status,
                day if garment_status == "laundry" else None,
                now_iso(),
                garment["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "garment_returned",
            "garment",
            str(garment["code"]),
            f"returned {condition} by {issue['keeper_code']}"
            + (f", charge {format_money(charge)}" if charge else ""),
        )
    return get_issue(store, issue_id)


def waive_charge(
    store: Store, actor: str, issue_id: int, *, waived_by: str, reason: str
) -> Row:
    waived_by = validate_text(waived_by, "waived_by", max_len=100)
    reason = validate_text(reason, "reason", max_len=200)
    with store.mutate(actor) as conn:
        issue = get_issue(store, issue_id)
        if issue["status"] != "charged":
            raise ConflictError(
                f"issue {issue_id} is {issue['status']};"
                " only a charged issue can be waived",
                code="issue_not_charged",
            )
        if waived_by.lower() == str(issue["issued_by"]).lower():
            raise ValidationError(
                "a charge is waived by someone other than the"
                " person who issued the garment",
                code="same_person",
            )
        conn.execute(
            "UPDATE garment_issues SET status = 'waived',"
            " waived_by = ?, waive_reason = ?, updated_at = ?"
            " WHERE id = ?",
            (waived_by, reason, now_iso(), issue_id),
        )
        store.audit(
            conn,
            actor,
            "garment_charge_waived",
            "garment",
            str(issue["garment_code"]),
            f"charge {format_money(int(issue['charge_cents']))}"
            f" waived by {waived_by}: {reason}",
        )
    return get_issue(store, issue_id)


def launder(
    store: Store, actor: str, garment_code: str, *, laundered_on: str | None = None
) -> Row:
    day = date_or_today(laundered_on, "laundered_on")
    with store.mutate(actor) as conn:
        garment = _garment_row(store, garment_code)
        if garment["status"] != "laundry":
            raise ConflictError(
                f"garment {garment['code']} is {garment['status']}," " not in laundry",
                code="garment_not_in_laundry",
            )
        garment_type = _type_row(store, str(garment["type_code"]))
        wash_count = int(garment["wash_count"]) + 1
        retired = wash_count >= int(garment_type["max_washes"])
        conn.execute(
            "UPDATE garments SET wash_count = ?, status = ?,"
            " laundry_since = NULL, updated_at = ? WHERE code = ?",
            (
                wash_count,
                "retired" if retired else "in-stock",
                now_iso(),
                garment["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "garment_laundered",
            "garment",
            str(garment["code"]),
            f"wash {wash_count} of {garment_type['max_washes']} on {day}"
            + ("; retired at its wash limit" if retired else ""),
        )
    return get_garment(store, garment_code)


def retire_garment(store: Store, actor: str, garment_code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=200)
    with store.mutate(actor) as conn:
        garment = _garment_row(store, garment_code)
        if garment["status"] in ("issued", "retired", "lost"):
            raise ConflictError(
                f"garment {garment['code']} is {garment['status']};"
                " it cannot retire from there",
                code="garment_not_retireable",
            )
        conn.execute(
            "UPDATE garments SET status = 'retired', laundry_since = NULL,"
            " updated_at = ? WHERE code = ?",
            (now_iso(), garment["code"]),
        )
        store.audit(
            conn, actor, "garment_retired", "garment", str(garment["code"]), reason
        )
    return get_garment(store, garment_code)


# -- due and report ----------------------------------------------------------


def uniform_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    overdue = []
    for row in store.all(
        "SELECT * FROM garment_issues WHERE status = 'out'"
        " AND due_back_on < ? ORDER BY due_back_on, id",
        (day,),
    ):
        entry = dict(row)
        entry["days_overdue"] = days_between(str(row["due_back_on"]), day)
        overdue.append(entry)
    laundry_overdue = []
    for row in store.all(
        "SELECT g.*, t.laundry_cycle_days FROM garments g"
        " JOIN garment_types t ON t.code = g.type_code"
        " WHERE g.status = 'laundry' ORDER BY g.laundry_since, g.code"
    ):
        age = days_between(str(row["laundry_since"]), day)
        if age > int(row["laundry_cycle_days"]):
            entry = _decorate_garment(store, row)
            entry["days_in_laundry"] = age
            laundry_overdue.append(entry)
    near_limit = [
        _decorate_garment(store, row)
        for row in store.all(
            "SELECT g.* FROM garments g"
            " JOIN garment_types t ON t.code = g.type_code"
            " WHERE g.status IN ('in-stock', 'issued', 'laundry')"
            " AND t.max_washes - g.wash_count <= ?"
            " ORDER BY g.code",
            (WASH_LIMIT_WARNING,),
        )
    ]
    low_stock = []
    for garment_type in list_types(store):
        minimum = int(garment_type["min_stock_per_size"])
        if minimum == 0:
            continue
        for size, statuses in garment_type["stock_by_size"].items():
            if statuses.get("in-stock", 0) < minimum:
                low_stock.append(
                    {
                        "type_code": garment_type["code"],
                        "size": size,
                        "in_stock": statuses.get("in-stock", 0),
                        "min_stock_per_size": minimum,
                    }
                )
    return {
        "as_of": day,
        "overdue_issues": overdue,
        "laundry_overdue": laundry_overdue,
        "near_wash_limit": near_limit,
        "low_stock": low_stock,
        "due_count": len(overdue) + len(laundry_overdue) + len(low_stock),
    }


def uniform_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    types = list_types(store)
    garments = store.all("SELECT * FROM garments")
    issues = store.all("SELECT * FROM garment_issues")
    by_status = {
        status: sum(1 for g in garments if g["status"] == status)
        for status in GARMENT_STATUSES
    }
    charges_outstanding = sum(
        int(i["charge_cents"]) for i in issues if i["status"] == "charged"
    )
    charges_waived = sum(
        int(i["charge_cents"]) for i in issues if i["status"] == "waived"
    )
    returned = [i for i in issues if i["returned_on"] is not None]
    damaged_or_lost = [
        i for i in returned if i["return_condition"] in ("damaged", "lost")
    ]
    return {
        "as_of": day,
        "garment_types": len(types),
        "garments": len(garments),
        "garments_by_status": by_status,
        "issues_out": sum(1 for i in issues if i["status"] == "out"),
        "issues_overdue": sum(
            1 for i in issues if i["status"] == "out" and str(i["due_back_on"]) < day
        ),
        "returns": len(returned),
        "damaged_or_lost_percent": percent(len(damaged_or_lost), len(returned)),
        "charges_outstanding_cents": charges_outstanding,
        "charges_outstanding": format_money(charges_outstanding),
        "charges_waived_cents": charges_waived,
        "total_washes": sum(int(g["wash_count"]) for g in garments),
    }
