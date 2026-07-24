"""Sleepovers: overnight nights in the galleries, governed end to end.

Sleeping beside the shark tank is the aquarium's signature night,
and it concentrates risks the daytime operation never carries:
children in the building after dark, money taken months ahead,
and a go/no-go decision that has to be made while refunds are
still cheap. The module governs all three:

* **A night is viable or it is cancelled.** Each night fixes a
  sleeping capacity (never beyond the host exhibit's visitor
  capacity), a minimum guest count, a per-guest price, a deposit
  percentage and a decision deadline. Confirming a night -- the
  go decision -- requires the minimum to be booked and the
  staffing rules below to hold; cancelling refunds every booking
  in full, because the aquarium broke the promise, not the guest.
* **Groups bring their own chaperones.** Children under six do
  not sleep over. A booking's adults must cover the chaperone
  ratio -- one per eight children, one per five when the youngest
  is under eight -- so supervision is never silently assumed.
  Groups that do not fit wait whole on a waitlist and are promoted
  in order, whole, whenever cancellations free enough floor.
* **Money follows notice.** The deposit is due at booking and the
  balance by a fixed day before the night; check-in is refused
  until the booking is paid in full. A guest cancellation refunds
  by notice given: full at thirty days, deposit forfeited from
  fourteen, half inside a fortnight, nothing inside a week.
  Waitlisted groups, who never held floor space, always refund
  in full.
* **Staffing is a safeguarding question.** Every night needs a
  lead who is a keeper (accountability stays with staff), a
  qualified first-aider whose certificate covers the night date,
  and at least one staff member per twenty guests, never fewer
  than two. Volunteers may staff a night only while their core
  checks -- induction, safeguarding, background check -- are
  passed and unexpired on the night itself, re-checked when the
  night is confirmed, and nobody staffs two nights on one date.
"""

from __future__ import annotations

import re
import sqlite3

from reefly import volunteers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

NIGHT_STATUSES = ("open", "confirmed", "cancelled", "completed")
BOOKING_STATUSES = ("booked", "waitlisted", "cancelled", "checked-in", "no-show")
STAFF_ROLES = ("lead", "educator", "night-warden", "first-aider")

# Children younger than this do not sleep over at all.
MIN_CHILD_AGE = 6
# Chaperone ratios: children per adult, tightened for the youngest.
CHILDREN_PER_CHAPERONE = 8
YOUNG_CHILDREN_PER_CHAPERONE = 5
YOUNG_CHILD_AGE = 8
# Overnight staffing: guests per staff member, and the floor.
GUESTS_PER_STAFF = 20
MIN_STAFF = 2
# Refund tiers by days of notice before the night.
FULL_REFUND_DAYS = 30
DEPOSIT_FORFEIT_DAYS = 14
HALF_REFUND_DAYS = 7
# Nights this close are checked for staffing gaps in ``due``.
STAFFING_HORIZON_DAYS = 14

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def required_chaperones(children: int, youngest_age: int | None) -> int:
    """Adults a booking must bring for its children."""
    if children <= 0:
        return 0
    ratio = (
        YOUNG_CHILDREN_PER_CHAPERONE
        if youngest_age is not None and youngest_age < YOUNG_CHILD_AGE
        else CHILDREN_PER_CHAPERONE
    )
    return -(-children // ratio)


def required_staff(guests: int) -> int:
    """Staff a night with ``guests`` booked guests must roster."""
    return max(MIN_STAFF, -(-guests // GUESTS_PER_STAFF))


def deposit_due_cents(total_cents: int, deposit_percent: int) -> int:
    """Deposit for a booking, rounded up so it is never under-collected."""
    return -(-total_cents * deposit_percent // 100)


def cancellation_refund_cents(
    paid_cents: int, deposit_cents: int, days_notice: int, *, waitlisted: bool
) -> int:
    """Refund for a guest cancellation, by notice given."""
    if waitlisted or days_notice >= FULL_REFUND_DAYS:
        return paid_cents
    if days_notice >= DEPOSIT_FORFEIT_DAYS:
        return max(0, paid_cents - deposit_cents)
    if days_notice >= HALF_REFUND_DAYS:
        return paid_cents // 2
    return 0


# -- nights -------------------------------------------------------------------


def _night_row(store: Store, code: str) -> Row:
    code = validate_code(code, "sleepover night code")
    row = store.one("SELECT * FROM sleepover_nights WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"sleepover night {code} does not exist", code="night_not_found"
        )
    return row


def _booking_guests(store: Store, night_code: str, statuses: tuple[str, ...]) -> int:
    marks = ", ".join("?" for _ in statuses)
    return int(
        store.scalar(
            "SELECT COALESCE(SUM(adults + children), 0)"  # noqa: S608
            " FROM sleepover_bookings WHERE night_code = ?"
            f" AND status IN ({marks})",
            (night_code, *statuses),
        )
        or 0
    )


def _staff_rows(store: Store, night_code: str) -> list[Row]:
    return store.all(
        "SELECT * FROM sleepover_staff WHERE night_code = ? ORDER BY id",
        (night_code,),
    )


def _decorate_night(store: Store, row: Row) -> Row:
    row = dict(row)
    code = str(row["code"])
    committed = _booking_guests(store, code, ("booked", "checked-in"))
    row["booked_guests"] = committed
    row["waitlisted_guests"] = _booking_guests(store, code, ("waitlisted",))
    row["checked_in_guests"] = _booking_guests(store, code, ("checked-in",))
    row["spots_left"] = max(0, int(row["capacity"]) - committed)
    row["decision_deadline"] = add_days(
        str(row["night_date"]), -int(row["decision_days_before"])
    )
    row["balance_due_on"] = add_days(
        str(row["night_date"]), -int(row["balance_due_days_before"])
    )
    staff = _staff_rows(store, code)
    row["staff_count"] = len(staff)
    row["required_staff"] = required_staff(committed)
    row["has_lead"] = any(s["role"] == "lead" for s in staff)
    row["has_first_aider"] = any(s["role"] == "first-aider" for s in staff)
    money = store.one(
        "SELECT COALESCE(SUM(paid_cents), 0) AS paid,"
        " COALESCE(SUM(refund_cents), 0) AS refunded"
        " FROM sleepover_bookings WHERE night_code = ?",
        (code,),
    )
    row["collected_cents"] = int(money["paid"]) if money else 0
    row["refunded_cents"] = int(money["refunded"]) if money else 0
    return row


def get_night(store: Store, code: str) -> Row:
    return _decorate_night(store, _night_row(store, code))


def list_nights(
    store: Store,
    *,
    status: str | None = None,
    exhibit_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, NIGHT_STATUSES, "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM sleepover_nights{where}"  # noqa: S608
        " ORDER BY night_date, code",
        tuple(params),
    )
    return [_decorate_night(store, row) for row in rows]


def create_night(
    store: Store,
    actor: str,
    *,
    code: str,
    exhibit_code: str,
    night_date: str,
    theme: str = "",
    capacity: int,
    min_guests: int = 20,
    price: str | int,
    deposit_percent: int = 25,
    balance_due_days_before: int = 14,
    decision_days_before: int = 21,
    notes: str = "",
) -> Row:
    code = validate_code(code, "sleepover night code")
    exhibit_code = validate_code(exhibit_code, "exhibit code")
    night_date = parse_date(night_date, "night_date")
    theme = optional_text(theme, "theme", max_len=120)
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=1000)
    min_guests = validate_int(min_guests, "min_guests", minimum=1, maximum=1000)
    if min_guests > capacity:
        raise ValidationError(
            f"min_guests {min_guests} exceeds capacity {capacity}",
            code="min_exceeds_capacity",
        )
    price_cents = parse_money_cents(str(price), "price")
    if price_cents < 0:
        raise ValidationError("price cannot be negative", code="invalid_money")
    deposit_percent = validate_int(
        deposit_percent, "deposit_percent", minimum=0, maximum=100
    )
    balance_due_days_before = validate_int(
        balance_due_days_before, "balance_due_days_before", minimum=0, maximum=180
    )
    decision_days_before = validate_int(
        decision_days_before, "decision_days_before", minimum=0, maximum=365
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = store.one("SELECT * FROM exhibits WHERE code = ?", (exhibit_code,))
        if exhibit is None:
            raise NotFoundError(
                f"exhibit {exhibit_code} does not exist", code="exhibit_not_found"
            )
        if exhibit["status"] != "open":
            raise ConflictError(
                f"exhibit {exhibit_code} is {exhibit['status']};"
                " sleepovers host in open exhibits",
                code="exhibit_not_open",
            )
        visitor_capacity = int(exhibit["visitor_capacity"])
        if visitor_capacity and capacity > visitor_capacity:
            raise ValidationError(
                f"capacity {capacity} exceeds exhibit {exhibit_code}"
                f" visitor capacity {visitor_capacity}",
                code="capacity_exceeds_exhibit",
            )
        if conn.execute(
            "SELECT code FROM sleepover_nights WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"sleepover night {code} already exists", code="night_exists"
            )
        clash = store.one(
            "SELECT code FROM sleepover_nights WHERE exhibit_code = ?"
            " AND night_date = ? AND status IN ('open', 'confirmed')",
            (exhibit_code, night_date),
        )
        if clash is not None:
            raise ConflictError(
                f"exhibit {exhibit_code} already hosts night"
                f" {clash['code']} on {night_date}",
                code="night_slot_taken",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO sleepover_nights (code, exhibit_code, night_date,"
            " theme, capacity, min_guests, price_cents, deposit_percent,"
            " balance_due_days_before, decision_days_before, status,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
            (
                code,
                exhibit_code,
                night_date,
                theme,
                capacity,
                min_guests,
                price_cents,
                deposit_percent,
                balance_due_days_before,
                decision_days_before,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "sleepover_night_created",
            "sleepover_night",
            code,
            f"{exhibit_code} on {night_date}, capacity {capacity},"
            f" minimum {min_guests}, {format_money(price_cents)} a guest",
        )
    return get_night(store, code)


# -- bookings -----------------------------------------------------------------


def _booking_row(store: Store, booking_id: int) -> Row:
    booking_id = validate_int(booking_id, "booking_id", minimum=1)
    row = store.one("SELECT * FROM sleepover_bookings WHERE id = ?", (booking_id,))
    if row is None:
        raise NotFoundError(
            f"sleepover booking {booking_id} does not exist",
            code="booking_not_found",
        )
    return row


def _decorate_booking(store: Store, row: Row) -> Row:
    row = dict(row)
    night = _night_row(store, str(row["night_code"]))
    row["guests"] = int(row["adults"]) + int(row["children"])
    row["night_date"] = night["night_date"]
    row["balance_due_cents"] = int(row["total_cents"]) - int(row["paid_cents"])
    row["balance_due_on"] = add_days(
        str(night["night_date"]), -int(night["balance_due_days_before"])
    )
    row["required_chaperones"] = required_chaperones(
        int(row["children"]),
        int(row["youngest_age"]) if row["youngest_age"] is not None else None,
    )
    return row


def get_booking(store: Store, booking_id: int) -> Row:
    return _decorate_booking(store, _booking_row(store, booking_id))


def list_bookings(
    store: Store,
    *,
    night_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if night_code is not None:
        clauses.append("night_code = ?")
        params.append(validate_code(night_code, "sleepover night code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM sleepover_bookings{where} ORDER BY id",  # noqa: S608
        tuple(params),
    )
    return [_decorate_booking(store, row) for row in rows]


def book(
    store: Store,
    actor: str,
    *,
    night_code: str,
    group_name: str,
    contact_email: str = "",
    adults: int,
    children: int = 0,
    youngest_age: int | None = None,
    booked_on: str | None = None,
    dietary_notes: str = "",
    sleeping_zone: str = "",
) -> Row:
    group_name = validate_text(group_name, "group_name", max_len=120)
    contact_email = optional_text(contact_email, "contact_email", max_len=120)
    if contact_email and not EMAIL_RE.match(contact_email):
        raise ValidationError(
            f"contact_email {contact_email!r} is not a valid address",
            code="invalid_email",
        )
    adults = validate_int(adults, "adults", minimum=0, maximum=500)
    children = validate_int(children, "children", minimum=0, maximum=500)
    guests = adults + children
    if guests < 1:
        raise ValidationError("a booking needs at least one guest", code="no_guests")
    if children:
        if youngest_age is None:
            raise ValidationError(
                "youngest_age is required when children are booked",
                code="youngest_age_required",
            )
        youngest_age = validate_int(youngest_age, "youngest_age", minimum=0, maximum=17)
        if youngest_age < MIN_CHILD_AGE:
            raise ValidationError(
                f"children under {MIN_CHILD_AGE} do not sleep over;"
                f" youngest is {youngest_age}",
                code="child_too_young",
            )
        needed = required_chaperones(children, youngest_age)
        if adults < needed:
            raise ValidationError(
                f"{children} children (youngest {youngest_age}) need"
                f" {needed} chaperoning adults; booking has {adults}",
                code="chaperone_ratio",
            )
    elif youngest_age is not None:
        raise ValidationError(
            "youngest_age given but no children are booked",
            code="youngest_age_mismatch",
        )
    day = date_or_today(booked_on, "booked_on")
    dietary_notes = optional_text(dietary_notes, "dietary_notes")
    sleeping_zone = optional_text(sleeping_zone, "sleeping_zone", max_len=80)
    with store.mutate(actor) as conn:
        night = _night_row(store, night_code)
        if night["status"] not in ("open", "confirmed"):
            raise ConflictError(
                f"night {night['code']} is {night['status']};" " it takes no bookings",
                code="night_not_bookable",
            )
        if day > str(night["night_date"]):
            raise ValidationError(
                f"booked_on {day} is after the night {night['night_date']}",
                code="date_order",
            )
        if guests > int(night["capacity"]):
            raise ValidationError(
                f"group of {guests} can never fit capacity" f" {night['capacity']}",
                code="group_too_large",
            )
        committed = _booking_guests(store, str(night["code"]), ("booked", "checked-in"))
        status = (
            "booked" if committed + guests <= int(night["capacity"]) else "waitlisted"
        )
        total_cents = int(night["price_cents"]) * guests
        deposit_cents = deposit_due_cents(total_cents, int(night["deposit_percent"]))
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO sleepover_bookings (night_code, group_name,"
            " contact_email, adults, children, youngest_age, total_cents,"
            " deposit_due_cents, status, booked_on, dietary_notes,"
            " sleeping_zone, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                night["code"],
                group_name,
                contact_email,
                adults,
                children,
                youngest_age,
                total_cents,
                deposit_cents,
                status,
                day,
                dietary_notes,
                sleeping_zone,
                stamp,
                stamp,
            ),
        )
        booking_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "sleepover_booked",
            "sleepover_night",
            str(night["code"]),
            f"booking {booking_id} {group_name}: {guests} guests"
            f" ({adults} adults, {children} children), {status},"
            f" total {format_money(total_cents)},"
            f" deposit {format_money(deposit_cents)}",
        )
    return get_booking(store, booking_id)


def record_payment(
    store: Store, actor: str, booking_id: int, *, amount: str | int
) -> Row:
    amount_cents = parse_money_cents(str(amount), "amount")
    if amount_cents <= 0:
        raise ValidationError("payment must be positive", code="invalid_money")
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] not in ("booked", "waitlisted"):
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};" " it takes no payments",
                code="booking_not_payable",
            )
        paid = int(booking["paid_cents"]) + amount_cents
        if paid > int(booking["total_cents"]):
            raise ValidationError(
                f"payment {format_money(amount_cents)} overpays booking"
                f" {booking_id}: {format_money(int(booking['paid_cents']))}"
                f" of {format_money(int(booking['total_cents']))} already paid",
                code="overpayment",
            )
        conn.execute(
            "UPDATE sleepover_bookings SET paid_cents = ?, updated_at = ?"
            " WHERE id = ?",
            (paid, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "sleepover_payment",
            "sleepover_night",
            str(booking["night_code"]),
            f"booking {booking_id} paid {format_money(amount_cents)}"
            f" ({format_money(paid)} of"
            f" {format_money(int(booking['total_cents']))})",
        )
    return get_booking(store, booking_id)


def _promote_waitlist(
    store: Store, conn: sqlite3.Connection, actor: str, night: Row
) -> list[int]:
    """Promote waitlisted groups that now fit, in booking order."""
    promoted: list[int] = []
    committed = _booking_guests(store, str(night["code"]), ("booked", "checked-in"))
    waiting = store.all(
        "SELECT * FROM sleepover_bookings WHERE night_code = ?"
        " AND status = 'waitlisted' ORDER BY id",
        (night["code"],),
    )
    for entry in waiting:
        guests = int(entry["adults"]) + int(entry["children"])
        if committed + guests > int(night["capacity"]):
            continue
        conn.execute(
            "UPDATE sleepover_bookings SET status = 'booked',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), entry["id"]),
        )
        committed += guests
        promoted.append(int(entry["id"]))
        store.audit(
            conn,
            actor,
            "sleepover_promoted",
            "sleepover_night",
            str(night["code"]),
            f"booking {entry['id']} {entry['group_name']} promoted"
            f" from the waitlist ({guests} guests)",
        )
    return promoted


def cancel_booking(
    store: Store, actor: str, booking_id: int, *, cancelled_on: str | None = None
) -> Row:
    day = date_or_today(cancelled_on, "cancelled_on")
    promoted: list[int] = []
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] not in ("booked", "waitlisted"):
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " only a live booking cancels",
                code="booking_not_cancellable",
            )
        if day < str(booking["booked_on"]):
            raise ValidationError(
                "a booking cannot cancel before it was made", code="date_order"
            )
        night = _night_row(store, str(booking["night_code"]))
        if day > str(night["night_date"]):
            raise ValidationError(
                "the night has passed; an absent group is a no-show,"
                " not a cancellation",
                code="date_order",
            )
        notice = days_between(day, str(night["night_date"]))
        refund = cancellation_refund_cents(
            int(booking["paid_cents"]),
            int(booking["deposit_due_cents"]),
            notice,
            waitlisted=booking["status"] == "waitlisted",
        )
        conn.execute(
            "UPDATE sleepover_bookings SET status = 'cancelled',"
            " cancelled_on = ?, refund_cents = ?, updated_at = ?"
            " WHERE id = ?",
            (day, refund, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "sleepover_booking_cancelled",
            "sleepover_night",
            str(night["code"]),
            f"booking {booking_id} {booking['group_name']} cancelled"
            f" with {notice} days' notice, refund"
            f" {format_money(refund)} of"
            f" {format_money(int(booking['paid_cents']))} paid",
        )
        if booking["status"] == "booked":
            promoted = _promote_waitlist(store, conn, actor, night)
    result = get_booking(store, booking_id)
    result["promoted_booking_ids"] = promoted
    return result


# -- staffing -----------------------------------------------------------------


def _volunteer_first_aid_valid(store: Store, volunteer_code: str, on: str) -> bool:
    row = store.one(
        "SELECT * FROM volunteer_checks WHERE volunteer_code = ?"
        " AND kind = 'first-aid' AND outcome = 'passed'"
        " ORDER BY completed_on DESC, id DESC LIMIT 1",
        (volunteer_code,),
    )
    if row is None or str(row["completed_on"]) > on:
        return False
    return not row["expires_on"] or str(row["expires_on"]) >= on


def _staff_problems(store: Store, night: Row) -> list[str]:
    """Why the night's roster is not yet safe to confirm."""
    problems: list[str] = []
    staff = _staff_rows(store, str(night["code"]))
    committed = _booking_guests(store, str(night["code"]), ("booked", "checked-in"))
    needed = required_staff(committed)
    if len(staff) < needed:
        problems.append(
            f"{len(staff)} staff rostered for {committed} guests;" f" {needed} required"
        )
    leads = [s for s in staff if s["role"] == "lead"]
    if not leads:
        problems.append("no lead rostered")
    if not any(s["role"] == "first-aider" for s in staff):
        problems.append("no first-aider rostered")
    for entry in staff:
        if entry["volunteer_code"]:
            volunteer = store.one(
                "SELECT * FROM volunteers WHERE code = ?",
                (entry["volunteer_code"],),
            )
            if volunteer is None:
                problems.append(f"volunteer {entry['volunteer_code']} is gone")
                continue
            for problem in volunteers.eligibility_problems(
                store, volunteer, str(volunteer["role"]), str(night["night_date"])
            ):
                problems.append(f"volunteer {volunteer['code']}: {problem}")
            if entry["role"] == "first-aider" and not _volunteer_first_aid_valid(
                store, str(volunteer["code"]), str(night["night_date"])
            ):
                problems.append(
                    f"volunteer {volunteer['code']} has no first-aid"
                    f" certificate covering {night['night_date']}"
                )
        elif entry["keeper_code"]:
            keeper = store.one(
                "SELECT * FROM keepers WHERE code = ?", (entry["keeper_code"],)
            )
            if keeper is None:
                problems.append(f"keeper {entry['keeper_code']} is gone")
                continue
            if keeper["status"] != "active":
                problems.append(
                    f"keeper {keeper['code']} is {keeper['status']}, not active"
                )
            if entry["role"] == "first-aider" and (
                not keeper["first_aid_expires_on"]
                or str(keeper["first_aid_expires_on"]) < str(night["night_date"])
            ):
                problems.append(
                    f"keeper {keeper['code']} has no first-aid"
                    f" certificate covering {night['night_date']}"
                )
    return problems


def list_staff(store: Store, night_code: str) -> list[Row]:
    night = _night_row(store, night_code)
    rows = []
    for entry in _staff_rows(store, str(night["code"])):
        row = dict(entry)
        row["person"] = entry["keeper_code"] or entry["volunteer_code"]
        row["kind"] = "keeper" if entry["keeper_code"] else "volunteer"
        rows.append(row)
    return rows


def add_staff(
    store: Store,
    actor: str,
    *,
    night_code: str,
    role: str,
    keeper_code: str | None = None,
    volunteer_code: str | None = None,
) -> Row:
    role = validate_choice(role, STAFF_ROLES, "role")
    if bool(keeper_code) == bool(volunteer_code):
        raise ValidationError(
            "exactly one of keeper_code and volunteer_code is required",
            code="staff_person",
        )
    if role == "lead" and volunteer_code:
        raise ValidationError(
            "the lead is a keeper; accountability stays with staff",
            code="lead_must_be_keeper",
        )
    with store.mutate(actor) as conn:
        night = _night_row(store, night_code)
        if night["status"] not in ("open", "confirmed"):
            raise ConflictError(
                f"night {night['code']} is {night['status']};" " its roster is closed",
                code="night_not_staffable",
            )
        person_column = "keeper_code" if keeper_code else "volunteer_code"
        person = validate_code(
            str(keeper_code or volunteer_code),
            "keeper code" if keeper_code else "volunteer code",
        )
        if keeper_code:
            keeper = store.one("SELECT * FROM keepers WHERE code = ?", (person,))
            if keeper is None:
                raise NotFoundError(
                    f"keeper {person} does not exist", code="keeper_not_found"
                )
            if keeper["status"] != "active":
                raise ConflictError(
                    f"keeper {person} is {keeper['status']};"
                    " only active keepers staff a night",
                    code="keeper_not_active",
                )
            if role == "first-aider" and (
                not keeper["first_aid_expires_on"]
                or str(keeper["first_aid_expires_on"]) < str(night["night_date"])
            ):
                raise ConflictError(
                    f"keeper {person} has no first-aid certificate"
                    f" covering {night['night_date']}",
                    code="first_aid_not_covered",
                )
        else:
            volunteer = store.one("SELECT * FROM volunteers WHERE code = ?", (person,))
            if volunteer is None:
                raise NotFoundError(
                    f"volunteer {person} does not exist",
                    code="volunteer_not_found",
                )
            problems = volunteers.eligibility_problems(
                store, volunteer, str(volunteer["role"]), str(night["night_date"])
            )
            if problems:
                raise ConflictError(
                    f"volunteer {person} may not staff"
                    f" {night['night_date']}: {'; '.join(problems)}",
                    code="volunteer_not_eligible",
                )
            if role == "first-aider" and not _volunteer_first_aid_valid(
                store, person, str(night["night_date"])
            ):
                raise ConflictError(
                    f"volunteer {person} has no first-aid certificate"
                    f" covering {night['night_date']}",
                    code="first_aid_not_covered",
                )
        staff = _staff_rows(store, str(night["code"]))
        if any(s[person_column] == person for s in staff):
            raise ConflictError(
                f"{person} already staffs night {night['code']}",
                code="already_rostered",
            )
        if role == "lead" and any(s["role"] == "lead" for s in staff):
            raise ConflictError(
                f"night {night['code']} already has a lead",
                code="lead_taken",
            )
        other = store.one(
            "SELECT s.night_code FROM sleepover_staff s"  # noqa: S608
            " JOIN sleepover_nights n ON n.code = s.night_code"
            f" WHERE s.{person_column} = ? AND n.night_date = ?"
            " AND n.status IN ('open', 'confirmed')",
            (person, night["night_date"]),
        )
        if other is not None:
            raise ConflictError(
                f"{person} already staffs night {other['night_code']}"
                f" on {night['night_date']}",
                code="staff_double_booked",
            )
        cursor = conn.execute(
            "INSERT INTO sleepover_staff (night_code, keeper_code,"
            " volunteer_code, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                night["code"],
                person if keeper_code else None,
                person if volunteer_code else None,
                role,
                now_iso(),
            ),
        )
        staff_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "sleepover_staff_added",
            "sleepover_night",
            str(night["code"]),
            f"{person} rostered as {role} for {night['night_date']}",
        )
    row = store.one("SELECT * FROM sleepover_staff WHERE id = ?", (staff_id,))
    result = dict(row) if row else {}
    result["person"] = person
    result["kind"] = "keeper" if keeper_code else "volunteer"
    return result


def remove_staff(store: Store, actor: str, staff_id: int) -> Row:
    staff_id = validate_int(staff_id, "staff_id", minimum=1)
    with store.mutate(actor) as conn:
        entry = store.one("SELECT * FROM sleepover_staff WHERE id = ?", (staff_id,))
        if entry is None:
            raise NotFoundError(
                f"sleepover staff entry {staff_id} does not exist",
                code="staff_not_found",
            )
        night = _night_row(store, str(entry["night_code"]))
        if night["status"] not in ("open", "confirmed"):
            raise ConflictError(
                f"night {night['code']} is {night['status']};" " its roster is closed",
                code="night_not_staffable",
            )
        person = entry["keeper_code"] or entry["volunteer_code"]
        conn.execute("DELETE FROM sleepover_staff WHERE id = ?", (staff_id,))
        store.audit(
            conn,
            actor,
            "sleepover_staff_removed",
            "sleepover_night",
            str(night["code"]),
            f"{person} removed as {entry['role']}",
        )
    return get_night(store, str(night["code"]))


# -- night lifecycle ----------------------------------------------------------


def confirm_night(
    store: Store, actor: str, night_code: str, *, decided_on: str | None = None
) -> Row:
    day = date_or_today(decided_on, "decided_on")
    with store.mutate(actor) as conn:
        night = _night_row(store, night_code)
        if night["status"] != "open":
            raise ConflictError(
                f"night {night['code']} is {night['status']};"
                " only an open night confirms",
                code="night_not_open",
            )
        if day > str(night["night_date"]):
            raise ValidationError(
                "the go decision cannot follow the night itself",
                code="date_order",
            )
        committed = _booking_guests(store, str(night["code"]), ("booked",))
        problems: list[str] = []
        if committed < int(night["min_guests"]):
            problems.append(
                f"{committed} guests booked, below the minimum"
                f" {night['min_guests']}"
            )
        problems.extend(_staff_problems(store, night))
        if problems:
            raise ConflictError(
                f"night {night['code']} cannot confirm: " + "; ".join(problems),
                code="night_not_viable",
            )
        conn.execute(
            "UPDATE sleepover_nights SET status = 'confirmed',"
            " decided_on = ?, updated_at = ? WHERE code = ?",
            (day, now_iso(), night["code"]),
        )
        store.audit(
            conn,
            actor,
            "sleepover_night_confirmed",
            "sleepover_night",
            str(night["code"]),
            f"go decision on {day}: {committed} guests for" f" {night['night_date']}",
        )
    return get_night(store, night_code)


def cancel_night(
    store: Store,
    actor: str,
    night_code: str,
    *,
    reason: str,
    cancelled_on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=200)
    day = date_or_today(cancelled_on, "cancelled_on")
    with store.mutate(actor) as conn:
        night = _night_row(store, night_code)
        if night["status"] not in ("open", "confirmed"):
            raise ConflictError(
                f"night {night['code']} is {night['status']};"
                " it cannot cancel from there",
                code="night_not_cancellable",
            )
        live = store.all(
            "SELECT * FROM sleepover_bookings WHERE night_code = ?"
            " AND status IN ('booked', 'waitlisted') ORDER BY id",
            (night["code"],),
        )
        refunded = sum(int(b["paid_cents"]) for b in live)
        for booking in live:
            conn.execute(
                "UPDATE sleepover_bookings SET status = 'cancelled',"
                " cancelled_on = ?, refund_cents = paid_cents,"
                " updated_at = ? WHERE id = ?",
                (day, now_iso(), booking["id"]),
            )
        conn.execute(
            "UPDATE sleepover_nights SET status = 'cancelled',"
            " decided_on = COALESCE(decided_on, ?), cancel_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (day, reason, now_iso(), night["code"]),
        )
        store.audit(
            conn,
            actor,
            "sleepover_night_cancelled",
            "sleepover_night",
            str(night["code"]),
            f"cancelled on {day}: {reason}; {len(live)} bookings"
            f" refunded in full ({format_money(refunded)})",
        )
    result = get_night(store, night_code)
    result["bookings_refunded"] = len(live)
    return result


def check_in(
    store: Store, actor: str, booking_id: int, *, checked_in_on: str | None = None
) -> Row:
    day = date_or_today(checked_in_on, "checked_in_on")
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " only a booked group checks in",
                code="booking_not_booked",
            )
        night = _night_row(store, str(booking["night_code"]))
        if night["status"] != "confirmed":
            raise ConflictError(
                f"night {night['code']} is {night['status']};"
                " check-in needs a confirmed night",
                code="night_not_confirmed",
            )
        if day != str(night["night_date"]):
            raise ValidationError(
                f"check-in is on the night itself, {night['night_date']};"
                f" got {day}",
                code="date_order",
            )
        if int(booking["paid_cents"]) < int(booking["total_cents"]):
            raise ConflictError(
                f"booking {booking_id} still owes money;"
                " check-in needs payment in full",
                code="balance_outstanding",
            )
        conn.execute(
            "UPDATE sleepover_bookings SET status = 'checked-in',"
            " checked_in_on = ?, updated_at = ? WHERE id = ?",
            (day, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "sleepover_checked_in",
            "sleepover_night",
            str(night["code"]),
            f"booking {booking_id} {booking['group_name']} checked in"
            f" ({int(booking['adults']) + int(booking['children'])} guests)",
        )
    return get_booking(store, booking_id)


def complete_night(
    store: Store, actor: str, night_code: str, *, completed_on: str | None = None
) -> Row:
    day = date_or_today(completed_on, "completed_on")
    with store.mutate(actor) as conn:
        night = _night_row(store, night_code)
        if night["status"] != "confirmed":
            raise ConflictError(
                f"night {night['code']} is {night['status']};"
                " only a confirmed night completes",
                code="night_not_confirmed",
            )
        if day <= str(night["night_date"]):
            raise ValidationError(
                "a night completes the morning after, not before",
                code="date_order",
            )
        absent = store.all(
            "SELECT * FROM sleepover_bookings WHERE night_code = ?"
            " AND status = 'booked' ORDER BY id",
            (night["code"],),
        )
        for booking in absent:
            conn.execute(
                "UPDATE sleepover_bookings SET status = 'no-show',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), booking["id"]),
            )
        waiting = store.all(
            "SELECT * FROM sleepover_bookings WHERE night_code = ?"
            " AND status = 'waitlisted' ORDER BY id",
            (night["code"],),
        )
        for booking in waiting:
            conn.execute(
                "UPDATE sleepover_bookings SET status = 'cancelled',"
                " cancelled_on = ?, refund_cents = paid_cents,"
                " updated_at = ? WHERE id = ?",
                (day, now_iso(), booking["id"]),
            )
        conn.execute(
            "UPDATE sleepover_nights SET status = 'completed',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), night["code"]),
        )
        store.audit(
            conn,
            actor,
            "sleepover_night_completed",
            "sleepover_night",
            str(night["code"]),
            f"completed on {day}: {len(absent)} no-shows,"
            f" {len(waiting)} waitlisted refunded in full",
        )
    result = get_night(store, night_code)
    result["no_shows"] = len(absent)
    return result


# -- due and report -----------------------------------------------------------


def sleepover_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    decision_overdue = []
    understaffed = []
    for night in list_nights(store):
        if night["status"] not in ("open", "confirmed"):
            continue
        if night["status"] == "open" and str(night["decision_deadline"]) < day <= str(
            night["night_date"]
        ):
            entry = dict(night)
            entry["shortfall"] = max(
                0, int(night["min_guests"]) - int(night["booked_guests"])
            )
            entry["days_past_deadline"] = days_between(
                str(night["decision_deadline"]), day
            )
            decision_overdue.append(entry)
        horizon = days_between(day, str(night["night_date"]))
        if 0 <= horizon <= STAFFING_HORIZON_DAYS:
            problems = _staff_problems(store, night)
            if problems:
                entry = dict(night)
                entry["staffing_problems"] = problems
                entry["days_until_night"] = horizon
                understaffed.append(entry)
    balances_overdue = []
    deposits_overdue = []
    for booking in list_bookings(store, status="booked"):
        night = _night_row(store, str(booking["night_code"]))
        if night["status"] not in ("open", "confirmed"):
            continue
        if int(booking["paid_cents"]) < int(booking["deposit_due_cents"]) and (
            str(booking["booked_on"]) < day
        ):
            entry = dict(booking)
            entry["deposit_outstanding_cents"] = int(
                booking["deposit_due_cents"]
            ) - int(booking["paid_cents"])
            deposits_overdue.append(entry)
        if int(booking["balance_due_cents"]) > 0 and (
            str(booking["balance_due_on"]) < day <= str(night["night_date"])
        ):
            entry = dict(booking)
            entry["days_overdue"] = days_between(str(booking["balance_due_on"]), day)
            balances_overdue.append(entry)
    return {
        "as_of": day,
        "decision_overdue": decision_overdue,
        "understaffed_soon": understaffed,
        "deposits_overdue": deposits_overdue,
        "balances_overdue": balances_overdue,
        "due_count": len(decision_overdue)
        + len(understaffed)
        + len(deposits_overdue)
        + len(balances_overdue),
    }


def sleepover_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    nights = list_nights(store)
    bookings = list_bookings(store)
    by_status = {
        status: sum(1 for n in nights if n["status"] == status)
        for status in NIGHT_STATUSES
    }
    completed = [n for n in nights if n["status"] == "completed"]
    completed_capacity = sum(int(n["capacity"]) for n in completed)
    checked_in = [b for b in bookings if b["status"] == "checked-in"]
    checked_in_guests = sum(int(b["guests"]) for b in checked_in)
    no_shows = [b for b in bookings if b["status"] == "no-show"]
    cancelled = [b for b in bookings if b["status"] == "cancelled"]
    collected = sum(int(b["paid_cents"]) for b in bookings)
    refunded = sum(int(b["refund_cents"]) for b in bookings)
    forfeited = sum(int(b["paid_cents"]) - int(b["refund_cents"]) for b in cancelled)
    live = [b for b in bookings if b["status"] in ("booked", "checked-in")]
    children = sum(int(b["children"]) for b in live)
    guests = sum(int(b["guests"]) for b in live)
    return {
        "as_of": day,
        "nights": len(nights),
        "nights_by_status": by_status,
        "bookings": len(bookings),
        "guests_booked": guests,
        "children_share_percent": percent(children, guests),
        "average_group_size": round(guests / len(live), 1) if live else 0.0,
        "waitlisted_guests": sum(
            int(b["guests"]) for b in bookings if b["status"] == "waitlisted"
        ),
        "checked_in_guests": checked_in_guests,
        "completed_occupancy_percent": percent(checked_in_guests, completed_capacity),
        "no_show_bookings": len(no_shows),
        "no_show_percent": percent(len(no_shows), len(no_shows) + len(checked_in)),
        "collected_cents": collected,
        "refunded_cents": refunded,
        "net_revenue_cents": collected - refunded,
        "net_revenue": format_money(collected - refunded),
        "forfeited_cents": forfeited,
        "outstanding_balance_cents": sum(
            int(b["balance_due_cents"]) for b in bookings if b["status"] == "booked"
        ),
    }
