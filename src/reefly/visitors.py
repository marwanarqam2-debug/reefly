"""Visitor operations: tickets, memberships, admissions, groups.

The public side of the aquarium. Ticket types carry a category and a
validity window; selling freezes the unit price and any member
discount onto the sale so later price changes never rewrite history.
Members belong to a plan that fixes duration, household size, guest
passes and the ticket discount; admission checks the membership is
live on the day, and guests beyond the household consume passes.
Every admission (ticket, member, guest pass, group, complimentary)
counts against the day's capacity, which is the summed visitor
capacity of open exhibits. Group bookings move enquiry -> confirmed
(only once the deposit is covered) -> checked-in -> completed, with
deposit refunds on cancellation that shrink as the visit approaches.
All money movement -- sales, membership fees, deposits, refunds --
lands in one payments ledger so revenue reporting is a single sum.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.values import (
    format_money,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

TICKET_CATEGORIES = (
    "adult",
    "child",
    "senior",
    "student",
    "member-guest",
    "carer",
)
SALE_CHANNELS = ("walkup", "online", "box-office", "group", "partner")
PAYMENT_METHODS = ("cash", "card", "online", "transfer", "comp")
MEMBER_STATUSES = ("active", "lapsed", "suspended", "cancelled")
GROUP_STATUSES = (
    "enquiry",
    "confirmed",
    "checked-in",
    "completed",
    "cancelled",
    "no-show",
)
GROUP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enquiry": ("confirmed", "cancelled"),
    "confirmed": ("checked-in", "cancelled", "no-show"),
    "checked-in": ("completed",),
    "completed": (),
    "cancelled": (),
    "no-show": (),
}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Share of the group total due as a deposit before confirmation.
DEPOSIT_PERCENT = 20


def _money(value: str | None, field: str, *, default: int | None = None) -> int:
    if value is None:
        if default is None:
            raise ValidationError(f"{field} is required", code="money_required")
        return default
    cents = parse_money_cents(value, field)
    if cents < 0:
        raise ValidationError(f"{field} must not be negative")
    return cents


def _payment(
    store: Store,
    conn: object,
    *,
    kind: str,
    amount_cents: int,
    reference: str,
    on: str,
    method: str,
    actor: str,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO payments (kind, amount_cents, reference, paid_on,"
        " method, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (kind, amount_cents, reference, on, method, actor, now_iso()),
    )
    store.audit(
        conn,  # type: ignore[arg-type]
        actor,
        "payment",
        "payment",
        reference,
        f"{kind} {format_money(amount_cents)} via {method} on {on}",
    )


# -- ticket types -------------------------------------------------------


def get_ticket_type(store: Store, code: str) -> Row:
    code = validate_code(code, "ticket type code")
    row = store.one("SELECT * FROM ticket_types WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"ticket type {code} does not exist", code="ticket_type_not_found"
        )
    return row


def create_ticket_type(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    price: str,
    valid_days: int = 1,
    notes: str = "",
) -> Row:
    code = validate_code(code, "ticket type code")
    name = validate_text(name, "name")
    category = validate_choice(category, TICKET_CATEGORIES, "category")
    price_cents = _money(price, "price")
    valid_days = validate_int(valid_days, "valid_days", minimum=1, maximum=365)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM ticket_types WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"ticket type {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO ticket_types (code, name, category, price_cents,"
            " valid_days, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (code, name, category, price_cents, valid_days, notes, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "create",
            "ticket_type",
            code,
            f"{category} {format_money(price_cents)} valid {valid_days}d",
        )
    return ticket_type_summary(store, code)


def ticket_type_summary(store: Store, code: str) -> Row:
    row = get_ticket_type(store, code)
    row["price"] = format_money(int(row["price_cents"]))
    row["sold_quantity"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(quantity), 0) FROM ticket_sales"
            " WHERE ticket_type_code = ? AND status != 'refunded'",
            (row["code"],),
        )
        or 0
    )
    row["revenue_cents"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(total_cents - refund_cents), 0)"
            " FROM ticket_sales WHERE ticket_type_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["revenue"] = format_money(row["revenue_cents"])
    return row


def list_ticket_types(
    store: Store, *, status: str | None = None, category: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, TICKET_CATEGORIES, "category"))
    sql = "SELECT * FROM ticket_types"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category, price_cents, code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["price"] = format_money(int(row["price_cents"]))
    return rows


def set_ticket_type_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, ("active", "retired"), "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = get_ticket_type(store, code)
        if row["status"] == status:
            raise ConflictError(
                f"ticket type {row['code']} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE ticket_types SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), row["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "ticket_type",
            str(row["code"]),
            f"{row['status']} -> {status}" + (f": {reason}" if reason else ""),
        )
    return ticket_type_summary(store, code)


def update_ticket_price(
    store: Store, actor: str, code: str, *, price: str, reason: str = ""
) -> Row:
    """Change the shelf price; existing sales keep their frozen price."""
    price_cents = _money(price, "price")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = get_ticket_type(store, code)
        if int(row["price_cents"]) == price_cents:
            raise ConflictError("price is unchanged", code="no_change")
        conn.execute(
            "UPDATE ticket_types SET price_cents = ?, updated_at = ?" " WHERE code = ?",
            (price_cents, now_iso(), row["code"]),
        )
        store.audit(
            conn,
            actor,
            "price",
            "ticket_type",
            str(row["code"]),
            f"{format_money(int(row['price_cents']))} ->"
            f" {format_money(price_cents)}" + (f": {reason}" if reason else ""),
        )
    return ticket_type_summary(store, code)


# -- membership plans and members ---------------------------------------


def get_plan(store: Store, code: str) -> Row:
    code = validate_code(code, "membership plan code")
    row = store.one("SELECT * FROM membership_plans WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"membership plan {code} does not exist", code="plan_not_found"
        )
    return row


def create_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    price: str,
    duration_days: int = 365,
    max_household: int = 2,
    guest_passes: int = 0,
    ticket_discount_percent: int = 0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "membership plan code")
    name = validate_text(name, "name")
    price_cents = _money(price, "price")
    duration_days = validate_int(
        duration_days, "duration_days", minimum=1, maximum=3650
    )
    max_household = validate_int(max_household, "max_household", minimum=1, maximum=20)
    guest_passes = validate_int(guest_passes, "guest_passes", minimum=0, maximum=100)
    ticket_discount_percent = validate_int(
        ticket_discount_percent,
        "ticket_discount_percent",
        minimum=0,
        maximum=100,
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM membership_plans WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"plan {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO membership_plans (code, name, price_cents,"
            " duration_days, max_household, guest_passes,"
            " ticket_discount_percent, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                name,
                price_cents,
                duration_days,
                max_household,
                guest_passes,
                ticket_discount_percent,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "membership_plan",
            code,
            f"{format_money(price_cents)} for {duration_days}d,"
            f" household {max_household}, {guest_passes} guest passes,"
            f" {ticket_discount_percent}% ticket discount",
        )
    return plan_summary(store, code)


def plan_summary(store: Store, code: str) -> Row:
    row = get_plan(store, code)
    row["price"] = format_money(int(row["price_cents"]))
    row["active_members"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM members WHERE plan_code = ?" " AND status = 'active'",
            (row["code"],),
        )
        or 0
    )
    row["total_members"] = int(
        store.scalar("SELECT COUNT(*) FROM members WHERE plan_code = ?", (row["code"],))
        or 0
    )
    return row


def list_plans(store: Store, *, status: str | None = None) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM membership_plans"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY price_cents, code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["price"] = format_money(int(row["price_cents"]))
    return rows


def set_plan_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, ("active", "retired"), "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = get_plan(store, code)
        if row["status"] == status:
            raise ConflictError(
                f"plan {row['code']} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE membership_plans SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), row["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "membership_plan",
            str(row["code"]),
            f"{row['status']} -> {status}" + (f": {reason}" if reason else ""),
        )
    return plan_summary(store, code)


def get_member(store: Store, code: str) -> Row:
    code = validate_code(code, "member code")
    row = store.one("SELECT * FROM members WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"member {code} does not exist", code="member_not_found")
    return row


def _member_live_on(member: Row, on: date) -> bool:
    return (
        member["status"] == "active"
        and date.fromisoformat(str(member["joined_on"])) <= on
        and on <= date.fromisoformat(str(member["expires_on"]))
    )


def join_member(
    store: Store,
    actor: str,
    *,
    code: str,
    plan_code: str,
    name: str,
    email: str = "",
    household_size: int = 1,
    joined_on: str | None = None,
    method: str = "card",
    notes: str = "",
) -> Row:
    code = validate_code(code, "member code")
    name = validate_text(name, "name")
    email = optional_text(email, "email", max_len=200).lower()
    if email and not EMAIL_RE.match(email):
        raise ValidationError(f"email looks invalid: {email!r}", code="invalid_email")
    household_size = validate_int(
        household_size, "household_size", minimum=1, maximum=20
    )
    joined = parse_date(joined_on, "joined_on") if joined_on else today_iso()
    method = validate_choice(method, PAYMENT_METHODS, "method")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        plan = get_plan(store, plan_code)
        if plan["status"] != "active":
            raise ConflictError(
                f"plan {plan['code']} is retired and cannot be joined",
                code="plan_retired",
            )
        if household_size > int(plan["max_household"]):
            raise ConflictError(
                f"household of {household_size} exceeds plan"
                f" {plan['code']} limit {plan['max_household']}",
                code="household_too_large",
            )
        if conn.execute("SELECT 1 FROM members WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"member {code} already exists", code="duplicate")
        if email:
            clash = conn.execute(
                "SELECT code FROM members WHERE email = ? AND status = 'active'",
                (email,),
            ).fetchone()
            if clash:
                raise ConflictError(
                    f"email already belongs to active member {clash[0]}",
                    code="duplicate_email",
                )
        expires = (
            date.fromisoformat(joined) + timedelta(days=int(plan["duration_days"]) - 1)
        ).isoformat()
        stamp = now_iso()
        conn.execute(
            "INSERT INTO members (code, plan_code, name, email,"
            " household_size, joined_on, expires_on, status,"
            " guest_passes_remaining, renewals, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, 0, ?, ?, ?)",
            (
                code,
                plan["code"],
                name,
                email,
                household_size,
                joined,
                expires,
                int(plan["guest_passes"]),
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "join",
            "member",
            code,
            f"{name} on {plan['code']} until {expires}",
        )
        _payment(
            store,
            conn,
            kind="membership",
            amount_cents=int(plan["price_cents"]),
            reference=code,
            on=joined,
            method=method,
            actor=actor,
        )
    return member_summary(store, code)


def member_summary(store: Store, code: str, *, on: str | None = None) -> Row:
    row = get_member(store, code)
    plan = get_plan(store, str(row["plan_code"]))
    reference = date.fromisoformat(on or today_iso())
    row["plan_name"] = plan["name"]
    row["ticket_discount_percent"] = int(plan["ticket_discount_percent"])
    row["live"] = _member_live_on(row, reference)
    row["days_until_expiry"] = (
        date.fromisoformat(str(row["expires_on"])) - reference
    ).days
    row["admissions"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM admissions"
            " WHERE member_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["visits"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM admissions WHERE member_code = ?", (row["code"],)
        )
        or 0
    )
    return row


def list_members(
    store: Store,
    *,
    status: str | None = None,
    plan_code: str | None = None,
    expiring_within_days: int | None = None,
    on: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, MEMBER_STATUSES, "status"))
    if plan_code is not None:
        clauses.append("plan_code = ?")
        params.append(str(get_plan(store, plan_code)["code"]))
    if expiring_within_days is not None:
        days = validate_int(
            expiring_within_days, "expiring_within_days", minimum=0, maximum=3650
        )
        reference = date.fromisoformat(on or today_iso())
        clauses.append("status = 'active' AND expires_on BETWEEN ? AND ?")
        params.append(reference.isoformat())
        params.append((reference + timedelta(days=days)).isoformat())
    sql = "SELECT * FROM members"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY expires_on, code"
    return store.all(sql, tuple(params))


def renew_member(
    store: Store,
    actor: str,
    code: str,
    *,
    renewed_on: str | None = None,
    plan_code: str | None = None,
    method: str = "card",
) -> Row:
    """Extend from the later of current expiry and renewal date.

    Renewing early never loses paid days; renewing after a lapse
    restarts from the renewal date. Guest passes top up to the
    (possibly new) plan allowance rather than accumulating forever.
    """
    renewed = parse_date(renewed_on, "renewed_on") if renewed_on else today_iso()
    method = validate_choice(method, PAYMENT_METHODS, "method")
    with store.mutate(actor) as conn:
        member = get_member(store, code)
        if member["status"] in ("cancelled", "suspended"):
            raise ConflictError(
                f"member {member['code']} is {member['status']} and cannot renew",
                code="member_not_renewable",
            )
        plan = (
            get_plan(store, plan_code)
            if plan_code
            else get_plan(store, str(member["plan_code"]))
        )
        if plan["status"] != "active":
            raise ConflictError(f"plan {plan['code']} is retired", code="plan_retired")
        if int(member["household_size"]) > int(plan["max_household"]):
            raise ConflictError(
                f"household {member['household_size']} exceeds plan"
                f" {plan['code']} limit {plan['max_household']}",
                code="household_too_large",
            )
        base = max(
            date.fromisoformat(str(member["expires_on"])),
            date.fromisoformat(renewed) - timedelta(days=1),
        )
        expires = (base + timedelta(days=int(plan["duration_days"]))).isoformat()
        passes = max(int(member["guest_passes_remaining"]), int(plan["guest_passes"]))
        conn.execute(
            "UPDATE members SET plan_code = ?, status = 'active',"
            " expires_on = ?, guest_passes_remaining = ?,"
            " renewals = renewals + 1, updated_at = ? WHERE code = ?",
            (plan["code"], expires, passes, now_iso(), member["code"]),
        )
        store.audit(
            conn,
            actor,
            "renew",
            "member",
            str(member["code"]),
            f"renewed on {renewed} until {expires} on {plan['code']}",
        )
        _payment(
            store,
            conn,
            kind="membership",
            amount_cents=int(plan["price_cents"]),
            reference=str(member["code"]),
            on=renewed,
            method=method,
            actor=actor,
        )
    return member_summary(store, code, on=renewed)


def set_member_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, MEMBER_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    allowed: dict[str, tuple[str, ...]] = {
        "active": ("suspended", "cancelled", "lapsed"),
        "lapsed": ("active", "cancelled"),
        "suspended": ("active", "cancelled"),
        "cancelled": (),
    }
    if status in ("suspended", "cancelled") and not reason:
        raise ValidationError(f"{status} needs a reason", code="reason_required")
    with store.mutate(actor) as conn:
        member = get_member(store, code)
        current = str(member["status"])
        if status == current:
            raise ConflictError(
                f"member {member['code']} is already {status}", code="no_change"
            )
        if status not in allowed[current]:
            raise ConflictError(
                f"member cannot go from {current} to {status}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE members SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), member["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "member",
            str(member["code"]),
            f"{current} -> {status}" + (f": {reason}" if reason else ""),
        )
    return member_summary(store, code)


def lapse_expired_members(store: Store, actor: str, *, on: str | None = None) -> Row:
    """Sweep: active memberships past expiry become lapsed."""
    reference = on or today_iso()
    parse_date(reference, "on")
    with store.mutate(actor) as conn:
        rows = conn.execute(
            "SELECT code FROM members WHERE status = 'active'"
            " AND expires_on < ? ORDER BY code",
            (reference,),
        ).fetchall()
        codes = [str(r[0]) for r in rows]
        conn.execute(
            "UPDATE members SET status = 'lapsed', updated_at = ?"
            " WHERE status = 'active' AND expires_on < ?",
            (now_iso(), reference),
        )
        for code in codes:
            store.audit(
                conn, actor, "lapse", "member", code, f"expired before {reference}"
            )
    return {"as_of": reference, "lapsed": codes, "count": len(codes)}


# -- ticket sales -------------------------------------------------------


def get_sale(store: Store, sale_id: int) -> Row:
    sale_id = validate_int(sale_id, "sale_id", minimum=1)
    row = store.one("SELECT * FROM ticket_sales WHERE id = ?", (sale_id,))
    if row is None:
        raise NotFoundError(
            f"ticket sale {sale_id} does not exist", code="sale_not_found"
        )
    return row


def sale_summary(store: Store, sale_id: int) -> Row:
    row = get_sale(store, sale_id)
    row["unit_price"] = format_money(int(row["unit_price_cents"]))
    row["total"] = format_money(int(row["total_cents"]))
    row["refund"] = format_money(int(row["refund_cents"]))
    row["remaining_quantity"] = int(row["quantity"]) - int(row["redeemed_quantity"])
    return row


def sell_tickets(
    store: Store,
    actor: str,
    *,
    ticket_type_code: str,
    quantity: int = 1,
    sold_on: str | None = None,
    valid_from: str | None = None,
    channel: str = "walkup",
    buyer_name: str = "",
    member_code: str | None = None,
    method: str = "card",
) -> Row:
    quantity = validate_int(quantity, "quantity", minimum=1, maximum=500)
    sold = parse_date(sold_on, "sold_on") if sold_on else today_iso()
    starts = parse_date(valid_from, "valid_from") if valid_from else sold
    if starts < sold:
        raise ValidationError(
            "valid_from cannot be before the sale date", code="invalid_window"
        )
    channel = validate_choice(channel, SALE_CHANNELS, "channel")
    method = validate_choice(method, PAYMENT_METHODS, "method")
    buyer_name = optional_text(buyer_name, "buyer_name", max_len=200)
    with store.mutate(actor) as conn:
        ticket = get_ticket_type(store, ticket_type_code)
        if ticket["status"] != "active":
            raise ConflictError(
                f"ticket type {ticket['code']} is retired", code="ticket_retired"
            )
        discount = 0
        member: Row | None = None
        if member_code:
            member = get_member(store, member_code)
            if not _member_live_on(member, date.fromisoformat(sold)):
                raise ConflictError(
                    f"member {member['code']} is not live on {sold}",
                    code="member_not_live",
                )
            plan = get_plan(store, str(member["plan_code"]))
            discount = int(plan["ticket_discount_percent"])
        if ticket["category"] == "member-guest" and member is None:
            raise ConflictError(
                "member-guest tickets need a live member", code="member_required"
            )
        unit = int(ticket["price_cents"])
        total = round(unit * quantity * (100 - discount) / 100)
        until = (
            date.fromisoformat(starts) + timedelta(days=int(ticket["valid_days"]) - 1)
        ).isoformat()
        cursor = conn.execute(
            "INSERT INTO ticket_sales (ticket_type_code, quantity,"
            " unit_price_cents, discount_percent, total_cents, sold_on,"
            " valid_from, valid_until, channel, buyer_name, member_code,"
            " status, redeemed_quantity, refund_cents, refund_reason,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, 'valid', 0, 0, '', ?, ?)",
            (
                ticket["code"],
                quantity,
                unit,
                discount,
                total,
                sold,
                starts,
                until,
                channel,
                buyer_name,
                member["code"] if member else None,
                now_iso(),
                now_iso(),
            ),
        )
        sale_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "sell",
            "ticket_sale",
            str(sale_id),
            f"{quantity} x {ticket['code']} {format_money(total)}"
            f" valid {starts}..{until}"
            + (f" member {member['code']} -{discount}%" if member else ""),
        )
        _payment(
            store,
            conn,
            kind="ticket",
            amount_cents=total,
            reference=f"sale-{sale_id}",
            on=sold,
            method=method,
            actor=actor,
        )
    return sale_summary(store, sale_id)


def list_sales(
    store: Store,
    *,
    status: str | None = None,
    sold_from: str | None = None,
    sold_to: str | None = None,
    member_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(
            validate_choice(
                status,
                ("valid", "partially-used", "used", "refunded"),
                "status",
            )
        )
    if sold_from is not None:
        clauses.append("sold_on >= ?")
        params.append(parse_date(sold_from, "sold_from"))
    if sold_to is not None:
        clauses.append("sold_on <= ?")
        params.append(parse_date(sold_to, "sold_to"))
    if member_code is not None:
        clauses.append("member_code = ?")
        params.append(str(get_member(store, member_code)["code"]))
    sql = "SELECT * FROM ticket_sales"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sold_on DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["total"] = format_money(int(row["total_cents"]))
        row["remaining_quantity"] = int(row["quantity"]) - int(row["redeemed_quantity"])
    return rows


def refund_percent(sale: Row, on: date) -> int:
    """Refund policy by distance from the validity window."""
    starts = date.fromisoformat(str(sale["valid_from"]))
    until = date.fromisoformat(str(sale["valid_until"]))
    if on > until:
        return 0
    if on < starts:
        return 100 if (starts - on).days >= 7 else 80
    return 50


def refund_sale(
    store: Store,
    actor: str,
    sale_id: int,
    *,
    refunded_on: str | None = None,
    reason: str = "",
    method: str = "card",
) -> Row:
    refunded = parse_date(refunded_on, "refunded_on") if refunded_on else today_iso()
    reason = validate_text(reason, "reason", max_len=300)
    method = validate_choice(method, PAYMENT_METHODS, "method")
    with store.mutate(actor) as conn:
        sale = get_sale(store, sale_id)
        if sale["status"] == "refunded":
            raise ConflictError(f"sale {sale_id} is already refunded", code="no_change")
        if int(sale["redeemed_quantity"]) > 0:
            raise ConflictError(
                "partly redeemed sales cannot be refunded",
                code="sale_partly_used",
            )
        pct = refund_percent(sale, date.fromisoformat(refunded))
        if pct == 0:
            raise ConflictError(
                "sale validity has ended; nothing to refund",
                code="refund_window_closed",
            )
        amount = round(int(sale["total_cents"]) * pct / 100)
        conn.execute(
            "UPDATE ticket_sales SET status = 'refunded', refund_cents = ?,"
            " refund_reason = ?, updated_at = ? WHERE id = ?",
            (amount, reason, now_iso(), sale_id),
        )
        store.audit(
            conn,
            actor,
            "refund",
            "ticket_sale",
            str(sale_id),
            f"{pct}% refund {format_money(amount)}: {reason}",
        )
        _payment(
            store,
            conn,
            kind="refund",
            amount_cents=-amount,
            reference=f"sale-{sale_id}",
            on=refunded,
            method=method,
            actor=actor,
        )
    row = sale_summary(store, sale_id)
    row["refund_percent_applied"] = pct
    return row


# -- admissions and capacity --------------------------------------------


def daily_capacity(store: Store) -> int:
    """Summed visitor capacity of open exhibits (0 = not configured)."""
    return int(
        store.scalar(
            "SELECT COALESCE(SUM(visitor_capacity), 0) FROM exhibits"
            " WHERE status = 'open'"
        )
        or 0
    )


def admitted_on(store: Store, on: str) -> int:
    return int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM admissions"
            " WHERE admitted_on = ?",
            (on,),
        )
        or 0
    )


def _check_capacity(store: Store, on: str, party_size: int) -> None:
    capacity = daily_capacity(store)
    if capacity <= 0:
        return
    already = admitted_on(store, on)
    if already + party_size > capacity:
        raise ConflictError(
            f"daily capacity {capacity} would be exceeded"
            f" ({already} already admitted on {on})",
            code="capacity_exceeded",
        )


def _record_admission(
    store: Store,
    conn: object,
    *,
    kind: str,
    party_size: int,
    on: str,
    actor: str,
    sale_id: int | None = None,
    member_code: str | None = None,
    group_code: str | None = None,
    exhibit_code: str | None = None,
    notes: str = "",
) -> int:
    cursor = conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO admissions (kind, party_size, admitted_on, admitted_by,"
        " sale_id, member_code, group_code, exhibit_code, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            kind,
            party_size,
            on,
            actor,
            sale_id,
            member_code,
            group_code,
            exhibit_code,
            notes,
            now_iso(),
        ),
    )
    return int(cursor.lastrowid or 0)


def admit_ticket(
    store: Store,
    actor: str,
    sale_id: int,
    *,
    party_size: int = 1,
    admitted_on_date: str | None = None,
    exhibit_code: str | None = None,
    notes: str = "",
) -> Row:
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=500)
    on = (
        parse_date(admitted_on_date, "admitted_on") if admitted_on_date else today_iso()
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        sale = get_sale(store, sale_id)
        if sale["status"] == "refunded":
            raise ConflictError(f"sale {sale_id} was refunded", code="sale_refunded")
        if not (str(sale["valid_from"]) <= on <= str(sale["valid_until"])):
            raise ConflictError(
                f"sale {sale_id} is valid {sale['valid_from']}.."
                f"{sale['valid_until']}, not on {on}",
                code="ticket_not_valid_on",
            )
        remaining = int(sale["quantity"]) - int(sale["redeemed_quantity"])
        if party_size > remaining:
            raise ConflictError(
                f"only {remaining} admissions remain on sale {sale_id}",
                code="ticket_exhausted",
            )
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        if exhibit and exhibit["status"] != "open":
            raise ConflictError(
                f"exhibit {exhibit['code']} is {exhibit['status']}",
                code="exhibit_not_open",
            )
        _check_capacity(store, on, party_size)
        redeemed = int(sale["redeemed_quantity"]) + party_size
        status = "used" if redeemed == int(sale["quantity"]) else "partially-used"
        conn.execute(
            "UPDATE ticket_sales SET redeemed_quantity = ?, status = ?,"
            " updated_at = ? WHERE id = ?",
            (redeemed, status, now_iso(), sale_id),
        )
        admission_id = _record_admission(
            store,
            conn,
            kind="ticket",
            party_size=party_size,
            on=on,
            actor=actor,
            sale_id=sale_id,
            exhibit_code=str(exhibit["code"]) if exhibit else None,
            notes=notes,
        )
        store.audit(
            conn,
            actor,
            "admit",
            "ticket_sale",
            str(sale_id),
            f"{party_size} admitted on {on}; {int(sale['quantity']) - redeemed}"
            " remaining",
        )
    row = store.one("SELECT * FROM admissions WHERE id = ?", (admission_id,)) or {}
    row["remaining_quantity"] = int(sale["quantity"]) - redeemed
    row["sale_status"] = status
    return row


def admit_member(
    store: Store,
    actor: str,
    member_code: str,
    *,
    party_size: int = 1,
    admitted_on_date: str | None = None,
    exhibit_code: str | None = None,
    notes: str = "",
) -> Row:
    """Admit a member party; guests beyond the household burn passes."""
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=100)
    on = (
        parse_date(admitted_on_date, "admitted_on") if admitted_on_date else today_iso()
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        member = get_member(store, member_code)
        if not _member_live_on(member, date.fromisoformat(on)):
            raise ConflictError(
                f"member {member['code']} is not live on {on}"
                f" (status {member['status']}, expires {member['expires_on']})",
                code="member_not_live",
            )
        guests = max(0, party_size - int(member["household_size"]))
        if guests > int(member["guest_passes_remaining"]):
            raise ConflictError(
                f"party needs {guests} guest passes but only"
                f" {member['guest_passes_remaining']} remain",
                code="guest_passes_exhausted",
            )
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        if exhibit and exhibit["status"] != "open":
            raise ConflictError(
                f"exhibit {exhibit['code']} is {exhibit['status']}",
                code="exhibit_not_open",
            )
        _check_capacity(store, on, party_size)
        if guests:
            conn.execute(
                "UPDATE members SET guest_passes_remaining ="
                " guest_passes_remaining - ?, updated_at = ? WHERE code = ?",
                (guests, now_iso(), member["code"]),
            )
        admission_id = _record_admission(
            store,
            conn,
            kind="member",
            party_size=party_size,
            on=on,
            actor=actor,
            member_code=str(member["code"]),
            exhibit_code=str(exhibit["code"]) if exhibit else None,
            notes=notes,
        )
        store.audit(
            conn,
            actor,
            "admit",
            "member",
            str(member["code"]),
            f"party of {party_size} on {on}"
            + (f" using {guests} guest passes" if guests else ""),
        )
    row = store.one("SELECT * FROM admissions WHERE id = ?", (admission_id,)) or {}
    row["guest_passes_used"] = guests
    row["guest_passes_remaining"] = int(member["guest_passes_remaining"]) - guests
    return row


def admit_comp(
    store: Store,
    actor: str,
    *,
    party_size: int = 1,
    admitted_on_date: str | None = None,
    reason: str = "",
    exhibit_code: str | None = None,
) -> Row:
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=100)
    on = (
        parse_date(admitted_on_date, "admitted_on") if admitted_on_date else today_iso()
    )
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        _check_capacity(store, on, party_size)
        admission_id = _record_admission(
            store,
            conn,
            kind="comp",
            party_size=party_size,
            on=on,
            actor=actor,
            exhibit_code=str(exhibit["code"]) if exhibit else None,
            notes=reason,
        )
        store.audit(
            conn,
            actor,
            "admit",
            "admission",
            str(admission_id),
            f"complimentary party of {party_size} on {on}: {reason}",
        )
    return store.one("SELECT * FROM admissions WHERE id = ?", (admission_id,)) or {}


def list_admissions(
    store: Store, *, on: str | None = None, kind: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if on is not None:
        clauses.append("admitted_on = ?")
        params.append(parse_date(on, "on"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(
            validate_choice(kind, ("ticket", "member", "group", "comp"), "kind")
        )
    sql = "SELECT * FROM admissions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY admitted_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def admissions_summary(store: Store, *, on: str | None = None) -> Row:
    reference = parse_date(on, "on") if on else today_iso()
    by_kind = {
        str(r["kind"]): int(r["total"])
        for r in store.all(
            "SELECT kind, SUM(party_size) AS total FROM admissions"
            " WHERE admitted_on = ? GROUP BY kind",
            (reference,),
        )
    }
    capacity = daily_capacity(store)
    total = sum(by_kind.values())
    expected_groups = int(
        store.scalar(
            "SELECT COALESCE(SUM(adults + children), 0) FROM group_bookings"
            " WHERE visit_on = ? AND status IN ('confirmed', 'checked-in')",
            (reference,),
        )
        or 0
    )
    valid_tickets = int(
        store.scalar(
            "SELECT COALESCE(SUM(quantity - redeemed_quantity), 0)"
            " FROM ticket_sales WHERE status IN ('valid', 'partially-used')"
            " AND valid_from <= ? AND valid_until >= ?",
            (reference, reference),
        )
        or 0
    )
    return {
        "date": reference,
        "admitted": total,
        "by_kind": by_kind,
        "capacity": capacity,
        "capacity_used_percent": percent(total, capacity) if capacity else None,
        "remaining_capacity": max(0, capacity - total) if capacity else None,
        "expected_group_visitors": expected_groups,
        "unredeemed_valid_tickets": valid_tickets,
    }


# -- group bookings -----------------------------------------------------


def get_group(store: Store, code: str) -> Row:
    code = validate_code(code, "group booking code")
    row = store.one("SELECT * FROM group_bookings WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"group booking {code} does not exist", code="group_not_found"
        )
    return row


def group_summary(store: Store, code: str) -> Row:
    row = get_group(store, code)
    row["party_size"] = int(row["adults"]) + int(row["children"])
    row["total"] = format_money(int(row["total_cents"]))
    row["deposit_due_cents"] = round(int(row["total_cents"]) * DEPOSIT_PERCENT / 100)
    row["deposit_due"] = format_money(row["deposit_due_cents"])
    row["deposit_paid"] = format_money(int(row["deposit_paid_cents"]))
    row["balance_cents"] = int(row["total_cents"]) - int(row["deposit_paid_cents"])
    row["balance"] = format_money(row["balance_cents"])
    row["refund"] = format_money(int(row["refund_cents"]))
    return row


def create_group(
    store: Store,
    actor: str,
    *,
    code: str,
    organisation: str,
    visit_on: str,
    adults: int,
    children: int = 0,
    adult_price: str = "0",
    child_price: str = "0",
    contact_name: str = "",
    contact_email: str = "",
    exhibit_code: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "group booking code")
    organisation = validate_text(organisation, "organisation")
    visit = parse_date(visit_on, "visit_on")
    adults = validate_int(adults, "adults", minimum=0, maximum=2000)
    children = validate_int(children, "children", minimum=0, maximum=2000)
    if adults + children < 1:
        raise ValidationError("a group needs at least one visitor")
    if children and not adults:
        raise ValidationError(
            "children's groups need at least one accompanying adult",
            code="adult_required",
        )
    adult_cents = _money(adult_price, "adult_price")
    child_cents = _money(child_price, "child_price")
    contact_name = optional_text(contact_name, "contact_name", max_len=200)
    contact_email = optional_text(contact_email, "contact_email", max_len=200).lower()
    if contact_email and not EMAIL_RE.match(contact_email):
        raise ValidationError(
            f"contact_email looks invalid: {contact_email!r}", code="invalid_email"
        )
    notes = optional_text(notes, "notes")
    total = adults * adult_cents + children * child_cents
    with store.mutate(actor) as conn:
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        if conn.execute(
            "SELECT 1 FROM group_bookings WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"group booking {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO group_bookings (code, organisation, contact_name,"
            " contact_email, exhibit_code, visit_on, adults, children,"
            " adult_price_cents, child_price_cents, total_cents,"
            " deposit_paid_cents, refund_cents, status, actual_party_size,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, 0, 0, 'enquiry', NULL, ?, ?, ?)",
            (
                code,
                organisation,
                contact_name,
                contact_email,
                exhibit["code"] if exhibit else None,
                visit,
                adults,
                children,
                adult_cents,
                child_cents,
                total,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "group_booking",
            code,
            f"{organisation} {adults}+{children} on {visit}"
            f" total {format_money(total)}",
        )
    return group_summary(store, code)


def list_groups(
    store: Store,
    *,
    status: str | None = None,
    visit_from: str | None = None,
    visit_to: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, GROUP_STATUSES, "status"))
    if visit_from is not None:
        clauses.append("visit_on >= ?")
        params.append(parse_date(visit_from, "visit_from"))
    if visit_to is not None:
        clauses.append("visit_on <= ?")
        params.append(parse_date(visit_to, "visit_to"))
    sql = "SELECT * FROM group_bookings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY visit_on, code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["party_size"] = int(row["adults"]) + int(row["children"])
        row["total"] = format_money(int(row["total_cents"]))
    return rows


def pay_group_deposit(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: str,
    paid_on: str | None = None,
    method: str = "transfer",
) -> Row:
    amount_cents = _money(amount, "amount")
    if amount_cents == 0:
        raise ValidationError("deposit amount must be positive")
    paid = parse_date(paid_on, "paid_on") if paid_on else today_iso()
    method = validate_choice(method, PAYMENT_METHODS, "method")
    with store.mutate(actor) as conn:
        group = get_group(store, code)
        if group["status"] not in ("enquiry", "confirmed"):
            raise ConflictError(
                f"group {group['code']} is {group['status']}; no deposit due",
                code="group_closed",
            )
        new_paid = int(group["deposit_paid_cents"]) + amount_cents
        if new_paid > int(group["total_cents"]):
            raise ConflictError(
                "deposit would exceed the booking total", code="overpayment"
            )
        conn.execute(
            "UPDATE group_bookings SET deposit_paid_cents = ?,"
            " updated_at = ? WHERE code = ?",
            (new_paid, now_iso(), group["code"]),
        )
        store.audit(
            conn,
            actor,
            "deposit",
            "group_booking",
            str(group["code"]),
            f"deposit {format_money(amount_cents)} on {paid};"
            f" paid {format_money(new_paid)} of"
            f" {format_money(int(group['total_cents']))}",
        )
        _payment(
            store,
            conn,
            kind="group-deposit",
            amount_cents=amount_cents,
            reference=str(group["code"]),
            on=paid,
            method=method,
            actor=actor,
        )
    return group_summary(store, code)


def group_refund_percent(visit_on: date, cancelled_on: date) -> int:
    days = (visit_on - cancelled_on).days
    if days >= 14:
        return 100
    if days >= 7:
        return 50
    return 0


def set_group_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_party_size: int | None = None,
    reason: str = "",
) -> Row:
    status = validate_choice(status, GROUP_STATUSES, "status")
    reference = parse_date(on, "on") if on else today_iso()
    reason = optional_text(reason, "reason", max_len=300)
    if actual_party_size is not None:
        actual_party_size = validate_int(
            actual_party_size, "actual_party_size", minimum=0, maximum=4000
        )
    refund_cents = 0
    with store.mutate(actor) as conn:
        group = get_group(store, code)
        current = str(group["status"])
        if status == current:
            raise ConflictError(
                f"group {group['code']} is already {status}", code="no_change"
            )
        if status not in GROUP_TRANSITIONS[current]:
            raise ConflictError(
                f"group cannot go from {current} to {status}",
                code="invalid_transition",
            )
        booked = int(group["adults"]) + int(group["children"])
        if status == "confirmed":
            due = round(int(group["total_cents"]) * DEPOSIT_PERCENT / 100)
            if int(group["deposit_paid_cents"]) < due:
                raise ConflictError(
                    f"deposit {format_money(int(group['deposit_paid_cents']))}"
                    f" is short of the {format_money(due)} due",
                    code="deposit_short",
                )
            capacity = daily_capacity(store)
            others = int(
                store.scalar(
                    "SELECT COALESCE(SUM(adults + children), 0)"
                    " FROM group_bookings WHERE visit_on = ?"
                    " AND status IN ('confirmed', 'checked-in')"
                    " AND code != ?",
                    (group["visit_on"], group["code"]),
                )
                or 0
            )
            if capacity and others + booked > capacity:
                raise ConflictError(
                    f"confirming would book {others + booked} group"
                    f" visitors against capacity {capacity} on"
                    f" {group['visit_on']}",
                    code="capacity_exceeded",
                )
        if status == "checked-in":
            if reference != str(group["visit_on"]):
                raise ConflictError(
                    f"group visits on {group['visit_on']}, not {reference}",
                    code="wrong_day",
                )
            actual = actual_party_size if actual_party_size is not None else booked
            if actual < 1:
                raise ValidationError("checked-in party must be at least 1")
            _check_capacity(store, reference, actual)
            conn.execute(
                "UPDATE group_bookings SET actual_party_size = ? WHERE code = ?",
                (actual, group["code"]),
            )
            _record_admission(
                store,
                conn,
                kind="group",
                party_size=actual,
                on=reference,
                actor=actor,
                group_code=str(group["code"]),
                exhibit_code=group["exhibit_code"],
                notes=str(group["organisation"]),
            )
        if status == "no-show" and reference <= str(group["visit_on"]):
            raise ConflictError(
                "a group can only be a no-show after its visit date",
                code="too_early",
            )
        if status == "cancelled":
            pct = group_refund_percent(
                date.fromisoformat(str(group["visit_on"])),
                date.fromisoformat(reference),
            )
            refund_cents = round(int(group["deposit_paid_cents"]) * pct / 100)
            conn.execute(
                "UPDATE group_bookings SET refund_cents = ? WHERE code = ?",
                (refund_cents, group["code"]),
            )
            if refund_cents:
                _payment(
                    store,
                    conn,
                    kind="refund",
                    amount_cents=-refund_cents,
                    reference=str(group["code"]),
                    on=reference,
                    method="transfer",
                    actor=actor,
                )
        conn.execute(
            "UPDATE group_bookings SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), group["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "group_booking",
            str(group["code"]),
            f"{current} -> {status} on {reference}"
            + (f" refund {format_money(refund_cents)}" if refund_cents else "")
            + (f": {reason}" if reason else ""),
        )
    row = group_summary(store, code)
    if status == "cancelled":
        row["refund_applied_cents"] = refund_cents
    return row


# -- revenue ------------------------------------------------------------


def revenue_report(
    store: Store, *, date_from: str | None = None, date_to: str | None = None
) -> Row:
    clauses: list[str] = []
    params: list[str] = []
    if date_from is not None:
        clauses.append("paid_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("paid_on <= ?")
        params.append(parse_date(date_to, "to"))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    by_kind: dict[str, dict[str, object]] = {}
    for row in store.all(
        "SELECT kind, COUNT(*) AS entries, SUM(amount_cents) AS total"  # noqa: S608
        f" FROM payments{where} GROUP BY kind ORDER BY kind",
        tuple(params),
    ):
        by_kind[str(row["kind"])] = {
            "entries": int(row["entries"]),
            "total_cents": int(row["total"] or 0),
            "total": format_money(int(row["total"] or 0)),
        }
    total = sum(
        v["total_cents"] for v in by_kind.values() if isinstance(v["total_cents"], int)
    )
    by_method = {
        str(r["method"]): format_money(int(r["total"] or 0))
        for r in store.all(
            "SELECT method, SUM(amount_cents) AS total FROM payments"  # noqa: S608
            f"{where} GROUP BY method ORDER BY method",
            tuple(params),
        )
    }
    return {
        "from": date_from,
        "to": date_to,
        "by_kind": by_kind,
        "by_method": by_method,
        "net_cents": total,
        "net": format_money(total),
    }


def list_payments(
    store: Store, *, kind: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(
            validate_choice(
                kind,
                (
                    "ticket",
                    "membership",
                    "group-deposit",
                    "refund",
                    "event",
                    "retail",
                    "donation",
                ),
                "kind",
            )
        )
    sql = "SELECT * FROM payments"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY paid_on DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["amount"] = format_money(int(row["amount_cents"]))
    return rows
