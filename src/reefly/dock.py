"""Loading dock: delivery bookings, segregation, goods-in inspection.

Everything the aquarium eats, burns or swims in arrives through
the dock, and the dock has rules:

* **Doors fit vehicles and cargo.** A booking names a door, a
  supplier, a vehicle and a window; the vehicle must fit the
  door's length limit, frozen and chilled cargo needs a
  cold-chain door, and no two bookings overlap on one door.
* **Incompatible cargo never shares the yard.** A chemicals
  delivery may not overlap a frozen, chilled or live-animals
  delivery anywhere on the dock -- segregation is about what is
  on site at the same time, not which door it used.
* **Goods-in is inspected, not waved through.** Frozen, chilled
  and live-animals deliveries cannot complete without an
  inspection: a measured temperature judged against the cargo
  band, quantities expected/received/damaged, and an
  accepted/rejected split that must add up. An out-of-band
  temperature forces a rejection -- the load cannot be accepted
  whole on a failed reading.
* **The clock is recorded.** Arrival, unloading and departure are
  stamped; dwell past the booked window is frozen onto the
  booking as overstay, late arrivals and no-shows surface in
  ``dock due``, and the report ranks suppliers by temperature
  failures and rejections.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    date_or_today,
    days_between,
    format_minutes,
    median,
    now_iso,
    optional_text,
    parse_time_minutes,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

DOOR_STATUSES = ("open", "closed", "maintenance")
CARGO_KINDS = (
    "frozen",
    "chilled",
    "ambient",
    "live-animals",
    "chemicals",
    "general",
)
BOOKING_STATUSES = (
    "booked",
    "arrived",
    "unloading",
    "completed",
    "cancelled",
    "no-show",
)
VERDICTS = ("pass", "fail")

# Measured-temperature bands per cargo kind: (low, high) in Celsius,
# None where temperature is not the acceptance test.
TEMP_BANDS: dict[str, tuple[float, float] | None] = {
    "frozen": (-40.0, -18.0),
    "chilled": (0.0, 5.0),
    "live-animals": (15.0, 25.0),
    "ambient": None,
    "chemicals": None,
    "general": None,
}
# Cargo that needs a cold-chain door and a temperature inspection.
COLD_CHAIN = ("frozen", "chilled")
INSPECTION_REQUIRED = ("frozen", "chilled", "live-animals")
# Chemicals never share the yard with food or animals.
SEGREGATED_FROM_CHEMICALS = ("frozen", "chilled", "live-animals")
# A booking this many minutes past its start with no arrival is late.
ARRIVAL_GRACE_MINUTES = 30


def temperature_verdict(cargo_kind: str, temp_c: float | None) -> str | None:
    """Pass/fail for a measured temperature, None if not judged."""
    band = TEMP_BANDS[cargo_kind]
    if band is None or temp_c is None:
        return None
    return "pass" if band[0] <= temp_c <= band[1] else "fail"


def _door_row(store: Store, code: str) -> Row:
    code = validate_code(code, "door code")
    row = store.one("SELECT * FROM dock_doors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"dock door {code} does not exist", code="door_not_found")
    return row


def create_door(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    max_vehicle_length_m: float,
    cold_chain: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "door code")
    name = validate_text(name, "name", max_len=120)
    max_vehicle_length_m = validate_float(
        max_vehicle_length_m, "max_vehicle_length_m", minimum=3, maximum=30
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM dock_doors WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"dock door {code} already exists", code="door_exists")
        conn.execute(
            "INSERT INTO dock_doors (code, name, max_vehicle_length_m,"
            " cold_chain, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'open', ?, ?, ?)",
            (
                code,
                name,
                max_vehicle_length_m,
                int(cold_chain),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "dock_door_created",
            "dock_door",
            code,
            f"{name}, max {max_vehicle_length_m}m"
            + (" cold-chain" if cold_chain else ""),
        )
    return get_door(store, code)


def _decorate_door(store: Store, row: Row) -> Row:
    row = dict(row)
    row["bookings_today"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM dock_bookings WHERE door_code = ?"
            " AND booked_on = date('now') AND status != 'cancelled'",
            (row["code"],),
        )
        or 0
    )
    row["active_booking"] = store.one(
        "SELECT id, supplier, cargo_kind FROM dock_bookings"
        " WHERE door_code = ? AND status IN ('arrived', 'unloading')",
        (row["code"],),
    )
    return row


def get_door(store: Store, code: str) -> Row:
    return _decorate_door(store, _door_row(store, code))


def list_doors(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        status = validate_choice(status, DOOR_STATUSES, "status")
        rows = store.all(
            "SELECT * FROM dock_doors WHERE status = ? ORDER BY code", (status,)
        )
    else:
        rows = store.all("SELECT * FROM dock_doors ORDER BY code")
    return [_decorate_door(store, row) for row in rows]


def set_door_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, DOOR_STATUSES, "status")
    with store.mutate(actor) as conn:
        door = _door_row(store, code)
        if door["status"] == status:
            raise ConflictError(
                f"dock door {door['code']} is already {status}",
                code="status_unchanged",
            )
        if (
            status != "open"
            and conn.execute(
                "SELECT id FROM dock_bookings WHERE door_code = ?"
                " AND status IN ('arrived', 'unloading')",
                (door["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"dock door {door['code']} has a vehicle on it",
                code="door_occupied",
            )
        conn.execute(
            "UPDATE dock_doors SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), door["code"]),
        )
        store.audit(
            conn,
            actor,
            "dock_door_status",
            "dock_door",
            str(door["code"]),
            f"{door['status']} -> {status}",
        )
    return get_door(store, code)


# -- bookings ---------------------------------------------------------------


def book_delivery(
    store: Store,
    actor: str,
    *,
    door_code: str,
    supplier: str,
    cargo_kind: str,
    vehicle_registration: str,
    vehicle_length_m: float,
    booked_on: str | None = None,
    start_at: str = "08:00",
    duration_minutes: int = 60,
    driver_name: str = "",
    seal_number: str = "",
    notes: str = "",
) -> Row:
    supplier = validate_text(supplier, "supplier", max_len=120)
    cargo_kind = validate_choice(cargo_kind, CARGO_KINDS, "cargo_kind")
    vehicle_registration = validate_text(
        vehicle_registration, "vehicle_registration", max_len=20
    ).upper()
    vehicle_length_m = validate_float(
        vehicle_length_m, "vehicle_length_m", minimum=2, maximum=30
    )
    day = date_or_today(booked_on, "booked_on")
    start = parse_time_minutes(start_at, "start_at")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=15, maximum=480
    )
    driver_name = optional_text(driver_name, "driver_name", max_len=100)
    seal_number = optional_text(seal_number, "seal_number", max_len=40)
    notes = optional_text(notes, "notes")
    end = start + duration_minutes
    if end > 1439:
        raise ValidationError("booking would run past midnight", code="too_late")
    if cargo_kind in ("live-animals", "chemicals") and not seal_number:
        raise ValidationError(
            f"{cargo_kind} deliveries travel sealed; a seal number"
            " is required at booking",
            code="seal_required",
        )
    with store.mutate(actor) as conn:
        door = _door_row(store, door_code)
        if door["status"] != "open":
            raise ConflictError(
                f"dock door {door['code']} is {door['status']}", code="door_not_open"
            )
        if vehicle_length_m > float(door["max_vehicle_length_m"]):
            raise ValidationError(
                f"vehicle {vehicle_length_m}m does not fit door"
                f" {door['code']} (max {door['max_vehicle_length_m']}m)",
                code="vehicle_too_long",
            )
        if cargo_kind in COLD_CHAIN and not door["cold_chain"]:
            raise ValidationError(
                f"{cargo_kind} cargo needs a cold-chain door;"
                f" {door['code']} is not one",
                code="cold_chain_required",
            )
        clash = conn.execute(
            "SELECT id, supplier FROM dock_bookings WHERE door_code = ?"
            " AND booked_on = ? AND status IN ('booked', 'arrived',"
            " 'unloading') AND start_minutes < ?"
            " AND planned_end_minutes > ?",
            (door["code"], day, end, start),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"door {door['code']} is booked by {clash[1]}"
                f" (booking {clash[0]}) in that window",
                code="door_overlap",
            )
        if cargo_kind == "chemicals" or cargo_kind in SEGREGATED_FROM_CHEMICALS:
            others = (
                SEGREGATED_FROM_CHEMICALS
                if cargo_kind == "chemicals"
                else ("chemicals",)
            )
            placeholders = ", ".join("?" for _ in others)
            segregated = conn.execute(
                "SELECT id, cargo_kind FROM dock_bookings"  # noqa: S608
                " WHERE booked_on = ? AND status IN ('booked',"
                " 'arrived', 'unloading')"
                f" AND cargo_kind IN ({placeholders})"
                " AND start_minutes < ? AND planned_end_minutes > ?",
                (day, *others, end, start),
            ).fetchone()
            if segregated:
                raise ConflictError(
                    f"{cargo_kind} cannot share the yard with the"
                    f" {segregated[1]} delivery (booking"
                    f" {segregated[0]}) in that window",
                    code="cargo_segregation",
                )
        cursor = conn.execute(
            "INSERT INTO dock_bookings (door_code, supplier, cargo_kind,"
            " vehicle_registration, vehicle_length_m, booked_on,"
            " start_minutes, planned_end_minutes, driver_name,"
            " seal_number, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?, ?, ?)",
            (
                door["code"],
                supplier,
                cargo_kind,
                vehicle_registration,
                vehicle_length_m,
                day,
                start,
                end,
                driver_name,
                seal_number,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        booking_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "dock_booking_created",
            "dock_booking",
            str(booking_id),
            f"{supplier} {cargo_kind} at {door['code']} {day}"
            f" {format_minutes(start)}-{format_minutes(end)}",
        )
    return get_booking(store, booking_id)


def _booking_row(store: Store, booking_id: int) -> Row:
    booking_id = validate_int(booking_id, "booking_id", minimum=1)
    row = store.one("SELECT * FROM dock_bookings WHERE id = ?", (booking_id,))
    if row is None:
        raise NotFoundError(
            f"dock booking {booking_id} does not exist", code="booking_not_found"
        )
    return row


def _decorate_booking(store: Store, row: Row) -> Row:
    row = dict(row)
    row["start_at"] = format_minutes(int(row["start_minutes"]))
    row["planned_end_at"] = format_minutes(int(row["planned_end_minutes"]))
    if row["arrived_minutes"] is not None:
        row["arrived_at"] = format_minutes(int(row["arrived_minutes"]))
        row["late_minutes"] = max(
            0, int(row["arrived_minutes"]) - int(row["start_minutes"])
        )
    if row["departed_minutes"] is not None and row["arrived_minutes"] is not None:
        row["dwell_minutes"] = int(row["departed_minutes"]) - int(
            row["arrived_minutes"]
        )
    inspections = store.all(
        "SELECT * FROM dock_inspections WHERE booking_id = ? ORDER BY id",
        (row["id"],),
    )
    row["inspections"] = inspections
    row["inspection_count"] = len(inspections)
    row["inspection_required"] = row["cargo_kind"] in INSPECTION_REQUIRED
    return row


def get_booking(store: Store, booking_id: int) -> Row:
    return _decorate_booking(store, _booking_row(store, booking_id))


def list_bookings(
    store: Store,
    *,
    door_code: str | None = None,
    status: str | None = None,
    on: str | None = None,
    supplier: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if door_code is not None:
        clauses.append("door_code = ?")
        params.append(validate_code(door_code, "door code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, BOOKING_STATUSES, "status"))
    if on is not None:
        clauses.append("booked_on = ?")
        params.append(date_or_today(on, "on"))
    if supplier is not None:
        clauses.append("LOWER(supplier) = LOWER(?)")
        params.append(validate_text(supplier, "supplier", max_len=120))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM dock_bookings{where}"  # noqa: S608
        " ORDER BY booked_on, start_minutes, id",
        tuple(params),
    )
    return [_decorate_booking(store, row) for row in rows]


def arrive(
    store: Store,
    actor: str,
    booking_id: int,
    *,
    arrived_at: str,
    seal_number: str = "",
) -> Row:
    arrived_minutes = parse_time_minutes(arrived_at, "arrived_at")
    seal_number = optional_text(seal_number, "seal_number", max_len=40)
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']}, not booked",
                code="booking_not_booked",
            )
        if booking["seal_number"] and seal_number != booking["seal_number"]:
            raise ValidationError(
                "seal number does not match the booking; the load"
                " stays sealed until it is explained",
                code="seal_mismatch",
            )
        conn.execute(
            "UPDATE dock_bookings SET status = 'arrived',"
            " arrived_minutes = ?, updated_at = ? WHERE id = ?",
            (arrived_minutes, now_iso(), booking_id),
        )
        late = max(0, arrived_minutes - int(booking["start_minutes"]))
        store.audit(
            conn,
            actor,
            "dock_arrival",
            "dock_booking",
            str(booking_id),
            f"arrived {arrived_at}"
            + (f", {late} minutes late" if late else " on time"),
        )
    return get_booking(store, booking_id)


def start_unloading(
    store: Store, actor: str, booking_id: int, *, started_at: str
) -> Row:
    started_minutes = parse_time_minutes(started_at, "started_at")
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] != "arrived":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " unloading starts from arrived",
                code="booking_not_arrived",
            )
        if started_minutes < int(booking["arrived_minutes"]):
            raise ValidationError(
                "unloading cannot start before arrival", code="date_order"
            )
        conn.execute(
            "UPDATE dock_bookings SET status = 'unloading',"
            " unloading_minutes = ?, updated_at = ? WHERE id = ?",
            (started_minutes, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "dock_unloading_started",
            "dock_booking",
            str(booking_id),
            f"unloading from {started_at}",
        )
    return get_booking(store, booking_id)


def inspect(
    store: Store,
    actor: str,
    booking_id: int,
    *,
    inspector: str,
    quantity_expected: int,
    quantity_received: int,
    quantity_damaged: int = 0,
    quantity_rejected: int = 0,
    temp_c: float | None = None,
    notes: str = "",
) -> Row:
    inspector = validate_text(inspector, "inspector", max_len=100)
    quantity_expected = validate_int(quantity_expected, "quantity_expected", minimum=0)
    quantity_received = validate_int(quantity_received, "quantity_received", minimum=0)
    quantity_damaged = validate_int(quantity_damaged, "quantity_damaged", minimum=0)
    quantity_rejected = validate_int(quantity_rejected, "quantity_rejected", minimum=0)
    if temp_c is not None:
        temp_c = validate_float(temp_c, "temp_c", minimum=-50, maximum=60)
    notes = optional_text(notes, "notes")
    if quantity_damaged > quantity_received:
        raise ValidationError(
            "damaged quantity cannot exceed what arrived", code="quantity_order"
        )
    if quantity_rejected > quantity_received:
        raise ValidationError(
            "rejected quantity cannot exceed what arrived", code="quantity_order"
        )
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] not in ("arrived", "unloading"):
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " inspection happens on the dock",
                code="booking_not_on_dock",
            )
        band = TEMP_BANDS[str(booking["cargo_kind"])]
        if band is not None and temp_c is None:
            raise ValidationError(
                f"{booking['cargo_kind']} cargo is judged on a"
                " measured temperature; none was recorded",
                code="temp_required",
            )
        verdict = temperature_verdict(str(booking["cargo_kind"]), temp_c)
        if verdict == "fail" and quantity_rejected == 0:
            raise ValidationError(
                f"temperature {temp_c}C fails the"
                f" {booking['cargo_kind']} band {band}; the load"
                " cannot be accepted whole",
                code="temp_failed_accepted",
            )
        quantity_accepted = quantity_received - quantity_rejected
        cursor = conn.execute(
            "INSERT INTO dock_inspections (booking_id, inspector,"
            " temp_c, verdict, quantity_expected, quantity_received,"
            " quantity_damaged, quantity_rejected, quantity_accepted,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                booking_id,
                inspector,
                temp_c,
                verdict,
                quantity_expected,
                quantity_received,
                quantity_damaged,
                quantity_rejected,
                quantity_accepted,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "dock_inspection",
            "dock_booking",
            str(booking_id),
            f"inspected by {inspector}: {quantity_accepted} accepted,"
            f" {quantity_rejected} rejected, {quantity_damaged} damaged"
            + (f", temp {temp_c}C {verdict}" if verdict else ""),
        )
    row = store.one("SELECT * FROM dock_inspections WHERE id = ?", (inspection_id,))
    return dict(row) if row else {}


def complete(store: Store, actor: str, booking_id: int, *, departed_at: str) -> Row:
    departed_minutes = parse_time_minutes(departed_at, "departed_at")
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] not in ("arrived", "unloading"):
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " only a vehicle on the dock completes",
                code="booking_not_on_dock",
            )
        if departed_minutes <= int(booking["arrived_minutes"]):
            raise ValidationError("departure must follow arrival", code="date_order")
        if (
            booking["cargo_kind"] in INSPECTION_REQUIRED
            and not conn.execute(
                "SELECT id FROM dock_inspections WHERE booking_id = ?",
                (booking_id,),
            ).fetchone()
        ):
            raise ConflictError(
                f"{booking['cargo_kind']} cargo does not leave the" " dock uninspected",
                code="inspection_missing",
            )
        overstay = max(0, departed_minutes - int(booking["planned_end_minutes"]))
        conn.execute(
            "UPDATE dock_bookings SET status = 'completed',"
            " departed_minutes = ?, overstay_minutes = ?,"
            " updated_at = ? WHERE id = ?",
            (departed_minutes, overstay, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "dock_completed",
            "dock_booking",
            str(booking_id),
            f"departed {departed_at}"
            + (f", {overstay} minutes overstay" if overstay else ""),
        )
    return get_booking(store, booking_id)


def cancel_booking(store: Store, actor: str, booking_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=200)
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']};"
                " only a booked delivery cancels",
                code="booking_not_booked",
            )
        conn.execute(
            "UPDATE dock_bookings SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "dock_booking_cancelled",
            "dock_booking",
            str(booking_id),
            reason,
        )
    return get_booking(store, booking_id)


def mark_no_show(store: Store, actor: str, booking_id: int, *, as_of: str) -> Row:
    day = date_or_today(as_of, "as_of")
    with store.mutate(actor) as conn:
        booking = _booking_row(store, booking_id)
        if booking["status"] != "booked":
            raise ConflictError(
                f"booking {booking_id} is {booking['status']}, not booked",
                code="booking_not_booked",
            )
        if day <= str(booking["booked_on"]):
            raise ValidationError(
                "a delivery is a no-show only after its booked day",
                code="date_order",
            )
        conn.execute(
            "UPDATE dock_bookings SET status = 'no-show',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), booking_id),
        )
        store.audit(
            conn,
            actor,
            "dock_no_show",
            "dock_booking",
            str(booking_id),
            f"{booking['supplier']} did not arrive on" f" {booking['booked_on']}",
        )
    return get_booking(store, booking_id)


# -- due and report ----------------------------------------------------------


def dock_due(store: Store, *, as_of: str | None = None, at: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    now_minutes = parse_time_minutes(at, "at") if at else 1439
    late = [
        _decorate_booking(store, row)
        for row in store.all(
            "SELECT * FROM dock_bookings WHERE status = 'booked'"
            " AND (booked_on < ? OR (booked_on = ?"
            " AND start_minutes + ? < ?))"
            " ORDER BY booked_on, start_minutes",
            (day, day, ARRIVAL_GRACE_MINUTES, now_minutes),
        )
    ]
    on_dock = [
        _decorate_booking(store, row)
        for row in store.all(
            "SELECT * FROM dock_bookings"
            " WHERE status IN ('arrived', 'unloading')"
            " ORDER BY booked_on, start_minutes"
        )
    ]
    overstaying = [
        b
        for b in on_dock
        if str(b["booked_on"]) < day
        or (str(b["booked_on"]) == day and int(b["planned_end_minutes"]) < now_minutes)
    ]
    uninspected = [
        b for b in on_dock if b["inspection_required"] and b["inspection_count"] == 0
    ]
    doors_down = [
        _decorate_door(store, row)
        for row in store.all(
            "SELECT * FROM dock_doors WHERE status != 'open' ORDER BY code"
        )
    ]
    return {
        "as_of": day,
        "late_or_missing": late,
        "on_dock": on_dock,
        "overstaying": overstaying,
        "awaiting_inspection": uninspected,
        "doors_not_open": doors_down,
        "due_count": len(late) + len(overstaying) + len(uninspected) + len(doors_down),
    }


def dock_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    bookings = store.all(
        "SELECT * FROM dock_bookings WHERE booked_on <= ?" " AND status != 'cancelled'",
        (day,),
    )
    completed = [b for b in bookings if b["status"] == "completed"]
    dwells = [
        int(b["departed_minutes"]) - int(b["arrived_minutes"])
        for b in completed
        if b["departed_minutes"] is not None and b["arrived_minutes"] is not None
    ]
    on_time = [
        b
        for b in completed
        if b["arrived_minutes"] is not None
        and int(b["arrived_minutes"]) <= int(b["start_minutes"]) + ARRIVAL_GRACE_MINUTES
    ]
    inspections = store.all("SELECT * FROM dock_inspections")
    received = sum(int(i["quantity_received"]) for i in inspections)
    rejected = sum(int(i["quantity_rejected"]) for i in inspections)
    damaged = sum(int(i["quantity_damaged"]) for i in inspections)
    temp_failures: dict[str, int] = {}
    for row in store.all(
        "SELECT b.supplier AS supplier, COUNT(*) AS failures"
        " FROM dock_inspections i"
        " JOIN dock_bookings b ON b.id = i.booking_id"
        " WHERE i.verdict = 'fail' GROUP BY b.supplier"
    ):
        temp_failures[str(row["supplier"])] = int(row["failures"])
    by_cargo = {
        kind: sum(1 for b in bookings if b["cargo_kind"] == kind)
        for kind in CARGO_KINDS
    }
    return {
        "as_of": day,
        "bookings": len(bookings),
        "completed": len(completed),
        "no_shows": sum(1 for b in bookings if b["status"] == "no-show"),
        "on_time_percent": percent(len(on_time), len(completed)),
        "median_dwell_minutes": median(dwells),
        "overstay_minutes_total": sum(
            int(b["overstay_minutes"] or 0) for b in completed
        ),
        "bookings_by_cargo": by_cargo,
        "inspections": len(inspections),
        "quantity_received": received,
        "quantity_rejected": rejected,
        "rejection_percent": percent(rejected, received),
        "quantity_damaged": damaged,
        "temperature_failures_by_supplier": temp_failures,
        "days_covered": (
            days_between(str(bookings[0]["booked_on"]), day) + 1 if bookings else 0
        ),
    }
