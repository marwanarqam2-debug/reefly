"""Timed-entry admissions: entry slots, reservations and waitlists.

Daily capacity (``visitors.py``) stops the building overfilling over a
whole day, but a Saturday still arrives all at 11:00. Timed entry
spreads it:

* An entry slot is a dated window (optionally for one exhibit) with
  its own capacity. Overlapping slots for the same space may not
  promise more places together than the space holds, so two galleries
  timetables cannot quietly double-sell the same floor. A share of
  each slot can be reserved for members; general reservations cannot
  eat into it, members may use the whole slot.
* A reservation binds a party to a slot through something real: a
  ticket sale valid on the slot date with admissions to spare, a live
  member whose household plus guest passes cover the party, a
  confirmed group booking visiting that day, a complimentary entry
  with a reason, or a walk-up party. The same ticket, passes or group
  places cannot be promised to two slots at once.
* A full slot waitlists instead of refusing when asked; cancelling a
  reservation promotes the earliest waitlisted party that fits,
  honouring the member reserve.
* Check-in happens on the slot date inside an early/late window and
  is the admission: it writes the admissions row, redeems ticket
  quantity, burns guest passes and checks the group booking in, all
  under the daily capacity rule. Reserved parties that never arrive
  sweep to no-show after their slot, which feeds the utilisation
  report (fill, member share, no-show rate, peak slot).
"""

from __future__ import annotations

from reefly import visitors
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.groups import get_group
from reefly.store import Row, Store
from reefly.values import (
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
)

SLOT_STATUSES = ("open", "closed", "cancelled")
RESERVATION_KINDS = ("ticket", "member", "group", "comp", "walkup")
RESERVATION_STATUSES = ("reserved", "waitlisted", "checked-in", "no-show", "cancelled")
LIVE_RESERVATION_STATUSES = ("reserved", "waitlisted")

EARLY_CHECKIN_MINUTES = 30
LATE_CHECKIN_MINUTES = 60


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _member_live_on(member: Row, on: str) -> bool:
    return member["status"] == "active" and str(member["joined_on"]) <= on <= str(
        member["expires_on"]
    )


# -- slots -----------------------------------------------------------------------------


def _space_capacity(store: Store, exhibit_code: str | None) -> int:
    """Capacity of the space a slot sells; 0 means not configured."""
    if exhibit_code:
        return int(get_exhibit(store, exhibit_code)["visitor_capacity"] or 0)
    return visitors.daily_capacity(store)


def _check_overlap_capacity(
    store: Store,
    *,
    exhibit_code: str | None,
    slot_date: str,
    start_minutes: int,
    end_minutes: int,
    capacity: int,
    exclude_code: str | None = None,
) -> None:
    space = _space_capacity(store, exhibit_code)
    if space <= 0:
        return
    if capacity > space:
        raise ConflictError(
            f"slot capacity {capacity} exceeds the space capacity {space}",
            code="slot_capacity_exceeded",
        )
    rows = store.all(
        "SELECT code, start_minutes, end_minutes, capacity FROM entry_slots"
        " WHERE slot_date = ? AND status = 'open'"
        " AND exhibit_code IS ? AND code != ?",
        (slot_date, exhibit_code, exclude_code or ""),
    )
    promised = capacity
    for row in rows:
        if (
            start_minutes < int(row["end_minutes"])
            and int(row["start_minutes"]) < end_minutes
        ):
            promised += int(row["capacity"])
    if promised > space:
        raise ConflictError(
            f"overlapping slots on {slot_date} would promise {promised}"
            f" places against a space capacity of {space}",
            code="slot_capacity_exceeded",
        )


def create_slot(
    store: Store,
    actor: str,
    *,
    code: str,
    slot_date: str,
    start_time: str,
    end_time: str,
    capacity: int,
    exhibit_code: str | None = None,
    member_reserve_percent: int = 0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "slot code")
    day = parse_date(slot_date, "slot_date")
    start = parse_time_minutes(start_time, "start_time")
    end = parse_time_minutes(end_time, "end_time")
    if end <= start:
        raise ValidationError(
            "slot end_time must be after start_time", code="invalid_range"
        )
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=100_000)
    reserve_pct = validate_int(
        member_reserve_percent, "member_reserve_percent", minimum=0, maximum=90
    )
    exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
    if exhibit and exhibit["status"] != "open":
        raise ConflictError(
            f"exhibit {exhibit['code']} is {exhibit['status']}",
            code="exhibit_not_open",
        )
    _check_overlap_capacity(
        store,
        exhibit_code=str(exhibit["code"]) if exhibit else None,
        slot_date=day,
        start_minutes=start,
        end_minutes=end,
        capacity=capacity,
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM entry_slots WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"slot {code} already exists", code="slot_exists")
        conn.execute(
            "INSERT INTO entry_slots (code, exhibit_code, slot_date,"
            " start_minutes, end_minutes, capacity,"
            " member_reserve_percent, status, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
            (
                code,
                exhibit["code"] if exhibit else None,
                day,
                start,
                end,
                capacity,
                reserve_pct,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "entry_slot",
            code,
            f"{day} {format_minutes(start)}-{format_minutes(end)}"
            f" capacity {capacity}",
        )
    return get_slot(store, code)


def generate_slots(
    store: Store,
    actor: str,
    *,
    code_prefix: str,
    slot_date: str,
    first_start: str,
    last_start: str,
    interval_minutes: int,
    duration_minutes: int,
    capacity: int,
    exhibit_code: str | None = None,
    member_reserve_percent: int = 0,
) -> list[Row]:
    """Create a day's run of slots in one transaction, or none of them."""
    prefix = validate_code(code_prefix, "code_prefix")
    day = parse_date(slot_date, "slot_date")
    first = parse_time_minutes(first_start, "first_start")
    last = parse_time_minutes(last_start, "last_start")
    interval = validate_int(
        interval_minutes, "interval_minutes", minimum=5, maximum=720
    )
    duration = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=720
    )
    if last < first:
        raise ValidationError("last_start is before first_start", code="invalid_range")
    starts = list(range(first, last + 1, interval))
    if len(starts) > 96:
        raise ValidationError(
            f"that makes {len(starts)} slots; the cap is 96 a day",
            code="too_many_slots",
        )
    codes = [f"{prefix}-{format_minutes(start).replace(':', '')}" for start in starts]
    # Validate the whole run (including overlap against itself and any
    # existing slots) before writing anything.
    exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
    exhibit_code = str(exhibit["code"]) if exhibit else None
    space = _space_capacity(store, exhibit_code)
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=100_000)
    if space > 0:
        for start in starts:
            overlapping = sum(
                1
                for other in starts
                if start < other + duration and other < start + duration
            )
            if overlapping * capacity > space:
                raise ConflictError(
                    f"{overlapping} overlapping slots of {capacity} would"
                    f" promise {overlapping * capacity} places against a"
                    f" space capacity of {space}",
                    code="slot_capacity_exceeded",
                )
            _check_overlap_capacity(
                store,
                exhibit_code=exhibit_code,
                slot_date=day,
                start_minutes=start,
                end_minutes=start + duration,
                capacity=capacity,
            )
    reserve_pct = validate_int(
        member_reserve_percent, "member_reserve_percent", minimum=0, maximum=90
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        for code, start in zip(codes, starts, strict=True):
            if conn.execute(
                "SELECT 1 FROM entry_slots WHERE code = ?", (code,)
            ).fetchone():
                raise ConflictError(f"slot {code} already exists", code="slot_exists")
            conn.execute(
                "INSERT INTO entry_slots (code, exhibit_code, slot_date,"
                " start_minutes, end_minutes, capacity,"
                " member_reserve_percent, status, notes, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', '',"
                " ?, ?)",
                (
                    code,
                    exhibit_code,
                    day,
                    start,
                    start + duration,
                    capacity,
                    reserve_pct,
                    now,
                    now,
                ),
            )
        store.audit(
            conn,
            actor,
            "generate",
            "entry_slot",
            prefix,
            f"{len(codes)} slots on {day} every {interval} minutes",
        )
    return [get_slot(store, code) for code in codes]


def _slot_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    row["start_time"] = format_minutes(int(row["start_minutes"]))
    row["end_time"] = format_minutes(int(row["end_minutes"]))
    row["member_reserve_seats"] = (
        int(row["capacity"]) * int(row["member_reserve_percent"]) // 100
    )
    counts = {
        str(r["status"]): int(r["party"])
        for r in store.all(
            "SELECT status, COALESCE(SUM(party_size), 0) AS party"
            " FROM slot_reservations WHERE slot_code = ? GROUP BY status",
            (row["code"],),
        )
    }
    row["reserved_party"] = counts.get("reserved", 0)
    row["waitlisted_party"] = counts.get("waitlisted", 0)
    row["checked_in_party"] = counts.get("checked-in", 0)
    row["no_show_party"] = counts.get("no-show", 0)
    row["places_left"] = max(
        0, int(row["capacity"]) - row["reserved_party"] - row["checked_in_party"]
    )
    row["utilisation_percent"] = percent(
        row["reserved_party"] + row["checked_in_party"], int(row["capacity"])
    )
    return row


def get_slot(store: Store, code: str) -> Row:
    code = validate_code(code, "slot code")
    row = store.one("SELECT * FROM entry_slots WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"slot {code} does not exist", code="slot_not_found")
    return _slot_extras(store, row)


def list_slots(
    store: Store,
    *,
    slot_date: str | None = None,
    exhibit_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM entry_slots WHERE 1 = 1"
    params: list[object] = []
    if slot_date:
        sql += " AND slot_date = ?"
        params.append(parse_date(slot_date, "slot_date"))
    if exhibit_code:
        sql += " AND exhibit_code = ?"
        params.append(get_exhibit(store, exhibit_code)["code"])
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, SLOT_STATUSES, "status"))
    sql += " ORDER BY slot_date, start_minutes, code"
    return [_slot_extras(store, row) for row in store.all(sql, tuple(params))]


def set_slot_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    slot = get_slot(store, code)
    status = validate_choice(status, SLOT_STATUSES, "status")
    if slot["status"] == "cancelled" and status != "cancelled":
        raise ConflictError(f"slot {slot['code']} is cancelled", code="slot_cancelled")
    if status == "cancelled" and (slot["reserved_party"] or slot["waitlisted_party"]):
        raise ConflictError(
            f"slot {slot['code']} still holds"
            f" {slot['reserved_party']} reserved and"
            f" {slot['waitlisted_party']} waitlisted visitors;"
            " cancel their reservations first",
            code="slot_has_reservations",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE entry_slots SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), slot["code"]),
        )
        store.audit(
            conn,
            actor,
            "slot-status",
            "entry_slot",
            str(slot["code"]),
            f"{slot['status']}->{status} {reason}".strip(),
        )
    return get_slot(store, str(slot["code"]))


# -- reservations ----------------------------------------------------------------------


def _places_available(store: Store, slot: Row, kind: str) -> int:
    """Places a new party of ``kind`` may take in this slot right now."""
    taken = int(
        store.scalar(
            "SELECT COALESCE(SUM(party_size), 0) FROM slot_reservations"
            " WHERE slot_code = ? AND status IN ('reserved', 'checked-in')",
            (slot["code"],),
        )
        or 0
    )
    available = int(slot["capacity"]) - taken
    if kind != "member":
        non_member_taken = int(
            store.scalar(
                "SELECT COALESCE(SUM(party_size), 0) FROM slot_reservations"
                " WHERE slot_code = ? AND kind != 'member'"
                " AND status IN ('reserved', 'checked-in')",
                (slot["code"],),
            )
            or 0
        )
        general_pool = int(slot["capacity"]) - int(slot["member_reserve_seats"])
        available = min(available, general_pool - non_member_taken)
    return max(0, available)


def _check_kind_reference(
    store: Store,
    slot: Row,
    *,
    kind: str,
    party_size: int,
    sale_id: int | None,
    member_code: str | None,
    group_code: str | None,
    reason: str,
) -> Row:
    """Validate the thing a reservation is bound to; return its refs."""
    refs: Row = {"sale_id": None, "member_code": None, "group_code": None}
    slot_date = str(slot["slot_date"])
    if kind == "ticket":
        if sale_id is None:
            raise ValidationError(
                "a ticket reservation needs --sale", code="sale_required"
            )
        sale = visitors.get_sale(store, sale_id)
        if sale["status"] == "refunded":
            raise ConflictError(f"sale {sale_id} was refunded", code="sale_refunded")
        if not (str(sale["valid_from"]) <= slot_date <= str(sale["valid_until"])):
            raise ConflictError(
                f"sale {sale_id} is valid {sale['valid_from']}.."
                f"{sale['valid_until']}, which does not cover the"
                f" {slot_date} slot",
                code="ticket_not_valid_on",
            )
        promised = int(
            store.scalar(
                "SELECT COALESCE(SUM(party_size), 0) FROM slot_reservations"
                " WHERE sale_id = ? AND status = 'reserved'",
                (sale_id,),
            )
            or 0
        )
        remaining = int(sale["quantity"]) - int(sale["redeemed_quantity"]) - promised
        if party_size > remaining:
            raise ConflictError(
                f"only {remaining} admission(s) on sale {sale_id} are"
                " unpromised; the rest are redeemed or reserved",
                code="ticket_exhausted",
            )
        refs["sale_id"] = sale_id
    elif kind == "member":
        if not member_code:
            raise ValidationError(
                "a member reservation needs --member", code="member_required"
            )
        member = visitors.get_member(store, member_code)
        if not _member_live_on(member, slot_date):
            raise ConflictError(
                f"member {member['code']} is not live on {slot_date}"
                f" (status {member['status']}, expires"
                f" {member['expires_on']})",
                code="member_not_live",
            )
        guests = max(0, party_size - int(member["household_size"]))
        promised_guests = 0
        for other in store.all(
            "SELECT party_size FROM slot_reservations"
            " WHERE member_code = ? AND status = 'reserved'",
            (member["code"],),
        ):
            promised_guests += max(
                0, int(other["party_size"]) - int(member["household_size"])
            )
        if guests + promised_guests > int(member["guest_passes_remaining"]):
            raise ConflictError(
                f"party needs {guests} guest pass(es) and"
                f" {promised_guests} are already promised, but only"
                f" {member['guest_passes_remaining']} remain",
                code="guest_passes_exhausted",
            )
        refs["member_code"] = member["code"]
    elif kind == "group":
        if not group_code:
            raise ValidationError(
                "a group reservation needs --group", code="group_required"
            )
        group = get_group(store, group_code)
        if group["status"] != "confirmed":
            raise ConflictError(
                f"group {group['code']} is {group['status']}; only a"
                " confirmed group reserves a slot",
                code="group_not_confirmed",
            )
        if str(group["visit_on"]) != slot_date:
            raise ConflictError(
                f"group {group['code']} visits on {group['visit_on']},"
                f" not {slot_date}",
                code="wrong_day",
            )
        booked = int(group["adults"]) + int(group["children"])
        promised = int(
            store.scalar(
                "SELECT COALESCE(SUM(party_size), 0) FROM slot_reservations"
                " WHERE group_code = ? AND status = 'reserved'",
                (group["code"],),
            )
            or 0
        )
        if party_size + promised > booked:
            raise ConflictError(
                f"group {group['code']} booked {booked} places and"
                f" {promised} are already reserved",
                code="group_places_exceeded",
            )
        refs["group_code"] = group["code"]
    elif kind == "comp":
        if not reason.strip():
            raise ValidationError(
                "a complimentary reservation needs a reason",
                code="reason_required",
            )
    return refs


def reserve(
    store: Store,
    actor: str,
    *,
    code: str,
    slot_code: str,
    kind: str,
    party_size: int = 1,
    sale_id: int | None = None,
    member_code: str | None = None,
    group_code: str | None = None,
    contact_name: str = "",
    reason: str = "",
    waitlist: bool = False,
    reserved_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "reservation code")
    kind = validate_choice(kind, RESERVATION_KINDS, "kind")
    party_size = validate_int(party_size, "party_size", minimum=1, maximum=2000)
    slot = get_slot(store, slot_code)
    if slot["status"] != "open":
        raise ConflictError(
            f"slot {slot['code']} is {slot['status']}", code="slot_not_open"
        )
    reserved = _date_or_today(reserved_on, "reserved_on")
    if reserved > str(slot["slot_date"]):
        raise ValidationError(
            f"slot {slot['code']} was on {slot['slot_date']}; it cannot"
            f" be reserved on {reserved}",
            code="slot_in_past",
        )
    refs = _check_kind_reference(
        store,
        slot,
        kind=kind,
        party_size=party_size,
        sale_id=sale_id,
        member_code=member_code,
        group_code=group_code,
        reason=reason,
    )
    available = _places_available(store, slot, kind)
    if party_size > available:
        if not waitlist:
            raise ConflictError(
                f"slot {slot['code']} has {available} place(s) for a"
                f" {kind} party; {party_size} do not fit"
                " (pass --waitlist to queue)",
                code="slot_full",
            )
        status = "waitlisted"
    else:
        status = "reserved"
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM slot_reservations WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"reservation {code} already exists", code="reservation_exists"
            )
        conn.execute(
            "INSERT INTO slot_reservations (code, slot_code, kind,"
            " party_size, sale_id, member_code, group_code, contact_name,"
            " status, reserved_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                slot["code"],
                kind,
                party_size,
                refs["sale_id"],
                refs["member_code"],
                refs["group_code"],
                optional_text(contact_name, "contact_name", max_len=200),
                status,
                reserved,
                optional_text(notes or reason, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "reserve",
            "slot_reservation",
            code,
            f"{status} {kind} party of {party_size} in {slot['code']}",
        )
    return get_reservation(store, code)


def get_reservation(store: Store, code: str) -> Row:
    code = validate_code(code, "reservation code")
    row = store.one("SELECT * FROM slot_reservations WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"reservation {code} does not exist", code="reservation_not_found"
        )
    row = dict(row)
    slot = store.one("SELECT * FROM entry_slots WHERE code = ?", (row["slot_code"],))
    if slot:
        row["slot_date"] = slot["slot_date"]
        row["slot_start_time"] = format_minutes(int(slot["start_minutes"]))
        row["slot_end_time"] = format_minutes(int(slot["end_minutes"]))
        row["exhibit_code"] = slot["exhibit_code"]
    if row["status"] == "waitlisted":
        row["waitlist_position"] = int(
            store.scalar(
                "SELECT COUNT(*) FROM slot_reservations"
                " WHERE slot_code = ? AND status = 'waitlisted'"
                " AND id <= (SELECT id FROM slot_reservations"
                "            WHERE code = ?)",
                (row["slot_code"], code),
            )
            or 0
        )
    return row


def list_reservations(
    store: Store,
    *,
    slot_code: str | None = None,
    slot_date: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT r.code FROM slot_reservations r"
        " JOIN entry_slots s ON s.code = r.slot_code WHERE 1 = 1"
    )
    params: list[object] = []
    if slot_code:
        sql += " AND r.slot_code = ?"
        params.append(get_slot(store, slot_code)["code"])
    if slot_date:
        sql += " AND s.slot_date = ?"
        params.append(parse_date(slot_date, "slot_date"))
    if status:
        sql += " AND r.status = ?"
        params.append(validate_choice(status, RESERVATION_STATUSES, "status"))
    if kind:
        sql += " AND r.kind = ?"
        params.append(validate_choice(kind, RESERVATION_KINDS, "kind"))
    sql += " ORDER BY s.slot_date, s.start_minutes, r.id"
    return [
        get_reservation(store, row["code"]) for row in store.all(sql, tuple(params))
    ]


def _promote_waitlist(store: Store, conn: object, actor: str, slot: Row) -> list[str]:
    """Promote waitlisted parties that now fit, earliest first."""
    promoted: list[str] = []
    waiting = store.all(
        "SELECT * FROM slot_reservations WHERE slot_code = ?"
        " AND status = 'waitlisted' ORDER BY id",
        (slot["code"],),
    )
    for candidate in waiting:
        available = _places_available(store, slot, str(candidate["kind"]))
        if int(candidate["party_size"]) <= available:
            conn.execute(  # type: ignore[attr-defined]
                "UPDATE slot_reservations SET status = 'reserved',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), candidate["code"]),
            )
            store.audit(
                conn,  # type: ignore[arg-type]
                actor,
                "promote",
                "slot_reservation",
                str(candidate["code"]),
                f"waitlist promotion into {slot['code']}",
            )
            promoted.append(str(candidate["code"]))
    return promoted


def cancel_reservation(
    store: Store, actor: str, code: str, *, reason: str = "", on: str | None = None
) -> Row:
    reservation = get_reservation(store, code)
    if reservation["status"] not in LIVE_RESERVATION_STATUSES:
        raise ConflictError(
            f"reservation {reservation['code']} is {reservation['status']}",
            code="invalid_transition",
        )
    cancelled = _date_or_today(on, "on")
    slot = get_slot(store, str(reservation["slot_code"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE slot_reservations SET status = 'cancelled',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), reservation["code"]),
        )
        store.audit(
            conn,
            actor,
            "cancel",
            "slot_reservation",
            str(reservation["code"]),
            f"cancelled on {cancelled} {reason}".strip(),
        )
        promoted = (
            _promote_waitlist(store, conn, actor, slot)
            if reservation["status"] == "reserved"
            else []
        )
    row = get_reservation(store, str(reservation["code"]))
    row["promoted"] = promoted
    return row


def check_in(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    at_time: str | None = None,
    party_size: int | None = None,
) -> Row:
    reservation = get_reservation(store, code)
    if reservation["status"] == "waitlisted":
        raise ConflictError(
            f"reservation {reservation['code']} is waitlisted;"
            " it holds no places to check in",
            code="reservation_waitlisted",
        )
    if reservation["status"] != "reserved":
        raise ConflictError(
            f"reservation {reservation['code']} is {reservation['status']}",
            code="invalid_transition",
        )
    slot = get_slot(store, str(reservation["slot_code"]))
    day = _date_or_today(on, "on")
    if day != str(slot["slot_date"]):
        raise ConflictError(
            f"slot {slot['code']} is on {slot['slot_date']}, not {day}",
            code="wrong_day",
        )
    if at_time:
        minutes = parse_time_minutes(at_time, "at_time")
        earliest = int(slot["start_minutes"]) - EARLY_CHECKIN_MINUTES
        latest = int(slot["end_minutes"]) + LATE_CHECKIN_MINUTES
        if not earliest <= minutes <= latest:
            raise ConflictError(
                f"check-in for slot {slot['code']}"
                f" ({slot['start_time']}-{slot['end_time']}) runs"
                f" {format_minutes(max(0, earliest))}.."
                f"{format_minutes(min(1439, latest))}, not {at_time}",
                code="outside_checkin_window",
            )
    party = (
        validate_int(party_size, "party_size", minimum=1, maximum=2000)
        if party_size is not None
        else int(reservation["party_size"])
    )
    if party > int(reservation["party_size"]):
        raise ConflictError(
            f"reservation {reservation['code']} holds"
            f" {reservation['party_size']} place(s); {party} arrived",
            code="party_too_large",
        )
    kind = str(reservation["kind"])
    admission_kind = kind if kind in ("ticket", "member", "group", "comp") else "comp"
    with store.mutate(actor) as conn:
        visitors.check_capacity(store, day, party)
        guests_used = 0
        if kind == "ticket":
            sale = visitors.get_sale(store, int(reservation["sale_id"]))
            redeemed = int(sale["redeemed_quantity"]) + party
            if redeemed > int(sale["quantity"]):
                raise ConflictError(
                    f"sale {sale['id']} has no admissions left",
                    code="ticket_exhausted",
                )
            conn.execute(
                "UPDATE ticket_sales SET redeemed_quantity = ?,"
                " status = ?, updated_at = ? WHERE id = ?",
                (
                    redeemed,
                    "used" if redeemed == int(sale["quantity"]) else "partially-used",
                    now_iso(),
                    sale["id"],
                ),
            )
        elif kind == "member":
            member = visitors.get_member(store, str(reservation["member_code"]))
            guests_used = max(0, party - int(member["household_size"]))
            if guests_used > int(member["guest_passes_remaining"]):
                raise ConflictError(
                    f"party needs {guests_used} guest passes but only"
                    f" {member['guest_passes_remaining']} remain",
                    code="guest_passes_exhausted",
                )
            if guests_used:
                conn.execute(
                    "UPDATE members SET guest_passes_remaining ="
                    " guest_passes_remaining - ?, updated_at = ?"
                    " WHERE code = ?",
                    (guests_used, now_iso(), member["code"]),
                )
        elif kind == "group":
            group = get_group(store, str(reservation["group_code"]))
            if group["status"] == "confirmed":
                conn.execute(
                    "UPDATE group_bookings SET status = 'checked-in',"
                    " actual_party_size = ?, updated_at = ? WHERE code = ?",
                    (party, now_iso(), group["code"]),
                )
        admission_id = visitors.record_admission(
            store,
            conn,
            kind=admission_kind,
            party_size=party,
            on=day,
            actor=actor,
            sale_id=reservation["sale_id"],
            member_code=reservation["member_code"],
            group_code=reservation["group_code"],
            exhibit_code=slot["exhibit_code"],
            notes=f"timed entry {slot['code']} reservation {reservation['code']}",
        )
        conn.execute(
            "UPDATE slot_reservations SET status = 'checked-in',"
            " checked_in_party = ?, admission_id = ?, updated_at = ?"
            " WHERE code = ?",
            (party, admission_id, now_iso(), reservation["code"]),
        )
        store.audit(
            conn,
            actor,
            "check-in",
            "slot_reservation",
            str(reservation["code"]),
            f"party of {party} admitted via {slot['code']}",
        )
        promoted = _promote_waitlist(store, conn, actor, slot)
    row = get_reservation(store, str(reservation["code"]))
    row["admission_id"] = admission_id
    row["guest_passes_used"] = guests_used
    row["promoted"] = promoted
    return row


def mark_no_shows(
    store: Store, actor: str, *, as_of: str | None = None, at_time: str | None = None
) -> Row:
    """Sweep reserved parties whose slot has passed to no-show."""
    day = _date_or_today(as_of, "as_of")
    minutes = parse_time_minutes(at_time, "at_time") if at_time else None
    candidates = store.all(
        "SELECT r.code, s.slot_date, s.end_minutes FROM slot_reservations r"
        " JOIN entry_slots s ON s.code = r.slot_code"
        " WHERE r.status = 'reserved' AND s.slot_date <= ?"
        " ORDER BY s.slot_date, s.start_minutes, r.id",
        (day,),
    )
    due = [
        row["code"]
        for row in candidates
        if str(row["slot_date"]) < day
        or (
            minutes is not None
            and int(row["end_minutes"]) + LATE_CHECKIN_MINUTES < minutes
        )
    ]
    with store.mutate(actor) as conn:
        for code in due:
            conn.execute(
                "UPDATE slot_reservations SET status = 'no-show',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), code),
            )
        if due:
            store.audit(
                conn,
                actor,
                "no-show",
                "slot_reservation",
                ",".join(due[:10]),
                f"{len(due)} no-show(s) swept as of {day}",
            )
    return {"as_of": day, "no_shows": due, "count": len(due)}


# -- report ----------------------------------------------------------------------------


def timed_entry_report(
    store: Store, *, from_date: str | None = None, to_date: str | None = None
) -> Row:
    start = parse_date(from_date, "from_date") if from_date else today_iso()
    end = parse_date(to_date, "to_date") if to_date else start
    if end < start:
        raise ValidationError("to_date is before from_date", code="invalid_range")
    slots = [
        slot
        for slot in list_slots(store)
        if start <= str(slot["slot_date"]) <= end and slot["status"] != "cancelled"
    ]
    capacity = sum(int(s["capacity"]) for s in slots)
    reserved = sum(s["reserved_party"] for s in slots)
    checked = sum(s["checked_in_party"] for s in slots)
    no_show = sum(s["no_show_party"] for s in slots)
    waitlisted = sum(s["waitlisted_party"] for s in slots)
    by_kind: dict[str, Row] = {}
    for row in store.all(
        "SELECT r.kind, r.status, COALESCE(SUM(r.party_size), 0) AS party"
        " FROM slot_reservations r JOIN entry_slots s"
        " ON s.code = r.slot_code"
        " WHERE s.slot_date BETWEEN ? AND ? GROUP BY r.kind, r.status",
        (start, end),
    ):
        entry = by_kind.setdefault(str(row["kind"]), {})
        entry[str(row["status"])] = int(row["party"])
    member_party = sum(int(v) for v in by_kind.get("member", {}).values())
    total_party = sum(int(v) for kinds in by_kind.values() for v in kinds.values())
    peak = max(slots, key=lambda s: s["utilisation_percent"], default=None)
    decided = checked + no_show
    return {
        "from_date": start,
        "to_date": end,
        "slots": slots,
        "slot_count": len(slots),
        "capacity": capacity,
        "reserved_party": reserved,
        "checked_in_party": checked,
        "no_show_party": no_show,
        "waitlisted_party": waitlisted,
        "utilisation_percent": percent(reserved + checked, capacity),
        "no_show_rate_percent": percent(no_show, decided),
        "member_share_percent": percent(member_party, total_party),
        "by_kind": by_kind,
        "peak_slot": peak["code"] if peak else None,
        "peak_utilisation_percent": peak["utilisation_percent"] if peak else 0.0,
        "full_slots": [s["code"] for s in slots if s["places_left"] == 0],
    }
