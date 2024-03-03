"""Venue hire: spaces, bookings, deposits, add-ons, cancellations.

The aquarium hires its galleries and rooms for private and corporate
events. A booking walks enquiry -> provisional (a time-limited hold)
-> confirmed -> completed, with cancellation and no-show exits.

Rules that make it more than a register:

* A space fixes standing and seated capacities, an hourly rate, a
  minimum hire length and setup/teardown buffers. Two blocking
  bookings (provisional holds that have not expired, confirmed,
  completed, no-show) may not overlap in the same space once the
  buffers are counted, so back-to-back events need turnaround time.
* The hire fee bills the longer of the booked span and the space
  minimum, rounded up to the half hour. Charity clients (who must
  give a charity number) get 25% off the hire fee, members 10%;
  add-ons are never discounted. The deposit is a quarter of the
  total, rounded up.
* Confirmation needs the deposit paid, the linked exhibit open, and
  -- for after-hours events (starting before 08:00 or ending after
  18:00, which the space must allow) -- an active senior keeper or
  manager as duty manager. Animal-encounter and tour add-ons need an
  active keeper escort who is not the duty manager, and per-head
  add-ons may not exceed the guest count.
* Completion needs the balance paid in full and the actual guest
  count, which may exceed the booking but not the space capacity.
  Cancellation charges step up as the event approaches: nothing at
  60+ days out, half the deposit at 30-59, the deposit at 14-29,
  and the deposit plus half the balance inside 14 days. A no-show
  is charged the full total. Expired provisional holds cancel with
  a full refund of anything paid.
"""

from __future__ import annotations

from reefly import exhibits, keepers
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
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

SPACE_KINDS = (
    "gallery",
    "theatre",
    "classroom",
    "terrace",
    "atrium",
    "whole-aquarium",
)
SPACE_STATUSES = ("active", "retired")
CLIENT_KINDS = ("corporate", "private", "charity", "member", "school")
LAYOUTS = ("standing", "seated", "theatre")
BOOKING_STATUSES = (
    "enquiry",
    "provisional",
    "confirmed",
    "completed",
    "cancelled",
    "no-show",
)
BLOCKING_STATUSES = ("provisional", "confirmed", "completed", "no-show")
ADDON_KINDS = ("catering", "encounter", "tour", "av", "cleaning", "security")
PER_HEAD_ADDONS = ("catering", "encounter", "tour")
ESCORTED_ADDONS = ("encounter", "tour")
DISCOUNT_PERCENT = {"charity": 25, "member": 10}
HOLD_DAYS = 14
BALANCE_DUE_DAYS_BEFORE = 14
DAY_START_MINUTES = 8 * 60
DAY_END_MINUTES = 18 * 60
ENCOUNTER_MAX_GUESTS = 20
DUTY_MANAGER_ROLES = ("senior-keeper", "manager")


def hire_fee_cents(hourly_rate_cents: int, minutes: int, min_minutes: int) -> int:
    """Billable fee: the longer span, rounded up to the half hour."""
    billable = max(minutes, min_minutes)
    billable = ((billable + 29) // 30) * 30
    return (hourly_rate_cents * billable + 59) // 60


def deposit_due_cents(total_cents: int) -> int:
    return (total_cents + 3) // 4


def cancellation_charge_cents(
    total_cents: int, deposit_due: int, days_before: int
) -> int:
    if days_before >= 60:
        return 0
    if days_before >= 30:
        return deposit_due // 2
    if days_before >= 14:
        return deposit_due
    return deposit_due + (total_cents - deposit_due) // 2


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


# -- spaces


def _space_row(store: Store, code: str) -> Row:
    code = validate_code(code, "space code")
    row = store.one("SELECT * FROM hire_spaces WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"hire space {code} does not exist", code="space_not_found")
    return row


def _enrich_space(store: Store, space: Row) -> Row:
    space["after_hours_allowed"] = bool(space["after_hours_allowed"])
    space["bookings"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM hire_bookings WHERE space_code = ?"
            " AND status IN ('provisional', 'confirmed', 'completed')",
            (space["code"],),
        )
        or 0
    )
    return space


def create_space(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    standing_capacity: int,
    seated_capacity: int,
    hourly_rate_cents: int,
    exhibit_code: str | None = None,
    min_minutes: int = 120,
    setup_minutes: int = 60,
    teardown_minutes: int = 60,
    after_hours_allowed: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "space code")
    name = validate_text(name, "name", max_len=120)
    kind = validate_choice(kind, SPACE_KINDS, "kind")
    standing_capacity = validate_int(standing_capacity, "standing_capacity", minimum=1)
    seated_capacity = validate_int(seated_capacity, "seated_capacity", minimum=1)
    if seated_capacity > standing_capacity:
        raise ValidationError(
            f"seated capacity {seated_capacity} exceeds standing"
            f" capacity {standing_capacity}",
            code="capacity_order",
        )
    hourly_rate_cents = validate_int(hourly_rate_cents, "hourly_rate_cents", minimum=1)
    min_minutes = validate_int(min_minutes, "min_minutes", minimum=30, maximum=720)
    setup_minutes = validate_int(setup_minutes, "setup_minutes", minimum=0, maximum=240)
    teardown_minutes = validate_int(
        teardown_minutes, "teardown_minutes", minimum=0, maximum=240
    )
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM hire_spaces WHERE code = ?", (code,)):
        raise ConflictError(f"hire space {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO hire_spaces (code, name, kind, exhibit_code,"
            " standing_capacity, seated_capacity, hourly_rate_cents,"
            " min_minutes, setup_minutes, teardown_minutes,"
            " after_hours_allowed, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                exhibit["code"] if exhibit else None,
                standing_capacity,
                seated_capacity,
                hourly_rate_cents,
                min_minutes,
                setup_minutes,
                teardown_minutes,
                1 if after_hours_allowed else 0,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "hire.space_create",
            "hire_space",
            code,
            f"{kind} capacity {standing_capacity}/{seated_capacity}"
            f" at {hourly_rate_cents} cents/hour",
        )
    return get_space(store, code)


def get_space(store: Store, code: str) -> Row:
    return _enrich_space(store, _space_row(store, code))


def list_spaces(store: Store, *, status: str | None = None) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SPACE_STATUSES, "status"))
    sql = "SELECT * FROM hire_spaces"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_space(store, row) for row in store.all(sql, tuple(params))]


def retire_space(
    store: Store, actor: str, code: str, *, reason: str = "", on: str | None = None
) -> Row:
    space = _space_row(store, code)
    if space["status"] == "retired":
        raise ConflictError(
            f"hire space {space['code']} is already retired",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    future = int(
        store.scalar(
            "SELECT COUNT(*) FROM hire_bookings WHERE space_code = ?"
            " AND status IN ('provisional', 'confirmed') AND event_on >= ?",
            (space["code"], day),
        )
        or 0
    )
    if future:
        raise ConflictError(
            f"hire space {space['code']} has {future} upcoming booking(s);"
            " cancel or complete them before retiring it",
            code="space_has_bookings",
        )
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_spaces SET status = 'retired', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), space["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.space_retire",
            "hire_space",
            str(space["code"]),
            reason or f"retired on {day}",
        )
    return get_space(store, str(space["code"]))


# -- bookings


def _booking_row(store: Store, code: str) -> Row:
    code = validate_code(code, "booking code")
    row = store.one("SELECT * FROM hire_bookings WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"hire booking {code} does not exist", code="booking_not_found"
        )
    return row


def _capacity_for(space: Row, layout: str) -> int:
    if layout == "standing":
        return int(space["standing_capacity"])
    return int(space["seated_capacity"])


def _is_after_hours(start_minutes: int, end_minutes: int) -> bool:
    return start_minutes < DAY_START_MINUTES or end_minutes > DAY_END_MINUTES


def _enrich_booking(store: Store, booking: Row, as_of: str) -> Row:
    booking["start_time"] = format_minutes(int(booking["start_minutes"]))
    booking["end_time"] = format_minutes(int(booking["end_minutes"]))
    booking["after_hours"] = _is_after_hours(
        int(booking["start_minutes"]), int(booking["end_minutes"])
    )
    paid = int(booking["deposit_paid_cents"]) + int(booking["balance_paid_cents"])
    booking["paid_cents"] = paid
    booking["outstanding_cents"] = max(0, int(booking["total_cents"]) - paid)
    booking["balance_due_on"] = add_days(
        str(booking["event_on"]), -BALANCE_DUE_DAYS_BEFORE
    )
    booking["hold_expired"] = bool(
        booking["status"] == "provisional"
        and booking["hold_expires_on"]
        and str(booking["hold_expires_on"]) < as_of
    )
    booking["addons"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM hire_addons WHERE booking_code = ?",
            (booking["code"],),
        )
        or 0
    )
    return booking


def _check_overlap(
    store: Store,
    space: Row,
    *,
    event_on: str,
    start_minutes: int,
    end_minutes: int,
    exclude: str = "",
    as_of: str,
) -> None:
    """Refuse a span that collides with a blocking booking, buffers in."""
    setup = int(space["setup_minutes"])
    teardown = int(space["teardown_minutes"])
    rows = store.all(
        "SELECT code, status, start_minutes, end_minutes, hold_expires_on"
        " FROM hire_bookings WHERE space_code = ? AND event_on = ?"
        " AND code != ? AND status IN ('provisional', 'confirmed',"
        " 'completed', 'no-show')",
        (space["code"], event_on, exclude),
    )
    for row in rows:
        if (
            row["status"] == "provisional"
            and row["hold_expires_on"]
            and str(row["hold_expires_on"]) < as_of
        ):
            continue
        other_start = int(row["start_minutes"]) - setup
        other_end = int(row["end_minutes"]) + teardown
        if start_minutes - setup < other_end and other_start < end_minutes + teardown:
            raise ConflictError(
                f"space {space['code']} is already booked by {row['code']}"
                f" {format_minutes(int(row['start_minutes']))}-"
                f"{format_minutes(int(row['end_minutes']))} on {event_on}"
                f" (setup/teardown buffers included)",
                code="space_overlap",
            )


def _recompute_totals(store: Store, booking: Row) -> dict[str, int]:
    addons = int(
        store.scalar(
            "SELECT COALESCE(SUM(total_cents), 0) FROM hire_addons"
            " WHERE booking_code = ?",
            (booking["code"],),
        )
        or 0
    )
    total = int(booking["hire_fee_cents"]) - int(booking["discount_cents"]) + addons
    return {
        "addons_cents": addons,
        "total_cents": total,
        "deposit_due_cents": deposit_due_cents(total),
    }


def create_booking(
    store: Store,
    actor: str,
    *,
    code: str,
    space_code: str,
    client_name: str,
    client_kind: str,
    event_on: str,
    start_time: str,
    end_time: str,
    guests: int,
    layout: str = "standing",
    charity_number: str = "",
    contact_email: str = "",
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "booking code")
    space = _space_row(store, space_code)
    if space["status"] != "active":
        raise ConflictError(
            f"hire space {space['code']} is {space['status']}",
            code="space_not_active",
        )
    client_name = validate_text(client_name, "client_name", max_len=160)
    client_kind = validate_choice(client_kind, CLIENT_KINDS, "client_kind")
    charity_number = optional_text(charity_number, "charity_number", max_len=60)
    if client_kind == "charity" and not charity_number:
        raise ValidationError(
            "charity clients must give a charity number for the discount",
            code="charity_number_required",
        )
    contact_email = optional_text(contact_email, "contact_email", max_len=200)
    if contact_email and "@" not in contact_email:
        raise ValidationError("contact_email must contain @", code="invalid_email")
    event = parse_date(event_on, "event_on")
    day = date_or_today(on, "on")
    if event < day:
        raise ValidationError(f"event {event} is before today {day}", code="date_order")
    start = parse_time_minutes(start_time, "start_time")
    end = parse_time_minutes(end_time, "end_time")
    if end <= start:
        raise ValidationError(
            f"end {end_time} must be after start {start_time}", code="time_order"
        )
    if _is_after_hours(start, end) and not space["after_hours_allowed"]:
        raise ConflictError(
            f"space {space['code']} does not allow after-hours hire"
            f" ({start_time}-{end_time})",
            code="after_hours_not_allowed",
        )
    layout = validate_choice(layout, LAYOUTS, "layout")
    guests = validate_int(guests, "guests", minimum=1)
    capacity = _capacity_for(space, layout)
    if guests > capacity:
        raise ConflictError(
            f"{guests} guests exceed the {layout} capacity {capacity}"
            f" of space {space['code']}",
            code="capacity_exceeded",
        )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM hire_bookings WHERE code = ?", (code,)):
        raise ConflictError(
            f"hire booking {code} already exists", code="already_exists"
        )
    fee = hire_fee_cents(
        int(space["hourly_rate_cents"]), end - start, int(space["min_minutes"])
    )
    discount = fee * DISCOUNT_PERCENT.get(client_kind, 0) // 100
    total = fee - discount
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO hire_bookings (code, space_code, client_name,"
            " client_kind, charity_number, contact_email, event_on,"
            " start_minutes, end_minutes, layout, guests, hire_fee_cents,"
            " discount_cents, total_cents, deposit_due_cents, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                space["code"],
                client_name,
                client_kind,
                charity_number,
                contact_email,
                event,
                start,
                end,
                layout,
                guests,
                fee,
                discount,
                total,
                deposit_due_cents(total),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "hire.create",
            "hire_booking",
            code,
            f"{client_name} ({client_kind}) in {space['code']} on {event}"
            f" {start_time}-{end_time}, {guests} guests, total {total} cents",
        )
    return get_booking(store, code, as_of=day)


def get_booking(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_booking(store, _booking_row(store, code), day)


def list_bookings(
    store: Store,
    *,
    status: str | None = None,
    space_code: str | None = None,
    client_kind: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    if space_code is not None:
        clauses.append("space_code = ?")
        params.append(validate_code(space_code, "space code"))
    if client_kind is not None:
        clauses.append("client_kind = ?")
        params.append(validate_choice(client_kind, CLIENT_KINDS, "client_kind"))
    sql = "SELECT * FROM hire_bookings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY event_on, start_minutes, code LIMIT ?"
    params.append(limit)
    return [_enrich_booking(store, row, day) for row in store.all(sql, tuple(params))]


def hold_booking(
    store: Store,
    actor: str,
    code: str,
    *,
    hold_days: int = HOLD_DAYS,
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] != "enquiry":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; only an"
            " enquiry can be held",
            code="invalid_transition",
        )
    hold_days = validate_int(hold_days, "hold_days", minimum=1, maximum=60)
    day = date_or_today(on, "on")
    if str(booking["event_on"]) < day:
        raise ConflictError(
            f"booking {booking['code']} event {booking['event_on']} has passed",
            code="event_passed",
        )
    space = _space_row(store, str(booking["space_code"]))
    _check_overlap(
        store,
        space,
        event_on=str(booking["event_on"]),
        start_minutes=int(booking["start_minutes"]),
        end_minutes=int(booking["end_minutes"]),
        exclude=str(booking["code"]),
        as_of=day,
    )
    expires = min(add_days(day, hold_days), str(booking["event_on"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET status = 'provisional',"
            " hold_expires_on = ?, updated_at = ? WHERE code = ?",
            (expires, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.hold",
            "hire_booking",
            str(booking["code"]),
            f"provisional hold until {expires}",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def add_addon(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    quantity: int,
    unit_cents: int,
    description: str = "",
    keeper_code: str | None = None,
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] not in ("enquiry", "provisional"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; add-ons"
            " are set before confirmation",
            code="invalid_transition",
        )
    kind = validate_choice(kind, ADDON_KINDS, "kind")
    quantity = validate_int(quantity, "quantity", minimum=1)
    unit_cents = validate_int(unit_cents, "unit_cents", minimum=0)
    description = optional_text(description, "description", max_len=200)
    if kind in PER_HEAD_ADDONS:
        if quantity > int(booking["guests"]):
            raise ConflictError(
                f"{kind} for {quantity} exceeds the {booking['guests']}"
                " booked guests",
                code="addon_exceeds_guests",
            )
    elif quantity != 1:
        raise ValidationError(
            f"{kind} is a flat add-on; quantity must be 1",
            code="addon_quantity",
        )
    if kind == "encounter" and quantity > ENCOUNTER_MAX_GUESTS:
        raise ConflictError(
            f"an animal encounter takes at most {ENCOUNTER_MAX_GUESTS}"
            f" guests, not {quantity}",
            code="encounter_capacity",
        )
    keeper = None
    if kind in ESCORTED_ADDONS:
        if not keeper_code:
            raise ConflictError(
                f"a {kind} add-on needs a keeper escort",
                code="escort_required",
            )
        keeper = _require_active_keeper(store, keeper_code, f"escort a {kind}")
        if keeper["code"] == booking["duty_manager_code"]:
            raise ConflictError(
                "the escort must differ from the duty manager",
                code="escort_not_independent",
            )
    elif keeper_code:
        keeper = _require_active_keeper(store, keeper_code, "staff an add-on")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO hire_addons (booking_code, kind, description,"
            " quantity, unit_cents, total_cents, keeper_code, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking["code"],
                kind,
                description,
                quantity,
                unit_cents,
                quantity * unit_cents,
                keeper["code"] if keeper else None,
                now_iso(),
            ),
        )
        addon_id = int(require_row(cursor.lastrowid, "add-on id"))
        totals = _recompute_totals(store, booking)
        conn.execute(
            "UPDATE hire_bookings SET addons_cents = ?, total_cents = ?,"
            " deposit_due_cents = ?, updated_at = ? WHERE code = ?",
            (
                totals["addons_cents"],
                totals["total_cents"],
                totals["deposit_due_cents"],
                now_iso(),
                booking["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "hire.addon",
            "hire_booking",
            str(booking["code"]),
            f"{kind} x{quantity} at {unit_cents} cents on {day}",
        )
    return require_row(
        store.one("SELECT * FROM hire_addons WHERE id = ?", (addon_id,)), "add-on"
    )


def list_addons(store: Store, code: str) -> list[Row]:
    booking = _booking_row(store, code)
    return store.all(
        "SELECT * FROM hire_addons WHERE booking_code = ? ORDER BY id",
        (booking["code"],),
    )


def set_duty_manager(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] not in ("enquiry", "provisional", "confirmed"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; the duty"
            " manager is set on a live booking",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "be duty manager")
    if keeper["role"] not in DUTY_MANAGER_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; duty managers"
            " are senior-keeper or manager",
            code="duty_manager_role_required",
        )
    escort = store.scalar(
        "SELECT COUNT(*) FROM hire_addons WHERE booking_code = ?"
        " AND keeper_code = ?",
        (booking["code"], keeper["code"]),
    )
    if escort:
        raise ConflictError(
            f"keeper {keeper['code']} already escorts an add-on on this"
            " booking and cannot also be duty manager",
            code="escort_not_independent",
        )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET duty_manager_code = ?, updated_at = ?"
            " WHERE code = ?",
            (keeper["code"], now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.duty_manager",
            "hire_booking",
            str(booking["code"]),
            f"duty manager {keeper['code']} on {day}",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def record_payment(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    kind = validate_choice(kind, ("deposit", "balance"), "kind")
    amount_cents = validate_int(amount_cents, "amount_cents", minimum=1)
    if kind == "deposit" and booking["status"] not in ("provisional", "confirmed"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; deposits"
            " are taken on a provisional or confirmed booking",
            code="invalid_transition",
        )
    if kind == "balance" and booking["status"] not in ("confirmed", "completed"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; the balance"
            " is taken once confirmed",
            code="invalid_transition",
        )
    paid = int(booking["deposit_paid_cents"]) + int(booking["balance_paid_cents"])
    if paid + amount_cents > int(booking["total_cents"]):
        raise ConflictError(
            f"payment of {amount_cents} cents would take paid to"
            f" {paid + amount_cents}, over the total"
            f" {booking['total_cents']} cents",
            code="overpayment",
        )
    column = "deposit_paid_cents" if kind == "deposit" else "balance_paid_cents"
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            f"UPDATE hire_bookings SET {column} = {column} + ?,"  # noqa: S608
            " updated_at = ? WHERE code = ?",
            (amount_cents, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            f"hire.pay_{kind}",
            "hire_booking",
            str(booking["code"]),
            f"{kind} payment {amount_cents} cents on {day}",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def confirm_booking(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] != "provisional":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; only a"
            " provisional booking confirms",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if booking["hold_expires_on"] and str(booking["hold_expires_on"]) < day:
        raise ConflictError(
            f"the hold on booking {booking['code']} expired"
            f" {booking['hold_expires_on']}; hold it again first",
            code="hold_expired",
        )
    if int(booking["deposit_paid_cents"]) < int(booking["deposit_due_cents"]):
        raise ConflictError(
            f"booking {booking['code']} deposit paid"
            f" {booking['deposit_paid_cents']} of"
            f" {booking['deposit_due_cents']} cents due",
            code="deposit_unpaid",
        )
    space = _space_row(store, str(booking["space_code"]))
    if space["status"] != "active":
        raise ConflictError(
            f"hire space {space['code']} is {space['status']}",
            code="space_not_active",
        )
    if space["exhibit_code"]:
        exhibit = exhibits.get_exhibit(store, str(space["exhibit_code"]))
        if exhibit["status"] != "open":
            raise ConflictError(
                f"exhibit {exhibit['code']} is {exhibit['status']}; the"
                " booking cannot confirm into a closed gallery",
                code="exhibit_not_open",
            )
    if _is_after_hours(int(booking["start_minutes"]), int(booking["end_minutes"])):
        if not booking["duty_manager_code"]:
            raise ConflictError(
                f"booking {booking['code']} runs after hours and needs a"
                " duty manager before confirmation",
                code="duty_manager_required",
            )
        _require_active_keeper(
            store, str(booking["duty_manager_code"]), "be duty manager"
        )
    _check_overlap(
        store,
        space,
        event_on=str(booking["event_on"]),
        start_minutes=int(booking["start_minutes"]),
        end_minutes=int(booking["end_minutes"]),
        exclude=str(booking["code"]),
        as_of=day,
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET status = 'confirmed', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.confirm",
            "hire_booking",
            str(booking["code"]),
            f"confirmed on {day} for {booking['event_on']}",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def complete_booking(
    store: Store,
    actor: str,
    code: str,
    *,
    actual_guests: int,
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] != "confirmed":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; only a"
            " confirmed booking completes",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day < str(booking["event_on"]):
        raise ValidationError(
            f"completion {day} is before the event {booking['event_on']}",
            code="date_order",
        )
    actual_guests = validate_int(actual_guests, "actual_guests", minimum=0)
    space = _space_row(store, str(booking["space_code"]))
    capacity = _capacity_for(space, str(booking["layout"]))
    if actual_guests > capacity:
        raise ConflictError(
            f"{actual_guests} actual guests exceed the"
            f" {booking['layout']} capacity {capacity} of"
            f" space {space['code']}",
            code="capacity_exceeded",
        )
    paid = int(booking["deposit_paid_cents"]) + int(booking["balance_paid_cents"])
    if paid < int(booking["total_cents"]):
        raise ConflictError(
            f"booking {booking['code']} has paid {paid} of"
            f" {booking['total_cents']} cents; settle the balance first",
            code="balance_unpaid",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET status = 'completed',"
            " actual_guests = ?, completed_on = ?, updated_at = ?"
            " WHERE code = ?",
            (actual_guests, day, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.complete",
            "hire_booking",
            str(booking["code"]),
            f"completed with {actual_guests} guests on {day}",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def cancel_booking(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] not in ("enquiry", "provisional", "confirmed"):
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']} and cannot"
            " be cancelled",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    paid = int(booking["deposit_paid_cents"]) + int(booking["balance_paid_cents"])
    if booking["status"] == "enquiry":
        charge = 0
    else:
        charge = cancellation_charge_cents(
            int(booking["total_cents"]),
            int(booking["deposit_due_cents"]),
            days_between(day, str(booking["event_on"])),
        )
    refund = max(0, paid - charge)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET status = 'cancelled',"
            " cancellation_charge_cents = ?, refund_cents = ?,"
            " cancelled_on = ?, cancel_reason = ?, updated_at = ?"
            " WHERE code = ?",
            (charge, refund, day, reason, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.cancel",
            "hire_booking",
            str(booking["code"]),
            f"cancelled on {day}: charge {charge} cents,"
            f" refund {refund} cents" + (f" ({reason})" if reason else ""),
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def mark_no_show(store: Store, actor: str, code: str, *, on: str | None = None) -> Row:
    booking = _booking_row(store, code)
    if booking["status"] != "confirmed":
        raise ConflictError(
            f"booking {booking['code']} is {booking['status']}; only a"
            " confirmed booking can no-show",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day <= str(booking["event_on"]):
        raise ValidationError(
            f"no-show on {day} is not after the event {booking['event_on']}",
            code="date_order",
        )
    charge = int(booking["total_cents"])
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE hire_bookings SET status = 'no-show',"
            " cancellation_charge_cents = ?, refund_cents = 0,"
            " cancelled_on = ?, updated_at = ? WHERE code = ?",
            (charge, day, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "hire.no_show",
            "hire_booking",
            str(booking["code"]),
            f"no-show for {booking['event_on']}; charged {charge} cents",
        )
    return get_booking(store, str(booking["code"]), as_of=day)


def expire_holds(store: Store, actor: str, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    expired = store.all(
        "SELECT * FROM hire_bookings WHERE status = 'provisional'"
        " AND hold_expires_on IS NOT NULL AND hold_expires_on < ?"
        " ORDER BY code",
        (day,),
    )
    results: list[Row] = []
    for booking in expired:
        paid = int(booking["deposit_paid_cents"]) + int(booking["balance_paid_cents"])
        with store.mutate(actor) as conn:
            conn.execute(
                "UPDATE hire_bookings SET status = 'cancelled',"
                " cancellation_charge_cents = 0, refund_cents = ?,"
                " cancelled_on = ?, cancel_reason = 'hold expired',"
                " updated_at = ? WHERE code = ?",
                (paid, day, now_iso(), booking["code"]),
            )
            store.audit(
                conn,
                actor,
                "hire.hold_expired",
                "hire_booking",
                str(booking["code"]),
                f"hold expired {booking['hold_expires_on']};" f" refunded {paid} cents",
            )
        results.append(get_booking(store, str(booking["code"]), as_of=day))
    return results


# -- due list and report


def due_hire(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for booking in list_bookings(store, as_of=day, limit=1000):
        status = str(booking["status"])
        if status == "provisional" and booking["hold_expired"]:
            due.append(
                {
                    "code": booking["code"],
                    "kind": "hold-expired",
                    "space_code": booking["space_code"],
                    "reason": f"hold expired {booking['hold_expires_on']};"
                    " expire it or re-hold",
                    "overdue": True,
                }
            )
        elif status == "provisional" and booking["hold_expires_on"]:
            left = days_between(day, str(booking["hold_expires_on"]))
            if left <= 3:
                due.append(
                    {
                        "code": booking["code"],
                        "kind": "hold-expiring",
                        "space_code": booking["space_code"],
                        "reason": f"hold expires {booking['hold_expires_on']}"
                        f" with deposit {booking['deposit_paid_cents']} of"
                        f" {booking['deposit_due_cents']} cents paid",
                        "overdue": False,
                    }
                )
        if (
            status == "provisional"
            and days_between(day, str(booking["event_on"])) <= 7
            and str(booking["event_on"]) >= day
        ):
            due.append(
                {
                    "code": booking["code"],
                    "kind": "event-soon-unconfirmed",
                    "space_code": booking["space_code"],
                    "reason": f"event {booking['event_on']} is still" " provisional",
                    "overdue": False,
                }
            )
        if (
            status == "confirmed"
            and int(booking["outstanding_cents"]) > 0
            and str(booking["balance_due_on"]) <= day
        ):
            due.append(
                {
                    "code": booking["code"],
                    "kind": "balance-overdue",
                    "space_code": booking["space_code"],
                    "reason": f"balance {booking['outstanding_cents']} cents"
                    f" was due {booking['balance_due_on']}"
                    f" for event {booking['event_on']}",
                    "overdue": True,
                }
            )
        if (
            status in ("provisional", "confirmed")
            and booking["after_hours"]
            and not booking["duty_manager_code"]
        ):
            due.append(
                {
                    "code": booking["code"],
                    "kind": "duty-manager-missing",
                    "space_code": booking["space_code"],
                    "reason": "after-hours booking has no duty manager",
                    "overdue": status == "confirmed",
                }
            )
        if status == "confirmed" and str(booking["event_on"]) < day:
            due.append(
                {
                    "code": booking["code"],
                    "kind": "event-passed-open",
                    "space_code": booking["space_code"],
                    "reason": f"event {booking['event_on']} passed;"
                    " complete it or mark no-show",
                    "overdue": True,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def hire_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN status IN ('confirmed', 'completed', 'no-show')"
            "   THEN total_cents ELSE 0 END) AS booked_cents,"
            " SUM(deposit_paid_cents + balance_paid_cents) AS collected_cents,"
            " SUM(refund_cents) AS refund_cents,"
            " SUM(cancellation_charge_cents) AS charge_cents,"
            " SUM(discount_cents) AS discount_cents,"
            " SUM(addons_cents) AS addons_cents,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled,"
            " SUM(CASE WHEN status = 'no-show' THEN 1 ELSE 0 END) AS no_shows,"
            " AVG(CASE WHEN status = 'completed' THEN actual_guests END)"
            "   AS avg_actual_guests"
            " FROM hire_bookings WHERE event_on BETWEEN ? AND ?",
            (start, day),
        ),
        "hire totals",
    )
    by_status = store.all(
        "SELECT status, COUNT(*) AS bookings,"
        " COALESCE(SUM(total_cents), 0) AS total_cents"
        " FROM hire_bookings WHERE event_on BETWEEN ? AND ?"
        " GROUP BY status ORDER BY status",
        (start, day),
    )
    by_client = store.all(
        "SELECT client_kind, COUNT(*) AS bookings,"
        " COALESCE(SUM(total_cents), 0) AS total_cents,"
        " COALESCE(SUM(discount_cents), 0) AS discount_cents"
        " FROM hire_bookings WHERE event_on BETWEEN ? AND ?"
        " GROUP BY client_kind ORDER BY bookings DESC, client_kind",
        (start, day),
    )
    by_space = store.all(
        "SELECT space_code, COUNT(*) AS bookings,"
        " COALESCE(SUM(end_minutes - start_minutes), 0) AS booked_minutes,"
        " COALESCE(SUM(total_cents), 0) AS total_cents"
        " FROM hire_bookings WHERE event_on BETWEEN ? AND ?"
        " AND status IN ('confirmed', 'completed', 'no-show')"
        " GROUP BY space_code ORDER BY bookings DESC, space_code",
        (start, day),
    )
    for row in by_space:
        row["booked_hours"] = round(int(row["booked_minutes"]) / 60, 2)
    addon_kinds = store.all(
        "SELECT a.kind, COUNT(*) AS addons,"
        " COALESCE(SUM(a.total_cents), 0) AS total_cents"
        " FROM hire_addons a JOIN hire_bookings b"
        "   ON b.code = a.booking_code"
        " WHERE b.event_on BETWEEN ? AND ?"
        " GROUP BY a.kind ORDER BY total_cents DESC, a.kind",
        (start, day),
    )
    bookings = int(totals["n"] or 0)
    cancelled = int(totals["cancelled"] or 0)
    avg_guests = totals["avg_actual_guests"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "bookings": bookings,
        "completed": int(totals["completed"] or 0),
        "cancelled": cancelled,
        "no_shows": int(totals["no_shows"] or 0),
        "cancellation_percent": percent(float(cancelled), float(bookings)),
        "booked_cents": int(totals["booked_cents"] or 0),
        "collected_cents": int(totals["collected_cents"] or 0),
        "refund_cents": int(totals["refund_cents"] or 0),
        "cancellation_charge_cents": int(totals["charge_cents"] or 0),
        "discount_cents": int(totals["discount_cents"] or 0),
        "addons_cents": int(totals["addons_cents"] or 0),
        "avg_actual_guests": (
            round(float(avg_guests), 2) if avg_guests is not None else None
        ),
        "by_status": by_status,
        "by_client_kind": by_client,
        "by_space": by_space,
        "addons_by_kind": addon_kinds,
        "due": len(due_hire(store, as_of=day)),
    }
