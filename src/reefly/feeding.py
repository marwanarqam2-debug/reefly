"""Feeding plans, feed stock and feeding events.

A feeding plan ties a tank (or a single specimen group) to a feed item
on a repeating schedule: every N days, a ration in grams, optionally
scaled to the tank's resident bioload. Recording a feeding consumes
stock, refuses expired or insufficient stock, and warns when the ration
deviates far from the plan. Plans can be paused (fasting, treatment,
water-quality incidents) and resumed; the due list surfaces plans whose
next feeding is today or overdue, and the stock report flags low and
expiring feed before it becomes a welfare problem.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.specimens import get_specimen
from reefly.store import Row, Store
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

FEED_KINDS = ("pellet", "flake", "frozen", "live", "gel", "vegetable", "supplement")
PLAN_STATUSES = ("active", "paused", "ended")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
# Suggested daily ration as a percentage of resident bioload, by diet.
# Used only to sanity-check plan rations, never to override a keeper.
DIET_RATION_PERCENT = {
    "herbivore": 3.0,
    "carnivore": 2.0,
    "omnivore": 2.5,
    "planktivore": 4.0,
    "detritivore": 1.5,
}
LOW_STOCK_DAYS = 7
EXPIRY_WARNING_DAYS = 14


def get_feed(store: Store, code: str) -> Row:
    code = validate_code(code, "feed code")
    row = store.one("SELECT * FROM feed_items WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"feed item {code} does not exist", code="feed_not_found")
    return row


def create_feed(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    stock_grams: float = 0,
    reorder_grams: float = 0,
    expires_on: str | None = None,
    supplier: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "feed code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, FEED_KINDS, "kind")
    stock_grams = validate_float(stock_grams, "stock_grams", minimum=0, maximum=1e9)
    reorder_grams = validate_float(
        reorder_grams, "reorder_grams", minimum=0, maximum=1e9
    )
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    supplier = optional_text(supplier, "supplier", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM feed_items WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"feed item {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO feed_items (code, name, kind, stock_grams,"
            " reorder_grams, expires_on, supplier, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                stock_grams,
                reorder_grams,
                expires,
                supplier,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn, actor, "create", "feed", code, f"{kind} stock {stock_grams:g}g"
        )
    return get_feed(store, code)


def list_feeds(store: Store, *, kind: str | None = None) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, FEED_KINDS, "kind"))
    sql = "SELECT * FROM feed_items"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    today = date.today()
    for row in rows:
        row["low_stock"] = float(row["stock_grams"]) <= float(row["reorder_grams"])
        expires = row["expires_on"]
        row["days_to_expiry"] = (
            (date.fromisoformat(str(expires)) - today).days if expires else None
        )
        row["expired"] = bool(expires and date.fromisoformat(str(expires)) < today)
    return rows


def restock_feed(
    store: Store,
    actor: str,
    code: str,
    *,
    grams: float,
    expires_on: str | None = None,
    supplier: str = "",
) -> Row:
    grams = validate_float(grams, "grams", minimum=0.001, maximum=1e9)
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    supplier = optional_text(supplier, "supplier", max_len=120)
    with store.mutate(actor) as conn:
        feed = get_feed(store, code)
        conn.execute(
            "UPDATE feed_items SET stock_grams = stock_grams + ?,"
            " expires_on = COALESCE(?, expires_on),"
            " supplier = CASE WHEN ? != '' THEN ? ELSE supplier END,"
            " updated_at = ? WHERE code = ?",
            (grams, expires, supplier, supplier, now_iso(), feed["code"]),
        )
        store.audit(
            conn,
            actor,
            "restock",
            "feed",
            str(feed["code"]),
            f"+{grams:g}g" + (f" expires {expires}" if expires else ""),
        )
    return get_feed(store, code)


def _plan_row(store: Store, plan_id: int) -> Row:
    row = store.one("SELECT * FROM feeding_plans WHERE id = ?", (plan_id,))
    if row is None:
        raise NotFoundError(
            f"feeding plan {plan_id} does not exist", code="plan_not_found"
        )
    return row


def suggested_ration_grams(store: Store, tank_code: str) -> Row:
    """Diet-weighted ration suggestion from the tank's resident bioload."""
    tank = tanks_mod.get_tank(store, tank_code)
    residents = store.all(
        "SELECT s.diet AS diet, SUM(s.bioload_kg * sp.quantity) AS kg"
        " FROM specimens sp JOIN species s ON s.code = sp.species_code"
        " WHERE sp.tank_code = ? AND sp.status IN ('resident', 'quarantine')"
        " GROUP BY s.diet",
        (tank["code"],),
    )
    breakdown = []
    total = 0.0
    for row in residents:
        kg = float(row["kg"] or 0)
        rate = DIET_RATION_PERCENT.get(str(row["diet"]), 2.5)
        grams = kg * 1000.0 * rate / 100.0
        total += grams
        breakdown.append(
            {
                "diet": row["diet"],
                "bioload_kg": round(kg, 3),
                "ration_percent": rate,
                "grams_per_day": round(grams, 1),
            }
        )
    return {
        "tank_code": tank["code"],
        "bioload_kg": round(tanks_mod.resident_bioload_kg(store, str(tank["code"])), 3),
        "suggested_grams_per_day": round(total, 1),
        "breakdown": breakdown,
    }


def create_plan(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    feed_code: str,
    ration_grams: float,
    interval_days: int = 1,
    specimen_code: str | None = None,
    starts_on: str | None = None,
    notes: str = "",
) -> Row:
    ration_grams = validate_float(
        ration_grams, "ration_grams", minimum=0.001, maximum=1e7
    )
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=90)
    starts = parse_date(starts_on, "starts_on") if starts_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] in ("maintenance", "decommissioned"):
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']}; no feeding plan",
                code="tank_not_feeding",
            )
        feed = get_feed(store, feed_code)
        specimen = None
        if specimen_code:
            specimen = get_specimen(store, specimen_code)
            if specimen["tank_code"] != tank["code"]:
                raise ConflictError(
                    f"specimen {specimen['code']} does not live in" f" {tank['code']}",
                    code="specimen_not_in_tank",
                )
            if specimen["status"] not in ("resident", "quarantine"):
                raise ConflictError(
                    f"specimen {specimen['code']} is {specimen['status']}",
                    code="specimen_not_resident",
                )
        duplicate = conn.execute(
            "SELECT id FROM feeding_plans WHERE tank_code = ?"
            " AND feed_code = ? AND status != 'ended'"
            " AND specimen_code IS ?",
            (tank["code"], feed["code"], specimen["code"] if specimen else None),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"an open plan already feeds {feed['code']} in"
                f" {tank['code']} (plan #{duplicate[0]})",
                code="duplicate_plan",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO feeding_plans (tank_code, specimen_code, feed_code,"
            " ration_grams, interval_days, status, starts_on, next_due_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
            (
                tank["code"],
                specimen["code"] if specimen else None,
                feed["code"],
                ration_grams,
                interval_days,
                starts,
                starts,
                notes,
                stamp,
                stamp,
            ),
        )
        plan_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "plan_create",
            "tank",
            str(tank["code"]),
            f"plan #{plan_id}: {ration_grams:g}g {feed['code']}"
            f" every {interval_days}d",
        )
    return _plan_row(store, plan_id)


def list_plans(
    store: Store, *, tank_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PLAN_STATUSES, "status"))
    sql = "SELECT * FROM feeding_plans"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY next_due_on, id"
    return store.all(sql, tuple(params))


def set_plan_status(
    store: Store, actor: str, plan_id: int, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, PLAN_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        plan = _plan_row(store, plan_id)
        current = str(plan["status"])
        if status == current:
            raise ConflictError(f"plan {plan_id} is already {status}", code="no_change")
        if status not in PLAN_TRANSITIONS[current]:
            raise ConflictError(
                f"plan cannot go from {current} to {status}",
                code="invalid_transition",
            )
        # Resuming a paused plan makes it due today rather than leaving
        # a stale overdue date that would look like missed feedings.
        next_due = today_iso() if status == "active" else plan["next_due_on"]
        conn.execute(
            "UPDATE feeding_plans SET status = ?, next_due_on = ?,"
            " updated_at = ? WHERE id = ?",
            (status, next_due, now_iso(), plan_id),
        )
        store.audit(
            conn,
            actor,
            "plan_status",
            "tank",
            str(plan["tank_code"]),
            f"plan #{plan_id} {current} -> {status}"
            + (f": {reason}" if reason else ""),
        )
    return _plan_row(store, plan_id)


def record_feeding(
    store: Store,
    actor: str,
    plan_id: int,
    *,
    grams: float | None = None,
    fed_on: str | None = None,
    notes: str = "",
) -> Row:
    fed = parse_date(fed_on, "fed_on") if fed_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        plan = _plan_row(store, plan_id)
        if plan["status"] != "active":
            raise ConflictError(
                f"plan {plan_id} is {plan['status']}; resume it before feeding",
                code="plan_not_active",
            )
        amount = (
            validate_float(grams, "grams", minimum=0.001, maximum=1e7)
            if grams is not None
            else float(plan["ration_grams"])
        )
        feed = get_feed(store, str(plan["feed_code"]))
        # Cold chain: quarantined stored stock blocks the pool.
        from reefly import coldchain as coldchain_mod

        coldchain_mod.assert_feed_usable(store, str(feed["code"]))
        if feed["expires_on"] and str(feed["expires_on"]) < fed:
            raise ConflictError(
                f"feed {feed['code']} expired on {feed['expires_on']};"
                " do not feed expired stock",
                code="feed_expired",
            )
        if float(feed["stock_grams"]) < amount:
            raise ConflictError(
                f"feed {feed['code']} has {float(feed['stock_grams']):g}g"
                f" in stock, feeding needs {amount:g}g",
                code="insufficient_stock",
            )
        last = store.scalar(
            "SELECT MAX(fed_on) FROM feeding_events WHERE plan_id = ?",
            (plan_id,),
        )
        if last and fed < str(last):
            raise ValidationError(
                f"fed_on {fed} is before the last feeding {last}",
                code="date_before_last",
            )
        deviation = percent(
            amount - float(plan["ration_grams"]), float(plan["ration_grams"])
        )
        conn.execute(
            "UPDATE feed_items SET stock_grams = stock_grams - ?,"
            " updated_at = ? WHERE code = ?",
            (amount, now_iso(), feed["code"]),
        )
        cursor = conn.execute(
            "INSERT INTO feeding_events (plan_id, tank_code, feed_code,"
            " grams, fed_on, fed_by, deviation_percent, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                plan["tank_code"],
                feed["code"],
                amount,
                fed,
                actor,
                deviation,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        next_due = (
            date.fromisoformat(fed) + timedelta(days=int(plan["interval_days"]))
        ).isoformat()
        conn.execute(
            "UPDATE feeding_plans SET next_due_on = ?, last_fed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (next_due, fed, now_iso(), plan_id),
        )
        store.audit(
            conn,
            actor,
            "feeding",
            "tank",
            str(plan["tank_code"]),
            f"plan #{plan_id}: {amount:g}g {feed['code']} on {fed}"
            f" ({deviation:+.1f}% vs ration)",
        )
    row = store.one("SELECT * FROM feeding_events WHERE id = ?", (event_id,)) or {}
    row["next_due_on"] = next_due
    row["stock_remaining_grams"] = float(
        get_feed(store, str(plan["feed_code"]))["stock_grams"]
    )
    row["deviation_warning"] = abs(deviation) >= 50.0
    return row


def due_plans(store: Store, *, on: str | None = None) -> list[Row]:
    reference = date.fromisoformat(on or today_iso())
    rows = store.all(
        "SELECT p.*, f.stock_grams, f.expires_on FROM feeding_plans p"
        " JOIN feed_items f ON f.code = p.feed_code"
        " WHERE p.status = 'active' AND p.next_due_on <= ?"
        " ORDER BY p.next_due_on, p.id",
        (reference.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (
            reference - date.fromisoformat(str(row["next_due_on"]))
        ).days
        row["stock_covers_ration"] = float(row["stock_grams"]) >= float(
            row["ration_grams"]
        )
    return rows


def feeding_history(
    store: Store, *, tank_code: str | None = None, limit: int = 50
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    sql = "SELECT * FROM feeding_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY fed_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def stock_report(store: Store, *, on: str | None = None) -> Row:
    """Low-stock and expiring feed, with days of cover at planned use."""
    reference = date.fromisoformat(on or today_iso())
    daily_use: dict[str, float] = {}
    for plan in list_plans(store, status="active"):
        code = str(plan["feed_code"])
        daily_use[code] = daily_use.get(code, 0.0) + float(plan["ration_grams"]) / int(
            plan["interval_days"]
        )
    items = []
    for feed in list_feeds(store):
        use = daily_use.get(str(feed["code"]), 0.0)
        cover = round(float(feed["stock_grams"]) / use, 1) if use > 0 else None
        items.append(
            {
                "code": feed["code"],
                "name": feed["name"],
                "kind": feed["kind"],
                "stock_grams": feed["stock_grams"],
                "reorder_grams": feed["reorder_grams"],
                "daily_use_grams": round(use, 2),
                "days_of_cover": cover,
                "low_stock": feed["low_stock"]
                or (cover is not None and cover < LOW_STOCK_DAYS),
                "expires_on": feed["expires_on"],
                "days_to_expiry": (
                    (date.fromisoformat(str(feed["expires_on"])) - reference).days
                    if feed["expires_on"]
                    else None
                ),
                "expiring_soon": bool(
                    feed["expires_on"]
                    and 0
                    <= (date.fromisoformat(str(feed["expires_on"])) - reference).days
                    <= EXPIRY_WARNING_DAYS
                ),
                "expired": bool(
                    feed["expires_on"]
                    and date.fromisoformat(str(feed["expires_on"])) < reference
                ),
            }
        )
    return {
        "as_of": reference.isoformat(),
        "items": items,
        "low_stock_count": sum(1 for i in items if i["low_stock"]),
        "expiring_count": sum(1 for i in items if i["expiring_soon"]),
        "expired_count": sum(1 for i in items if i["expired"]),
    }
