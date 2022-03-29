"""Group bookings: schools, tours and corporate visits.

A booking starts as an enquiry, confirms only once the deposit
(20% of the total) is covered and the day's group load fits inside
visitor capacity, checks in on the visit day itself (recording the
actual party as an admission), and completes afterwards. Cancelling
refunds the deposit on a sliding scale -- full at two weeks out,
half inside a week, nothing closer -- and a no-show can only be
recorded after the visit date has passed.
"""

from __future__ import annotations

from datetime import date

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.values import (
    format_money,
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import (
    DEPOSIT_PERCENT,
    EMAIL_RE,
    PAYMENT_METHODS,
    check_capacity,
    daily_capacity,
    money_cents,
    record_admission,
    record_payment,
)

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
    adult_cents = money_cents(adult_price, "adult_price")
    child_cents = money_cents(child_price, "child_price")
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
    amount_cents = money_cents(amount, "amount")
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
        record_payment(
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
            check_capacity(store, reference, actual)
            conn.execute(
                "UPDATE group_bookings SET actual_party_size = ? WHERE code = ?",
                (actual, group["code"]),
            )
            record_admission(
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
                record_payment(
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
