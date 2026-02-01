"""Fleet: vehicles, boats, drivers, trips, checks and servicing.

An aquarium runs vans for feed and animal collections, a boat for
specimen collection and dive support, forklifts for salt pallets.
The fleet is managed as roadworthiness plus authorisation, not as
a list of registrations:

* **A trip needs a legal vehicle and a licensed driver.** Insurance
  and roadworthiness inspection must be in date on the departure
  day, the driver's licence must cover the vehicle kind (car,
  truck, trailer, forklift, powerboat) and be in date, the load
  must fit the rated capacity and the passengers the seats. One
  open trip per vehicle and per driver -- a van cannot be in two
  places, and neither can its driver.
* **Meters tell the truth.** Trips record start and end meter
  (kilometres, or engine hours for boats and forklifts); the end
  cannot be behind the start, distance and fuel consumption per
  100 units are computed and frozen, and consumption far above
  the vehicle's expected rate is flagged rather than averaged
  away -- it is how leaks and siphoning first show up.
* **Pre-use checks ground vehicles.** A failed safety item
  (brakes, steering, lights, tyres, hull, safety kit) opens a
  defect and takes the vehicle out of service until the defect
  is rectified; a non-safety failure is recorded without
  grounding, so checks stay honest instead of becoming theatre.
* **Servicing is due by meter or calendar, whichever first.**
  Service, repair, inspection and insurance events carry cost in
  cents; the report gives cost per distance unit per vehicle, so
  the expensive van is a number, not an anecdote. The due list
  names services due, documents expiring, trips still out, and
  licences about to lapse.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_money_cents,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

VEHICLE_KINDS = ("van", "truck", "boat", "forklift", "trailer", "atv")
VEHICLE_STATUSES = ("in-service", "out-of-service", "decommissioned")
DRIVER_STATUSES = ("active", "suspended", "inactive")
PURPOSES = (
    "animal-collection",
    "feed-run",
    "maintenance",
    "visitor-shuttle",
    "dive-support",
    "general",
)
EVENT_KINDS = ("service", "repair", "inspection", "insurance-renewal")
CHECK_ITEMS = (
    "brakes",
    "steering",
    "lights",
    "tyres",
    "fluids",
    "hull",
    "safety-kit",
    "bodywork",
)
#: Check items whose failure grounds the vehicle.
SAFETY_ITEMS = ("brakes", "steering", "lights", "tyres", "hull", "safety-kit")
#: Licence category each vehicle kind demands of its driver.
REQUIRED_LICENCE = {
    "van": "B",
    "truck": "C",
    "boat": "PB",
    "forklift": "FL",
    "trailer": "BE",
    "atv": "B",
}
LICENCE_CATEGORIES = ("B", "BE", "C", "FL", "PB")
#: Meter unit by kind: road vehicles count km, plant counts hours.
METER_UNITS = {
    "van": "km",
    "truck": "km",
    "boat": "hours",
    "forklift": "hours",
    "trailer": "km",
    "atv": "hours",
}
CONSUMPTION_FLAG_FACTOR = 1.8
DOCUMENT_WARNING_DAYS = 30
TRIP_OVERDUE_DAYS = 2


def consumption_per_100(distance: float, fuel_litres: float) -> float | None:
    """Fuel per 100 meter units; None when no distance was covered."""
    if distance <= 0:
        return None
    return round(fuel_litres / distance * 100.0, 2)


def _vehicle_row(store: Store, code: str) -> Row:
    code = validate_code(code, "vehicle code")
    row = store.one("SELECT * FROM vehicles WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"vehicle {code} does not exist", code="vehicle_not_found")
    return row


def _driver_row(store: Store, code: str) -> Row:
    code = validate_code(code, "driver code")
    row = store.one("SELECT * FROM drivers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"driver {code} does not exist", code="driver_not_found")
    return row


def _decorate_vehicle(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["meter_unit"] = METER_UNITS[str(row["kind"])]
    row["required_licence"] = REQUIRED_LICENCE[str(row["kind"])]
    row["service_due_on"] = add_days(
        str(row["last_service_on"]), int(row["service_interval_days"])
    )
    row["service_due_meter"] = round(
        float(row["last_service_meter"]) + float(row["service_interval_meter"]),
        2,
    )
    row["service_due"] = row["status"] == "in-service" and (
        str(row["service_due_on"]) <= day
        or float(row["meter_value"]) >= float(row["service_due_meter"])
    )
    row["documents_expired"] = [
        label
        for label, field in (
            ("insurance", "insurance_expires_on"),
            ("inspection", "inspection_expires_on"),
        )
        if row[field] and str(row[field]) < day
    ]
    row["open_trip"] = store.one(
        "SELECT id, driver_code, purpose, departed_on FROM vehicle_trips"
        " WHERE vehicle_code = ? AND status = 'out'",
        (row["code"],),
    )
    row["open_defects"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM vehicle_defects WHERE vehicle_code = ?"
            " AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    return row


def get_vehicle(store: Store, code: str, *, as_of: str | None = None) -> Row:
    result = _decorate_vehicle(store, _vehicle_row(store, code), as_of=as_of)
    result["trips"] = list_trips(store, vehicle_code=code, limit=20)
    result["events"] = list_events(store, code)
    result["defects"] = list_defects(store, vehicle_code=code)
    return result


def create_vehicle(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    registration: str = "",
    capacity_kg: float = 0,
    seats: int = 1,
    fuel_type: str = "diesel",
    meter_value: float = 0,
    expected_consumption_per_100: float | None = None,
    service_interval_meter: float = 10_000,
    service_interval_days: int = 365,
    last_service_on: str | None = None,
    insurance_expires_on: str | None = None,
    inspection_expires_on: str | None = None,
    acquired_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "vehicle code")
    kind = validate_choice(kind, VEHICLE_KINDS, "kind")
    registration = optional_text(registration, "registration", max_len=50)
    capacity = validate_float(capacity_kg, "capacity_kg", minimum=0, maximum=100_000)
    seat_count = validate_int(seats, "seats", minimum=0, maximum=100)
    fuel_type = validate_choice(
        fuel_type, ("diesel", "petrol", "electric", "none"), "fuel_type"
    )
    meter = validate_float(meter_value, "meter_value", minimum=0, maximum=10_000_000)
    expected = (
        validate_float(
            expected_consumption_per_100,
            "expected_consumption_per_100",
            minimum=0.1,
            maximum=500,
        )
        if expected_consumption_per_100 is not None
        else None
    )
    interval_meter = validate_float(
        service_interval_meter,
        "service_interval_meter",
        minimum=1,
        maximum=1_000_000,
    )
    interval_days = validate_int(
        service_interval_days,
        "service_interval_days",
        minimum=1,
        maximum=3650,
    )
    acquired = date_or_today(acquired_on, "acquired_on")
    serviced = date_or_today(last_service_on or acquired, "last_service_on")
    insurance = (
        date_or_today(insurance_expires_on, "insurance_expires_on")
        if insurance_expires_on
        else None
    )
    inspection = (
        date_or_today(inspection_expires_on, "inspection_expires_on")
        if inspection_expires_on
        else None
    )
    if kind != "trailer" and insurance is None:
        raise ValidationError(
            f"a {kind} needs an insurance expiry date on record",
            code="insurance_required",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT code FROM vehicles WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"vehicle {code} already exists", code="vehicle_exists")
        conn.execute(
            "INSERT INTO vehicles (code, kind, registration,"
            " capacity_kg, seats, fuel_type, meter_value,"
            " expected_consumption_per_100, service_interval_meter,"
            " service_interval_days, last_service_on,"
            " last_service_meter, insurance_expires_on,"
            " inspection_expires_on, status, acquired_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, 'in-service', ?, ?, ?, ?)",
            (
                code,
                kind,
                registration,
                capacity,
                seat_count,
                fuel_type,
                meter,
                expected,
                interval_meter,
                interval_days,
                serviced,
                meter,
                insurance,
                inspection,
                acquired,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "vehicle_registered",
            "vehicle",
            code,
            f"{kind} {registration or code} meter {meter:g}" f" {METER_UNITS[kind]}",
        )
    return get_vehicle(store, code)


def list_vehicles(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, VEHICLE_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, VEHICLE_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM vehicles{where} ORDER BY kind, code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_vehicle(store, row, as_of=as_of) for row in rows]


def set_vehicle_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, VEHICLE_STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        vehicle = _vehicle_row(store, code)
        if vehicle["status"] == status:
            raise ConflictError(
                f"vehicle {vehicle['code']} is already {status}",
                code="status_unchanged",
            )
        if status == "in-service":
            open_safety = int(
                conn.execute(
                    "SELECT COUNT(*) FROM vehicle_defects"
                    " WHERE vehicle_code = ? AND status = 'open'"
                    " AND safety_critical = 1",
                    (vehicle["code"],),
                ).fetchone()[0]
            )
            if open_safety:
                raise ConflictError(
                    f"vehicle {vehicle['code']} has open safety"
                    " defects; rectify them before returning it",
                    code="safety_defects_open",
                )
        if (
            status == "decommissioned"
            and conn.execute(
                "SELECT id FROM vehicle_trips WHERE vehicle_code = ?"
                " AND status = 'out'",
                (vehicle["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"vehicle {vehicle['code']} is out on a trip",
                code="vehicle_out",
            )
        conn.execute(
            "UPDATE vehicles SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), vehicle["code"]),
        )
        store.audit(
            conn,
            actor,
            "vehicle_status",
            "vehicle",
            str(vehicle["code"]),
            f"{vehicle['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_vehicle(store, code)


def create_driver(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    licence_categories: str,
    licence_expires_on: str,
    medical_expires_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "driver code")
    name = validate_text(name, "name")
    categories = [
        part.strip().upper() for part in licence_categories.split(",") if part.strip()
    ]
    if not categories:
        raise ValidationError(
            "a driver needs at least one licence category",
            code="licence_required",
        )
    for category in categories:
        if category not in LICENCE_CATEGORIES:
            raise ValidationError(
                f"licence category must be one of"
                f" {', '.join(LICENCE_CATEGORIES)}; got {category!r}",
                code="invalid_licence_category",
            )
    expires = date_or_today(licence_expires_on, "licence_expires_on")
    medical = (
        date_or_today(medical_expires_on, "medical_expires_on")
        if medical_expires_on
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT code FROM drivers WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"driver {code} already exists", code="driver_exists")
        conn.execute(
            "INSERT INTO drivers (code, name, licence_categories,"
            " licence_expires_on, medical_expires_on, status, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active',"
            " ?, ?, ?)",
            (
                code,
                name,
                ",".join(sorted(set(categories))),
                expires,
                medical,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "driver_registered",
            "driver",
            code,
            f"{name} licensed {','.join(sorted(set(categories)))}" f" until {expires}",
        )
    return get_driver(store, code)


def _decorate_driver(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["categories"] = str(row["licence_categories"]).split(",")
    row["licence_days_left"] = days_between(day, str(row["licence_expires_on"]))
    return row


def get_driver(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_driver(_driver_row(store, code), as_of=as_of)


def list_drivers(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM drivers WHERE status = ? ORDER BY code",
            (validate_choice(status, DRIVER_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM drivers ORDER BY code")
    return [_decorate_driver(row, as_of=as_of) for row in rows]


def set_driver_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, DRIVER_STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        driver = _driver_row(store, code)
        if driver["status"] == status:
            raise ConflictError(
                f"driver {driver['code']} is already {status}",
                code="status_unchanged",
            )
        conn.execute(
            "UPDATE drivers SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), driver["code"]),
        )
        store.audit(
            conn,
            actor,
            "driver_status",
            "driver",
            str(driver["code"]),
            f"{driver['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_driver(store, code)


def start_trip(
    store: Store,
    actor: str,
    *,
    vehicle_code: str,
    driver_code: str,
    purpose: str,
    departed_on: str | None = None,
    start_meter: float | None = None,
    load_kg: float = 0,
    passengers: int = 0,
    destination: str = "",
    notes: str = "",
) -> Row:
    purpose = validate_choice(purpose, PURPOSES, "purpose")
    day = date_or_today(departed_on, "departed_on")
    load = validate_float(load_kg, "load_kg", minimum=0, maximum=100_000)
    passenger_count = validate_int(passengers, "passengers", minimum=0, maximum=200)
    destination = optional_text(destination, "destination")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        vehicle = _vehicle_row(store, vehicle_code)
        driver = _driver_row(store, driver_code)
        if vehicle["status"] != "in-service":
            raise ConflictError(
                f"vehicle {vehicle['code']} is {vehicle['status']};"
                " it cannot go out",
                code="vehicle_not_in_service",
            )
        if driver["status"] != "active":
            raise ConflictError(
                f"driver {driver['code']} is {driver['status']}",
                code="driver_not_active",
            )
        required = REQUIRED_LICENCE[str(vehicle["kind"])]
        categories = str(driver["licence_categories"]).split(",")
        if required not in categories:
            raise ValidationError(
                f"a {vehicle['kind']} needs licence category"
                f" {required}; {driver['code']} holds"
                f" {driver['licence_categories']}",
                code="licence_category_missing",
            )
        if str(driver["licence_expires_on"]) < day:
            raise ValidationError(
                f"driver {driver['code']} licence expired"
                f" {driver['licence_expires_on']}",
                code="licence_expired",
            )
        if driver["medical_expires_on"] and str(driver["medical_expires_on"]) < day:
            raise ValidationError(
                f"driver {driver['code']} medical expired"
                f" {driver['medical_expires_on']}",
                code="medical_expired",
            )
        for label, field in (
            ("insurance", "insurance_expires_on"),
            ("inspection", "inspection_expires_on"),
        ):
            if vehicle[field] and str(vehicle[field]) < day:
                raise ValidationError(
                    f"vehicle {vehicle['code']} {label} expired"
                    f" {vehicle[field]}; it stays in the yard",
                    code=f"{label}_expired",
                )
        if load > float(vehicle["capacity_kg"]):
            raise ValidationError(
                f"load {load:g} kg exceeds capacity"
                f" {float(vehicle['capacity_kg']):g} kg",
                code="load_over_capacity",
            )
        if passenger_count > int(vehicle["seats"]):
            raise ValidationError(
                f"{passenger_count} passengers exceed" f" {vehicle['seats']} seats",
                code="passengers_over_seats",
            )
        if conn.execute(
            "SELECT id FROM vehicle_trips WHERE vehicle_code = ?" " AND status = 'out'",
            (vehicle["code"],),
        ).fetchone():
            raise ConflictError(
                f"vehicle {vehicle['code']} is already out",
                code="vehicle_out",
            )
        if conn.execute(
            "SELECT id FROM vehicle_trips WHERE driver_code = ?" " AND status = 'out'",
            (driver["code"],),
        ).fetchone():
            raise ConflictError(
                f"driver {driver['code']} is already out",
                code="driver_out",
            )
        start = (
            validate_float(start_meter, "start_meter", minimum=0, maximum=10_000_000)
            if start_meter is not None
            else float(vehicle["meter_value"])
        )
        if start < float(vehicle["meter_value"]):
            raise ValidationError(
                f"start meter {start:g} is behind the recorded"
                f" {float(vehicle['meter_value']):g}",
                code="meter_went_backwards",
            )
        cursor = conn.execute(
            "INSERT INTO vehicle_trips (vehicle_code, driver_code,"
            " purpose, destination, departed_on, returned_on,"
            " start_meter, end_meter, distance, fuel_litres,"
            " consumption_per_100, consumption_flagged, load_kg,"
            " passengers, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL, NULL, NULL,"
            " 0, ?, ?, 'out', ?, ?, ?)",
            (
                vehicle["code"],
                driver["code"],
                purpose,
                destination,
                day,
                start,
                load,
                passenger_count,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        trip_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "trip_started",
            "vehicle",
            str(vehicle["code"]),
            f"{purpose} with {driver['code']} from meter {start:g}",
        )
    return get_trip(store, trip_id)


def get_trip(store: Store, trip_id: int) -> Row:
    row = store.one(
        "SELECT * FROM vehicle_trips WHERE id = ?",
        (validate_int(trip_id, "trip_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(f"trip {trip_id} does not exist", code="trip_not_found")
    return dict(row)


def list_trips(
    store: Store,
    *,
    vehicle_code: str | None = None,
    driver_code: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if vehicle_code is not None:
        clauses.append("vehicle_code = ?")
        params.append(validate_code(vehicle_code, "vehicle code"))
    if driver_code is not None:
        clauses.append("driver_code = ?")
        params.append(validate_code(driver_code, "driver code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(
            validate_choice(status, ("out", "returned", "cancelled"), "status")
        )
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(validate_int(limit, "limit", minimum=1, maximum=1000))
    return store.all(
        f"SELECT * FROM vehicle_trips{where}"  # noqa: S608
        " ORDER BY departed_on DESC, id DESC LIMIT ?",
        tuple(params),
    )


def return_trip(
    store: Store,
    actor: str,
    trip_id: int,
    *,
    end_meter: float,
    fuel_litres: float | None = None,
    returned_on: str | None = None,
    notes: str = "",
) -> Row:
    end = validate_float(end_meter, "end_meter", minimum=0, maximum=10_000_000)
    fuel = (
        validate_float(fuel_litres, "fuel_litres", minimum=0, maximum=100_000)
        if fuel_litres is not None
        else None
    )
    day = date_or_today(returned_on, "returned_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        trip = get_trip(store, trip_id)
        if trip["status"] != "out":
            raise ConflictError(
                f"trip {trip_id} is {trip['status']};" " it cannot be returned",
                code="trip_not_out",
            )
        if day < str(trip["departed_on"]):
            raise ValidationError(
                "return predates departure", code="date_before_departure"
            )
        if end < float(trip["start_meter"]):
            raise ValidationError(
                f"end meter {end:g} is behind start" f" {float(trip['start_meter']):g}",
                code="meter_went_backwards",
            )
        vehicle = _vehicle_row(store, str(trip["vehicle_code"]))
        distance = round(end - float(trip["start_meter"]), 2)
        consumption = consumption_per_100(distance, fuel) if fuel is not None else None
        expected = vehicle["expected_consumption_per_100"]
        flagged = bool(
            consumption is not None
            and expected is not None
            and consumption > float(expected) * CONSUMPTION_FLAG_FACTOR
        )
        conn.execute(
            "UPDATE vehicle_trips SET status = 'returned',"
            " returned_on = ?, end_meter = ?, distance = ?,"
            " fuel_litres = ?, consumption_per_100 = ?,"
            " consumption_flagged = ?, notes = CASE WHEN ? != ''"
            " THEN ? ELSE notes END, updated_at = ? WHERE id = ?",
            (
                day,
                end,
                distance,
                fuel,
                consumption,
                int(flagged),
                notes,
                notes,
                now_iso(),
                trip_id,
            ),
        )
        conn.execute(
            "UPDATE vehicles SET meter_value = ?, updated_at = ?" " WHERE code = ?",
            (end, now_iso(), vehicle["code"]),
        )
        store.audit(
            conn,
            actor,
            "trip_returned",
            "vehicle",
            str(vehicle["code"]),
            f"trip {trip_id} covered {distance:g}"
            f" {METER_UNITS[str(vehicle['kind'])]}"
            + (f", consumption {consumption:g}/100 flagged" if flagged else ""),
        )
    return get_trip(store, trip_id)


def cancel_trip(store: Store, actor: str, trip_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        trip = get_trip(store, trip_id)
        if trip["status"] != "out":
            raise ConflictError(
                f"trip {trip_id} is {trip['status']}",
                code="trip_not_out",
            )
        conn.execute(
            "UPDATE vehicle_trips SET status = 'cancelled',"
            " notes = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), trip_id),
        )
        store.audit(
            conn,
            actor,
            "trip_cancelled",
            "vehicle",
            str(trip["vehicle_code"]),
            f"trip {trip_id} cancelled: {reason}",
        )
    return get_trip(store, trip_id)


def record_check(
    store: Store,
    actor: str,
    vehicle_code: str,
    *,
    checked_by: str,
    failed_items: str = "",
    on: str | None = None,
    notes: str = "",
) -> Row:
    checked_by = validate_text(checked_by, "checked_by", max_len=100)
    failed = [part.strip().lower() for part in failed_items.split(",") if part.strip()]
    for item in failed:
        validate_choice(item, CHECK_ITEMS, "check item")
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    verdict = "fail" if failed else "pass"
    safety_failed = [item for item in failed if item in SAFETY_ITEMS]
    with store.mutate(actor) as conn:
        vehicle = _vehicle_row(store, vehicle_code)
        if vehicle["status"] == "decommissioned":
            raise ConflictError(
                f"vehicle {vehicle['code']} is decommissioned",
                code="vehicle_decommissioned",
            )
        cursor = conn.execute(
            "INSERT INTO vehicle_checks (vehicle_code, checked_on,"
            " checked_by, failed_items, verdict, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                vehicle["code"],
                day,
                checked_by,
                ",".join(sorted(set(failed))),
                verdict,
                notes,
                now_iso(),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        defect_ids: list[int] = []
        for item in sorted(set(failed)):
            cursor = conn.execute(
                "INSERT INTO vehicle_defects (vehicle_code, check_id,"
                " opened_on, item, safety_critical, description,"
                " status, rectified_on, rectified_by, rectification,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?,"
                " 'open', NULL, NULL, '', ?, ?)",
                (
                    vehicle["code"],
                    check_id,
                    day,
                    item,
                    int(item in SAFETY_ITEMS),
                    f"pre-use check failed: {item}",
                    now_iso(),
                    now_iso(),
                ),
            )
            defect_ids.append(int(cursor.lastrowid or 0))
        if safety_failed and vehicle["status"] == "in-service":
            conn.execute(
                "UPDATE vehicles SET status = 'out-of-service',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), vehicle["code"]),
            )
        store.audit(
            conn,
            actor,
            "vehicle_check",
            "vehicle",
            str(vehicle["code"]),
            f"pre-use check {verdict} by {checked_by}"
            + (f"; failed {', '.join(sorted(set(failed)))}" if failed else "")
            + ("; grounded" if safety_failed else ""),
        )
    row = store.one("SELECT * FROM vehicle_checks WHERE id = ?", (check_id,))
    result = dict(row) if row else {}
    result["defect_ids"] = defect_ids
    result["vehicle_status"] = _vehicle_row(store, vehicle_code)["status"]
    return result


def list_defects(
    store: Store,
    *,
    vehicle_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if vehicle_code is not None:
        clauses.append("vehicle_code = ?")
        params.append(validate_code(vehicle_code, "vehicle code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "rectified"), "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM vehicle_defects{where} ORDER BY opened_on, id",  # noqa: S608
        tuple(params),
    )


def rectify_defect(
    store: Store,
    actor: str,
    defect_id: int,
    *,
    rectified_by: str,
    rectification: str,
    on: str | None = None,
) -> Row:
    rectified_by = validate_text(rectified_by, "rectified_by", max_len=100)
    rectification = validate_text(rectification, "rectification")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM vehicle_defects WHERE id = ?",
            (validate_int(defect_id, "defect_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"defect {defect_id} does not exist",
                code="defect_not_found",
            )
        if row["status"] != "open":
            raise ConflictError(
                f"defect {defect_id} is already rectified",
                code="defect_already_rectified",
            )
        if day < str(row["opened_on"]):
            raise ValidationError(
                "rectification predates the defect",
                code="date_before_defect",
            )
        conn.execute(
            "UPDATE vehicle_defects SET status = 'rectified',"
            " rectified_on = ?, rectified_by = ?, rectification = ?,"
            " updated_at = ? WHERE id = ?",
            (day, rectified_by, rectification, now_iso(), defect_id),
        )
        # Grounding lifts automatically once no safety defect is open.
        vehicle = _vehicle_row(store, str(row["vehicle_code"]))
        open_safety = int(
            conn.execute(
                "SELECT COUNT(*) FROM vehicle_defects"
                " WHERE vehicle_code = ? AND status = 'open'"
                " AND safety_critical = 1",
                (vehicle["code"],),
            ).fetchone()[0]
        )
        if (
            vehicle["status"] == "out-of-service"
            and open_safety == 0
            and int(row["safety_critical"]) == 1
        ):
            conn.execute(
                "UPDATE vehicles SET status = 'in-service',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), vehicle["code"]),
            )
        store.audit(
            conn,
            actor,
            "vehicle_defect_rectified",
            "vehicle",
            str(row["vehicle_code"]),
            f"defect {defect_id} ({row['item']}) rectified:" f" {rectification}",
        )
    result = store.one("SELECT * FROM vehicle_defects WHERE id = ?", (defect_id,))
    return dict(result) if result else {}


def record_event(
    store: Store,
    actor: str,
    vehicle_code: str,
    *,
    kind: str,
    on: str | None = None,
    meter_value: float | None = None,
    cost: str | int | None = None,
    new_expiry_on: str | None = None,
    provider: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, EVENT_KINDS, "kind")
    day = date_or_today(on, "on")
    meter = (
        validate_float(meter_value, "meter_value", minimum=0, maximum=10_000_000)
        if meter_value is not None
        else None
    )
    cost_cents = parse_money_cents(str(cost), "cost") if cost is not None else 0
    expiry = date_or_today(new_expiry_on, "new_expiry_on") if new_expiry_on else None
    if kind in ("inspection", "insurance-renewal") and expiry is None:
        raise ValidationError(
            f"a {kind} event needs the new expiry date it grants",
            code="expiry_required",
        )
    if expiry is not None and expiry <= day:
        raise ValidationError(
            "new expiry must be after the event date",
            code="expiry_not_after_event",
        )
    provider = optional_text(provider, "provider", max_len=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        vehicle = _vehicle_row(store, vehicle_code)
        effective_meter = meter if meter is not None else float(vehicle["meter_value"])
        if effective_meter < float(vehicle["meter_value"]):
            raise ValidationError(
                "event meter is behind the recorded meter",
                code="meter_went_backwards",
            )
        cursor = conn.execute(
            "INSERT INTO vehicle_events (vehicle_code, kind, event_on,"
            " meter_value, cost_cents, new_expiry_on, provider, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                vehicle["code"],
                kind,
                day,
                effective_meter,
                cost_cents,
                expiry,
                provider,
                notes,
                now_iso(),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        if kind == "service":
            conn.execute(
                "UPDATE vehicles SET last_service_on = ?,"
                " last_service_meter = ?, meter_value = ?,"
                " updated_at = ? WHERE code = ?",
                (day, effective_meter, effective_meter, now_iso(), vehicle["code"]),
            )
        elif kind == "inspection":
            conn.execute(
                "UPDATE vehicles SET inspection_expires_on = ?,"
                " meter_value = ?, updated_at = ? WHERE code = ?",
                (expiry, effective_meter, now_iso(), vehicle["code"]),
            )
        elif kind == "insurance-renewal":
            conn.execute(
                "UPDATE vehicles SET insurance_expires_on = ?,"
                " meter_value = ?, updated_at = ? WHERE code = ?",
                (expiry, effective_meter, now_iso(), vehicle["code"]),
            )
        else:
            conn.execute(
                "UPDATE vehicles SET meter_value = ?, updated_at = ?" " WHERE code = ?",
                (effective_meter, now_iso(), vehicle["code"]),
            )
        store.audit(
            conn,
            actor,
            "vehicle_event",
            "vehicle",
            str(vehicle["code"]),
            f"{kind} on {day} at meter {effective_meter:g}" f" cost {cost_cents} cents",
        )
    row = store.one("SELECT * FROM vehicle_events WHERE id = ?", (event_id,))
    return dict(row) if row else {}


def list_events(store: Store, vehicle_code: str) -> list[Row]:
    vehicle = _vehicle_row(store, vehicle_code)
    return store.all(
        "SELECT * FROM vehicle_events WHERE vehicle_code = ?" " ORDER BY event_on, id",
        (vehicle["code"],),
    )


def fleet_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    vehicles = [
        _decorate_vehicle(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM vehicles WHERE status != 'decommissioned'" " ORDER BY code"
        )
    ]
    documents = []
    for vehicle in vehicles:
        for label, field in (
            ("insurance", "insurance_expires_on"),
            ("inspection", "inspection_expires_on"),
        ):
            if (
                vehicle[field]
                and days_between(day, str(vehicle[field])) <= DOCUMENT_WARNING_DAYS
            ):
                documents.append(
                    {
                        "vehicle_code": vehicle["code"],
                        "document": label,
                        "expires_on": vehicle[field],
                        "days_left": days_between(day, str(vehicle[field])),
                    }
                )
    trips_out = []
    for trip in list_trips(store, status="out"):
        entry = dict(trip)
        entry["days_out"] = days_between(str(trip["departed_on"]), day)
        entry["overdue"] = entry["days_out"] > TRIP_OVERDUE_DAYS
        trips_out.append(entry)
    drivers = [
        driver
        for driver in list_drivers(store, status="active", as_of=day)
        if int(driver["licence_days_left"]) <= DOCUMENT_WARNING_DAYS
    ]
    return {
        "as_of": day,
        "service_due": [v for v in vehicles if v["service_due"]],
        "documents_expiring": documents,
        "trips_out": trips_out,
        "drivers_licence_expiring": drivers,
        "grounded": [v for v in vehicles if v["status"] == "out-of-service"],
    }


def fleet_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    per_vehicle: list[Row] = []
    for vehicle in list_vehicles(store, as_of=day):
        trips = store.one(
            "SELECT COUNT(*) AS trips,"
            " COALESCE(SUM(distance), 0) AS distance,"
            " COALESCE(SUM(fuel_litres), 0) AS fuel,"
            " COALESCE(SUM(consumption_flagged), 0) AS flagged"
            " FROM vehicle_trips WHERE vehicle_code = ?"
            " AND status = 'returned'",
            (vehicle["code"],),
        )
        costs = store.one(
            "SELECT COALESCE(SUM(cost_cents), 0) AS total"
            " FROM vehicle_events WHERE vehicle_code = ?",
            (vehicle["code"],),
        )
        distance = float(trips["distance"]) if trips else 0.0
        total_cost = int(costs["total"]) if costs else 0
        per_vehicle.append(
            {
                "vehicle_code": vehicle["code"],
                "kind": vehicle["kind"],
                "status": vehicle["status"],
                "trips": int(trips["trips"]) if trips else 0,
                "distance": distance,
                "meter_unit": vehicle["meter_unit"],
                "fuel_litres": float(trips["fuel"]) if trips else 0.0,
                "consumption_flagged_trips": (int(trips["flagged"]) if trips else 0),
                "event_cost_cents": total_cost,
                "cost_cents_per_unit": (
                    round(total_cost / distance, 2) if distance else None
                ),
            }
        )
    due = fleet_due(store, as_of=day)
    return {
        "as_of": day,
        "vehicles": per_vehicle,
        "drivers_active": len(list_drivers(store, status="active")),
        "trips_out": len(due["trips_out"]),
        "service_due": len(due["service_due"]),
        "grounded": len(due["grounded"]),
    }
