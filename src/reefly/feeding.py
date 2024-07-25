"""Feeding plans, feed stock and feeding events.

A feeding plan ties a tank (or a single specimen group) to a feed item
on a repeating schedule: every N days, a ration in grams, optionally
scaled to the tank's resident bioload. Recording a feeding consumes
stock, refuses expired or insufficient stock, and warns when the ration
deviates far from the plan. Plans can be paused (fasting, treatment,
water-quality incidents) and resumed; the due list surfaces plans whose
next feeding is today or overdue, and the stock report flags low and
expiring feed before it becomes a welfare problem.

Daily plans may declare fasting weekdays (many species do better with
one or two fast days a week): the schedule skips them and feeding on
one is refused. Feeding is also refused while a critical ammonia or
nitrite alert is live on the tank -- adding food to a nitrogen spike
makes it worse -- unless a senior keeper, manager or vet-tech records
an override reason, which is stored on the event. A plan left overdue
past the escalation threshold spawns an urgent keeper task through
the ``escalate-overdue`` sweep (once per missed stretch). The
compliance report compares scheduled against recorded feedings, and
the ration suggestion is temperature-adjusted from the tank's latest
water test (Q10-style metabolic scaling around the tank's range
midpoint).
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import keepers as keepers_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.values import (
    median,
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
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# Live critical alerts on these parameters block feeding outright.
BLOCKING_PARAMETERS = ("ammonia", "nitrite")
# Who may override the water-quality feeding block.
OVERRIDE_ROLES = ("senior-keeper", "manager", "vet-tech")
# Days overdue before a missed feeding escalates to a keeper task.
ESCALATION_THRESHOLD_DAYS = 3


def _parse_fasting(value: str | None) -> str:
    """Normalise ``"mon,thu"`` to a sorted csv of weekday numbers."""
    if not value:
        return ""
    days: set[int] = set()
    for part in value.split(","):
        name = part.strip().lower()
        if name not in WEEKDAY_NAMES:
            raise ValidationError(
                f"fasting weekday {part!r} is not one of"
                f" {', '.join(WEEKDAY_NAMES)}",
                code="invalid_fasting_weekday",
            )
        days.add(WEEKDAY_NAMES.index(name))
    if len(days) >= 7:
        raise ValidationError(
            "a plan cannot fast every day of the week",
            code="fasting_every_day",
        )
    return ",".join(str(day) for day in sorted(days))


def _fasting_set(plan: Row) -> set[int]:
    raw = str(plan.get("fasting_weekdays") or "")
    return {int(part) for part in raw.split(",") if part != ""}


def fasting_names(plan: Row) -> list[str]:
    return [WEEKDAY_NAMES[day] for day in sorted(_fasting_set(plan))]


def _next_due(fasting: set[int], interval_days: int, after: date) -> date:
    """First due date strictly after ``after``, skipping fasting days."""
    due = after + timedelta(days=interval_days)
    while due.weekday() in fasting:
        due += timedelta(days=1)
    return due


def _first_due(fasting: set[int], starts: date) -> date:
    due = starts
    while due.weekday() in fasting:
        due += timedelta(days=1)
    return due


def blocking_alerts(store: Store, tank_code: str) -> list[Row]:
    """Live critical nitrogen alerts that block feeding a tank."""
    return store.all(
        "SELECT id, parameter, severity, status FROM water_alerts"
        " WHERE tank_code = ? AND severity = 'critical'"
        " AND status IN ('open', 'acknowledged')"
        " AND parameter IN ('ammonia', 'nitrite') ORDER BY id",
        (tank_code,),
    )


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
    latest = store.one(
        "SELECT temperature_c FROM water_tests WHERE tank_code = ?"
        " AND temperature_c IS NOT NULL ORDER BY tested_at DESC, id DESC"
        " LIMIT 1",
        (tank["code"],),
    )
    temperature = float(latest["temperature_c"]) if latest else None
    midpoint = (float(tank["temp_min_c"]) + float(tank["temp_max_c"])) / 2
    if temperature is None:
        factor = 1.0
    else:
        # Q10 metabolic scaling, clamped so a stray reading cannot
        # halve or double the ration on its own.
        factor = min(1.6, max(0.5, 2 ** ((temperature - midpoint) / 10)))
    return {
        "tank_code": tank["code"],
        "bioload_kg": round(tanks_mod.resident_bioload_kg(store, str(tank["code"])), 3),
        "suggested_grams_per_day": round(total, 1),
        "latest_temperature_c": temperature,
        "temperature_factor": round(factor, 3),
        "adjusted_grams_per_day": round(total * factor, 1),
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
    fasting_weekdays: str | None = None,
    notes: str = "",
) -> Row:
    fasting = _parse_fasting(fasting_weekdays)
    if fasting and interval_days != 1:
        raise ValidationError(
            "fasting weekdays only make sense on a daily plan"
            f" (interval_days={interval_days})",
            code="fasting_needs_daily",
        )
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
            " fasting_weekdays, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                specimen["code"] if specimen else None,
                feed["code"],
                ration_grams,
                interval_days,
                starts,
                _first_due(
                    {int(d) for d in fasting.split(",") if d},
                    date.fromisoformat(starts),
                ).isoformat(),
                fasting,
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
    override_by: str | None = None,
    override_reason: str = "",
) -> Row:
    fed = parse_date(fed_on, "fed_on") if fed_on else today_iso()
    notes = optional_text(notes, "notes")
    override_reason = optional_text(override_reason, "override_reason", max_len=300)
    if override_by and not override_reason:
        raise ValidationError(
            "a feeding override needs a reason saying why feeding"
            " cannot wait for the water to clear",
            code="override_reason_required",
        )
    if override_reason and not override_by:
        raise ValidationError(
            "a feeding override reason needs the keeper overriding",
            code="override_keeper_required",
        )
    with store.mutate(actor) as conn:
        plan = _plan_row(store, plan_id)
        if plan["status"] != "active":
            raise ConflictError(
                f"plan {plan_id} is {plan['status']}; resume it before feeding",
                code="plan_not_active",
            )
        if date.fromisoformat(fed).weekday() in _fasting_set(plan):
            raise ConflictError(
                f"plan {plan_id} fasts on"
                f" {WEEKDAY_NAMES[date.fromisoformat(fed).weekday()]}s;"
                f" {fed} is a fasting day",
                code="fasting_day",
            )
        blockers = blocking_alerts(store, str(plan["tank_code"]))
        override_keeper = None
        if blockers:
            names = ", ".join(f"{b['parameter']} alert #{b['id']}" for b in blockers)
            if not override_by:
                raise ConflictError(
                    f"tank {plan['tank_code']} has a live critical"
                    f" {names}; feeding would worsen the nitrogen spike"
                    " -- resolve the alert or record a senior override",
                    code="water_alert_block",
                )
            override_keeper = keepers_mod.require_active_keeper(
                store, override_by, "override a feeding block"
            )
            if override_keeper["role"] not in OVERRIDE_ROLES:
                raise ConflictError(
                    f"overriding a feeding block needs one of"
                    f" {', '.join(OVERRIDE_ROLES)}, not a"
                    f" {override_keeper['role']}",
                    code="override_senior_required",
                )
        elif override_by:
            override_keeper = keepers_mod.require_active_keeper(
                store, override_by, "override a feeding block"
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
            " grams, fed_on, fed_by, deviation_percent, notes,"
            " override_reason, override_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                plan["tank_code"],
                feed["code"],
                amount,
                fed,
                actor,
                deviation,
                notes,
                override_reason if blockers else "",
                override_keeper["code"] if blockers and override_keeper else None,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        next_due = _next_due(
            _fasting_set(plan),
            int(plan["interval_days"]),
            date.fromisoformat(fed),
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
            f" ({deviation:+.1f}% vs ration)"
            + (
                f"; water-alert override by {override_keeper['code']}:"
                f" {override_reason}"
                if blockers and override_keeper
                else ""
            ),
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
        row["fasting_weekdays"] = fasting_names(row)
        row["escalated"] = bool(
            row.get("missed_escalation_task_id")
            and row.get("last_escalated_on")
            and str(row["last_escalated_on"]) >= str(row["next_due_on"])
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


def escalate_overdue(
    store: Store,
    actor: str,
    *,
    as_of: str | None = None,
    threshold_days: int = ESCALATION_THRESHOLD_DAYS,
) -> list[Row]:
    """Spawn an urgent keeper task per plan overdue past the threshold.

    One task per missed stretch: a plan already escalated for its
    current ``next_due_on`` is skipped until it is fed (which moves
    the due date past the escalation) and slips again.
    """
    threshold_days = validate_int(
        threshold_days, "threshold_days", minimum=1, maximum=90
    )
    reference = parse_date(as_of, "as_of") if as_of else today_iso()
    reference_day = date.fromisoformat(reference)
    candidates = []
    for plan in list_plans(store, status="active"):
        overdue = (reference_day - date.fromisoformat(str(plan["next_due_on"]))).days
        if overdue < threshold_days:
            continue
        if plan.get("last_escalated_on") and str(plan["last_escalated_on"]) >= str(
            plan["next_due_on"]
        ):
            continue
        plan["days_overdue"] = overdue
        candidates.append(plan)
    escalated: list[Row] = []
    for plan in candidates:
        task = keepers_mod.create_task(
            store,
            actor,
            title=(
                f"Missed feeding: plan #{plan['id']} {plan['feed_code']}"
                f" in {plan['tank_code']} overdue"
                f" {plan['days_overdue']} day(s)"
            ),
            kind="feeding",
            priority="urgent",
            tank_code=str(plan["tank_code"]),
            due_on=reference,
            notes=(
                f"Feeding plan #{plan['id']} was due"
                f" {plan['next_due_on']} and is"
                f" {plan['days_overdue']} day(s) overdue; feed or"
                " pause the plan with a reason."
            ),
        )
        with store.mutate(actor) as conn:
            conn.execute(
                "UPDATE feeding_plans SET missed_escalation_task_id = ?,"
                " last_escalated_on = ?, updated_at = ? WHERE id = ?",
                (task["id"], reference, now_iso(), plan["id"]),
            )
            store.audit(
                conn,
                actor,
                "feeding_escalate",
                "tank",
                str(plan["tank_code"]),
                f"plan #{plan['id']} overdue {plan['days_overdue']} day(s);"
                f" urgent task #{task['id']} raised",
            )
        row = _plan_row(store, int(plan["id"]))
        row["days_overdue"] = plan["days_overdue"]
        row["task_id"] = task["id"]
        escalated.append(row)
    return escalated


def _expected_feedings(plan: Row, window_start: date, window_end: date) -> int:
    """Scheduled feedings in the window, from the plan's own cadence.

    Counts due dates anchored on ``starts_on`` stepping by
    ``interval_days`` and skipping fasting weekdays. Paused stretches
    are not subtracted (the plan keeps no pause history), so treat
    adherence as a signal to investigate, not a verdict.
    """
    fasting = _fasting_set(plan)
    interval = int(plan["interval_days"])
    day = date.fromisoformat(str(plan["starts_on"]))
    count = 0
    while day <= window_end:
        if day >= window_start and day.weekday() not in fasting:
            count += 1
        day = _next_due(fasting, interval, day)
    return count


def compliance_report(store: Store, *, days: int = 30, as_of: str | None = None) -> Row:
    """Scheduled vs recorded feedings per plan over a trailing window."""
    days = validate_int(days, "days", minimum=1, maximum=365)
    reference = parse_date(as_of, "as_of") if as_of else today_iso()
    window_end = date.fromisoformat(reference)
    window_start = window_end - timedelta(days=days - 1)
    rows: list[Row] = []
    total_expected = 0
    total_actual = 0
    for plan in list_plans(store):
        if plan["status"] == "ended":
            continue
        expected = _expected_feedings(plan, window_start, window_end)
        events = store.all(
            "SELECT grams, deviation_percent, fed_on FROM feeding_events"
            " WHERE plan_id = ? AND fed_on >= ? AND fed_on <= ?"
            " ORDER BY fed_on, id",
            (plan["id"], window_start.isoformat(), reference),
        )
        actual = len(events)
        total_expected += expected
        total_actual += actual
        deviations = [float(e["deviation_percent"]) for e in events]
        overdue = (
            max(0, (window_end - date.fromisoformat(str(plan["next_due_on"]))).days)
            if plan["status"] == "active"
            else 0
        )
        rows.append(
            {
                "plan_id": plan["id"],
                "tank_code": plan["tank_code"],
                "feed_code": plan["feed_code"],
                "status": plan["status"],
                "fasting_weekdays": fasting_names(plan),
                "expected": expected,
                "actual": actual,
                "adherence_percent": (
                    round(100.0 * actual / expected, 1) if expected else None
                ),
                "total_grams": round(sum(float(e["grams"]) for e in events), 1),
                "mean_deviation_percent": (
                    round(sum(deviations) / len(deviations), 1) if deviations else None
                ),
                "last_fed_on": plan["last_fed_on"],
                "next_due_on": plan["next_due_on"],
                "days_overdue": overdue,
            }
        )
    rows.sort(
        key=lambda r: (
            r["adherence_percent"] is None,
            r["adherence_percent"] if r["adherence_percent"] is not None else 0,
            r["plan_id"],
        )
    )
    overdue_days = [int(r["days_overdue"]) for r in rows if r["days_overdue"]]
    return {
        "as_of": reference,
        "window_days": days,
        "window_start": window_start.isoformat(),
        "plans": rows,
        "expected_total": total_expected,
        "actual_total": total_actual,
        "adherence_percent": (
            round(100.0 * total_actual / total_expected, 1) if total_expected else None
        ),
        "overdue_plans": len(overdue_days),
        "median_days_overdue": median(overdue_days),
    }
