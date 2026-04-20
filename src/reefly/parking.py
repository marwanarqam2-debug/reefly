"""Parking and visitor arrival: zones, bays, sessions, permits.

Arrival is where the visitor day starts, and the car park has its
own rules, made mechanical:

* **Bays have kinds and zones have clocks.** A zone (main, overflow,
  staff, coach) carries a maximum stay; bays in it are standard,
  accessible, EV, coach or staff. A parking session occupies one
  bay for one vehicle; a bay cannot hold two sessions at once, an
  accessible bay needs a blue-badge vehicle, a coach bay a coach,
  and a staff bay a staff permit -- misuse is recorded, not waved
  through.
* **Overstay is arithmetic.** A session's allowed minutes come from
  its zone (permit holders and badge holders get longer); leaving
  late freezes the overstay and any charge in cents, and sessions
  still parked past their limit surface in ``due`` while there is
  still time to act.
* **EV charging is tied to the bay.** A charging session can only
  start on an EV bay with a vehicle parked in it, meters kWh, and
  prices energy in cents at the zone tariff; it cannot outlive the
  parking session it belongs to.
* **Coaches book against daily capacity.** Coach bookings reserve
  bays for a date up to the number of coach bays; arrivals and
  no-shows are recorded against the booking.
* **Permits expire.** Staff and annual permits carry an expiry, a
  vehicle registration and a status; an expired or revoked permit
  authorises nothing, and expiries surface before they lapse.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_money_cents,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

ZONE_KINDS = ("main", "overflow", "staff", "coach", "drop-off")
ZONE_STATUSES = ("open", "closed")
BAY_KINDS = ("standard", "accessible", "ev", "coach", "staff")
BAY_STATUSES = ("in-service", "out-of-service")
SESSION_STATUSES = ("parked", "departed")
PERMIT_KINDS = ("staff", "annual", "volunteer", "contractor")
PERMIT_STATUSES = ("active", "revoked")
COACH_BOOKING_STATUSES = ("booked", "arrived", "departed", "no-show", "cancelled")
CHARGING_STATUSES = ("charging", "finished")
INCIDENT_KINDS = (
    "accessible-misuse",
    "ev-blocking",
    "staff-bay-misuse",
    "overstay",
    "other",
)
INCIDENT_STATUSES = ("open", "resolved")

# Badge and permit holders are not on the visitor clock.
BADGE_EXTRA_MINUTES = 120
PERMIT_WARNING_DAYS = 30


def _zone_row(store: Store, code: str) -> Row:
    code = validate_code(code, "zone code")
    row = store.one("SELECT * FROM carpark_zones WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"car-park zone {code} does not exist", code="zone_not_found"
        )
    return row


def create_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "main",
    max_stay_minutes: int = 480,
    overstay_charge_per_hour: str | int | None = None,
    ev_price_per_kwh: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "zone code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, ZONE_KINDS, "kind")
    max_stay = validate_int(
        max_stay_minutes, "max_stay_minutes", minimum=15, maximum=10080
    )
    overstay_cents = (
        parse_money_cents(str(overstay_charge_per_hour), "overstay_charge_per_hour")
        if overstay_charge_per_hour is not None
        else 0
    )
    ev_cents = (
        parse_money_cents(str(ev_price_per_kwh), "ev_price_per_kwh")
        if ev_price_per_kwh is not None
        else 0
    )
    if overstay_cents < 0 or ev_cents < 0:
        raise ValidationError("charges cannot be negative", code="invalid_money")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM carpark_zones WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"car-park zone {code} already exists", code="zone_exists"
            )
        conn.execute(
            "INSERT INTO carpark_zones (code, name, kind,"
            " max_stay_minutes, overstay_cents_per_hour,"
            " ev_cents_per_kwh, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)",
            (
                code,
                name,
                kind,
                max_stay,
                overstay_cents,
                ev_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "carpark_zone_created",
            "carpark_zone",
            code,
            f"{name} ({kind}), max stay {max_stay} min",
        )
    return get_zone(store, code)


def _decorate_zone(store: Store, row: Row) -> Row:
    row = dict(row)
    counts = store.one(
        "SELECT COUNT(*) AS bays,"
        " COALESCE(SUM(status = 'in-service'), 0) AS in_service"
        " FROM parking_bays WHERE zone_code = ?",
        (row["code"],),
    )
    occupied = store.scalar(
        "SELECT COUNT(*) FROM parking_sessions s"
        " JOIN parking_bays b ON b.code = s.bay_code"
        " WHERE b.zone_code = ? AND s.status = 'parked'",
        (row["code"],),
    )
    row["bays_total"] = int(counts["bays"]) if counts else 0
    row["bays_in_service"] = int(counts["in_service"]) if counts else 0
    row["bays_occupied"] = int(occupied or 0)
    row["occupancy_percent"] = percent(row["bays_occupied"], row["bays_in_service"])
    return row


def get_zone(store: Store, code: str) -> Row:
    zone = _decorate_zone(store, _zone_row(store, code))
    zone["bays"] = list_bays(store, zone_code=code)
    return zone


def list_zones(store: Store) -> list[Row]:
    rows = store.all("SELECT * FROM carpark_zones ORDER BY code")
    return [_decorate_zone(store, row) for row in rows]


def set_zone_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, ZONE_STATUSES, "status")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, code)
        if zone["status"] == status:
            raise ConflictError(
                f"zone {zone['code']} is already {status}", code="status_unchanged"
            )
        if status == "closed":
            parked = conn.execute(
                "SELECT COUNT(*) AS n FROM parking_sessions s"
                " JOIN parking_bays b ON b.code = s.bay_code"
                " WHERE b.zone_code = ? AND s.status = 'parked'",
                (zone["code"],),
            ).fetchone()
            if parked and int(parked["n"]) > 0:
                raise ConflictError(
                    f"zone {zone['code']} still has {parked['n']}"
                    " vehicle(s) parked; it closes empty",
                    code="zone_occupied",
                )
        conn.execute(
            "UPDATE carpark_zones SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), zone["code"]),
        )
        store.audit(
            conn,
            actor,
            "carpark_zone_status",
            "carpark_zone",
            str(zone["code"]),
            f"{zone['status']} -> {status}",
        )
    return get_zone(store, code)


def _bay_row(store: Store, code: str) -> Row:
    code = validate_code(code, "bay code")
    row = store.one("SELECT * FROM parking_bays WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"parking bay {code} does not exist", code="bay_not_found")
    return row


def create_bay(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    kind: str = "standard",
    charger_kw: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "bay code")
    kind = validate_choice(kind, BAY_KINDS, "kind")
    if kind == "ev" and not charger_kw:
        raise ValidationError(
            "an EV bay needs its charger rating in kW", code="charger_required"
        )
    if kind != "ev" and charger_kw:
        raise ValidationError(
            "only EV bays carry a charger rating", code="charger_not_ev"
        )
    kw = (
        validate_float(charger_kw, "charger_kw", minimum=1, maximum=350)
        if charger_kw is not None
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code)
        if kind == "coach" and zone["kind"] not in ("coach", "main", "overflow"):
            raise ValidationError(
                f"coach bays do not belong in a {zone['kind']} zone",
                code="bay_zone_mismatch",
            )
        if kind == "staff" and zone["kind"] not in ("staff", "main"):
            raise ValidationError(
                f"staff bays do not belong in a {zone['kind']} zone",
                code="bay_zone_mismatch",
            )
        if conn.execute(
            "SELECT code FROM parking_bays WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"parking bay {code} already exists", code="bay_exists")
        conn.execute(
            "INSERT INTO parking_bays (code, zone_code, kind,"
            " charger_kw, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'in-service', ?, ?, ?)",
            (code, zone["code"], kind, kw, notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "parking_bay_created",
            "parking_bay",
            code,
            f"{kind} bay in {zone['code']}",
        )
    return get_bay(store, code)


def _decorate_bay(store: Store, row: Row) -> Row:
    row = dict(row)
    session = store.one(
        "SELECT id, registration FROM parking_sessions"
        " WHERE bay_code = ? AND status = 'parked'",
        (row["code"],),
    )
    row["occupied_by"] = dict(session) if session else None
    return row


def get_bay(store: Store, code: str) -> Row:
    return _decorate_bay(store, _bay_row(store, code))


def list_bays(
    store: Store, *, zone_code: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, BAY_KINDS, "kind"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(f"SELECT * FROM parking_bays{where} ORDER BY code", tuple(params))  # noqa: S608
    return [_decorate_bay(store, row) for row in rows]


def set_bay_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, BAY_STATUSES, "status")
    with store.mutate(actor) as conn:
        bay = _bay_row(store, code)
        if bay["status"] == status:
            raise ConflictError(
                f"bay {bay['code']} is already {status}", code="status_unchanged"
            )
        if (
            status == "out-of-service"
            and conn.execute(
                "SELECT id FROM parking_sessions WHERE bay_code = ?"
                " AND status = 'parked'",
                (bay["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"bay {bay['code']} is occupied; it leaves service empty",
                code="bay_occupied",
            )
        conn.execute(
            "UPDATE parking_bays SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), bay["code"]),
        )
        store.audit(
            conn,
            actor,
            "parking_bay_status",
            "parking_bay",
            str(bay["code"]),
            f"{bay['status']} -> {status}",
        )
    return get_bay(store, code)


# -- permits ---------------------------------------------------------------


def _permit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "permit code")
    row = store.one("SELECT * FROM parking_permits WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"parking permit {code} does not exist", code="permit_not_found"
        )
    return row


def create_permit(
    store: Store,
    actor: str,
    *,
    code: str,
    holder: str,
    kind: str,
    registration: str,
    issued_on: str | None = None,
    expires_on: str,
    fee: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "permit code")
    holder = validate_text(holder, "holder", max_len=100)
    kind = validate_choice(kind, PERMIT_KINDS, "kind")
    registration = validate_text(registration, "registration", max_len=20).upper()
    issued = date_or_today(issued_on, "issued_on")
    expires = date_or_today(expires_on, "expires_on")
    if expires < issued:
        raise ValidationError("permit expires before it is issued", code="date_order")
    fee_cents = parse_money_cents(str(fee), "fee") if fee is not None else 0
    if fee_cents < 0:
        raise ValidationError("fee cannot be negative", code="invalid_money")
    if kind == "staff" and fee_cents > 0:
        raise ValidationError("staff permits are not sold", code="staff_permit_fee")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        clash = conn.execute(
            "SELECT code FROM parking_permits WHERE registration = ?"
            " AND status = 'active' AND expires_on >= ? AND issued_on <= ?",
            (registration, issued, expires),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"{registration} already holds permit {clash['code']}"
                " over that span",
                code="permit_overlap",
            )
        if conn.execute(
            "SELECT code FROM parking_permits WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"parking permit {code} already exists", code="permit_exists"
            )
        conn.execute(
            "INSERT INTO parking_permits (code, holder, kind,"
            " registration, issued_on, expires_on, fee_cents, status,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?,"
            " ?, ?, 'active', ?, ?, ?)",
            (
                code,
                holder,
                kind,
                registration,
                issued,
                expires,
                fee_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "parking_permit_created",
            "parking_permit",
            code,
            f"{kind} permit for {holder} ({registration}) to {expires}",
        )
    return get_permit(store, code)


def _decorate_permit(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["valid"] = row["status"] == "active" and str(row["issued_on"]) <= day <= str(
        row["expires_on"]
    )
    row["days_to_expiry"] = days_between(day, str(row["expires_on"]))
    row["expiring_soon"] = (
        row["valid"] and int(row["days_to_expiry"]) <= PERMIT_WARNING_DAYS
    )
    return row


def get_permit(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_permit(_permit_row(store, code), as_of=as_of)


def list_permits(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM parking_permits WHERE status = ? ORDER BY expires_on, code",
            (validate_choice(status, PERMIT_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM parking_permits ORDER BY expires_on, code")
    return [_decorate_permit(row, as_of=as_of) for row in rows]


def revoke_permit(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        permit = _permit_row(store, code)
        if permit["status"] != "active":
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']}",
                code="permit_not_active",
            )
        conn.execute(
            "UPDATE parking_permits SET status = 'revoked', notes = ?,"
            " updated_at = ? WHERE code = ?",
            (reason, now_iso(), permit["code"]),
        )
        store.audit(
            conn,
            actor,
            "parking_permit_revoked",
            "parking_permit",
            str(permit["code"]),
            reason,
        )
    return get_permit(store, code)


def _valid_permit_for(store: Store, registration: str, day: str) -> Row | None:
    return store.one(
        "SELECT * FROM parking_permits WHERE registration = ?"
        " AND status = 'active' AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on DESC LIMIT 1",
        (registration, day, day),
    )


# -- parking sessions ------------------------------------------------------


def allowed_minutes(zone_max: int, *, badge: bool, permit_kind: str | None) -> int:
    """How long a vehicle may stay: permits are off the visitor clock."""
    if permit_kind in ("staff", "volunteer", "contractor"):
        return max(zone_max, 12 * 60)
    if permit_kind == "annual":
        return max(zone_max, 10 * 60)
    return zone_max + (BADGE_EXTRA_MINUTES if badge else 0)


def overstay_charge_cents(overstay_minutes: int, cents_per_hour: int) -> int:
    """Overstay billed per started hour."""
    if overstay_minutes <= 0 or cents_per_hour <= 0:
        return 0
    hours = (overstay_minutes + 59) // 60
    return hours * cents_per_hour


def park(
    store: Store,
    actor: str,
    *,
    bay_code: str,
    registration: str,
    parked_on: str | None = None,
    parked_at: str = "09:00",
    blue_badge: bool = False,
    vehicle_kind: str = "car",
    notes: str = "",
) -> Row:
    registration = validate_text(registration, "registration", max_len=20).upper()
    day = date_or_today(parked_on, "parked_on")
    minutes = parse_time_minutes(parked_at, "parked_at")
    vehicle_kind = validate_choice(
        vehicle_kind, ("car", "coach", "motorcycle", "van"), "vehicle_kind"
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        bay = _bay_row(store, bay_code)
        zone = _zone_row(store, str(bay["zone_code"]))
        if zone["status"] != "open":
            raise ConflictError(f"zone {zone['code']} is closed", code="zone_closed")
        if bay["status"] != "in-service":
            raise ConflictError(
                f"bay {bay['code']} is out of service", code="bay_out_of_service"
            )
        if conn.execute(
            "SELECT id FROM parking_sessions WHERE bay_code = ?"
            " AND status = 'parked'",
            (bay["code"],),
        ).fetchone():
            raise ConflictError(
                f"bay {bay['code']} is already occupied", code="bay_occupied"
            )
        if conn.execute(
            "SELECT id FROM parking_sessions WHERE registration = ?"
            " AND status = 'parked'",
            (registration,),
        ).fetchone():
            raise ConflictError(
                f"{registration} is already parked", code="vehicle_already_parked"
            )
        permit = _valid_permit_for(store, registration, day)
        permit_kind = str(permit["kind"]) if permit else None
        if bay["kind"] == "accessible" and not blue_badge:
            raise ConflictError(
                f"bay {bay['code']} is an accessible bay; parking"
                " there needs a blue badge (record misuse as an"
                " incident instead)",
                code="badge_required",
            )
        if bay["kind"] == "coach" and vehicle_kind != "coach":
            raise ConflictError(
                f"bay {bay['code']} is a coach bay", code="coach_bay_only"
            )
        if vehicle_kind == "coach" and bay["kind"] != "coach":
            raise ConflictError(
                "a coach parks in a coach bay, not a car bay",
                code="coach_needs_coach_bay",
            )
        if bay["kind"] == "staff" and permit_kind not in (
            "staff",
            "volunteer",
            "contractor",
        ):
            raise ConflictError(
                f"bay {bay['code']} is a staff bay; {registration}"
                " holds no staff permit valid today",
                code="staff_permit_required",
            )
        allowed = allowed_minutes(
            int(zone["max_stay_minutes"]), badge=blue_badge, permit_kind=permit_kind
        )
        cursor = conn.execute(
            "INSERT INTO parking_sessions (bay_code, registration,"
            " vehicle_kind, blue_badge, permit_code, parked_on,"
            " parked_minutes, departed_on, departed_minutes,"
            " allowed_minutes, overstay_minutes, charge_cents,"
            " status, notes, created_at, updated_at) VALUES (?, ?,"
            " ?, ?, ?, ?, ?, NULL, NULL, ?, 0, 0, 'parked', ?, ?, ?)",
            (
                bay["code"],
                registration,
                vehicle_kind,
                int(blue_badge),
                permit["code"] if permit else None,
                day,
                minutes,
                allowed,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        session_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "vehicle_parked",
            "parking_bay",
            str(bay["code"]),
            f"{registration} parked, allowed {allowed} min"
            + (f" on permit {permit['code']}" if permit else ""),
        )
    return get_session(store, session_id)


def _session_row(store: Store, session_id: int) -> Row:
    row = store.one(
        "SELECT * FROM parking_sessions WHERE id = ?",
        (validate_int(session_id, "session_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"parking session {session_id} does not exist", code="session_not_found"
        )
    return row


def _decorate_session(
    row: Row, *, as_of: str | None = None, at: str | None = None
) -> Row:
    row = dict(row)
    if row["status"] == "parked":
        day = as_of or today_iso()
        minutes = parse_time_minutes(at, "at") if at else 23 * 60 + 59
        stayed = (
            days_between(str(row["parked_on"]), day) * 1440
            + minutes
            - int(row["parked_minutes"])
        )
        row["stayed_minutes"] = max(0, stayed)
        row["overstay_minutes_now"] = max(
            0, row["stayed_minutes"] - int(row["allowed_minutes"])
        )
        row["overstaying"] = row["overstay_minutes_now"] > 0
    else:
        row["stayed_minutes"] = (
            days_between(str(row["parked_on"]), str(row["departed_on"])) * 1440
            + int(row["departed_minutes"])
            - int(row["parked_minutes"])
        )
        row["overstay_minutes_now"] = int(row["overstay_minutes"])
        row["overstaying"] = int(row["overstay_minutes"]) > 0
    return row


def get_session(
    store: Store, session_id: int, *, as_of: str | None = None, at: str | None = None
) -> Row:
    return _decorate_session(_session_row(store, session_id), as_of=as_of, at=at)


def list_sessions(
    store: Store,
    *,
    status: str | None = None,
    as_of: str | None = None,
    at: str | None = None,
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM parking_sessions WHERE status = ?"
            " ORDER BY parked_on, parked_minutes, id",
            (validate_choice(status, SESSION_STATUSES, "status"),),
        )
    else:
        rows = store.all(
            "SELECT * FROM parking_sessions" " ORDER BY parked_on, parked_minutes, id"
        )
    return [_decorate_session(row, as_of=as_of, at=at) for row in rows]


def depart(
    store: Store,
    actor: str,
    session_id: int,
    *,
    departed_on: str | None = None,
    departed_at: str = "17:00",
) -> Row:
    day = date_or_today(departed_on, "departed_on")
    minutes = parse_time_minutes(departed_at, "departed_at")
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "parked":
            raise ConflictError(
                f"session {session_id} already departed", code="session_departed"
            )
        stayed = (
            days_between(str(session["parked_on"]), day) * 1440
            + minutes
            - int(session["parked_minutes"])
        )
        if stayed < 0:
            raise ValidationError("departure predates arrival", code="date_order")
        charging = conn.execute(
            "SELECT id FROM ev_charging_sessions WHERE session_id = ?"
            " AND status = 'charging'",
            (session_id,),
        ).fetchone()
        if charging:
            raise ConflictError(
                "the vehicle is still charging; finish the charging"
                " session before it departs",
                code="still_charging",
            )
        bay = _bay_row(store, str(session["bay_code"]))
        zone = _zone_row(store, str(bay["zone_code"]))
        overstay = max(0, stayed - int(session["allowed_minutes"]))
        charge = overstay_charge_cents(overstay, int(zone["overstay_cents_per_hour"]))
        conn.execute(
            "UPDATE parking_sessions SET departed_on = ?,"
            " departed_minutes = ?, overstay_minutes = ?,"
            " charge_cents = ?, status = 'departed', updated_at = ?"
            " WHERE id = ?",
            (day, minutes, overstay, charge, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "vehicle_departed",
            "parking_bay",
            str(bay["code"]),
            f"{session['registration']} stayed {stayed} min"
            + (f", overstay {overstay} min charged {charge}c" if overstay else ""),
        )
    return get_session(store, session_id)


# -- EV charging -----------------------------------------------------------


def start_charging(
    store: Store,
    actor: str,
    *,
    session_id: int,
    started_on: str | None = None,
    started_at: str = "09:05",
) -> Row:
    day = date_or_today(started_on, "started_on")
    minutes = parse_time_minutes(started_at, "started_at")
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "parked":
            raise ConflictError("the vehicle has departed", code="session_departed")
        bay = _bay_row(store, str(session["bay_code"]))
        if bay["kind"] != "ev":
            raise ConflictError(
                f"bay {bay['code']} is a {bay['kind']} bay, not an EV bay",
                code="not_ev_bay",
            )
        if conn.execute(
            "SELECT id FROM ev_charging_sessions WHERE session_id = ?"
            " AND status = 'charging'",
            (session_id,),
        ).fetchone():
            raise ConflictError(
                "this vehicle is already charging", code="already_charging"
            )
        if (day, minutes) < (str(session["parked_on"]), int(session["parked_minutes"])):
            raise ValidationError("charging predates arrival", code="date_order")
        cursor = conn.execute(
            "INSERT INTO ev_charging_sessions (session_id, bay_code,"
            " started_on, started_minutes, finished_on,"
            " finished_minutes, kwh, cost_cents, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, NULL, NULL, 0, 0,"
            " 'charging', ?, ?)",
            (session_id, bay["code"], day, minutes, now_iso(), now_iso()),
        )
        charging_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "ev_charging_started",
            "parking_bay",
            str(bay["code"]),
            f"{session['registration']} charging at {bay['charger_kw']} kW",
        )
    return get_charging(store, charging_id)


def get_charging(store: Store, charging_id: int) -> Row:
    row = store.one(
        "SELECT * FROM ev_charging_sessions WHERE id = ?",
        (validate_int(charging_id, "charging_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"charging session {charging_id} does not exist", code="charging_not_found"
        )
    return dict(row)


def list_charging(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM ev_charging_sessions WHERE status = ? ORDER BY id",
            (validate_choice(status, CHARGING_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM ev_charging_sessions ORDER BY id")
    return [dict(row) for row in rows]


def finish_charging(
    store: Store,
    actor: str,
    charging_id: int,
    *,
    kwh: float,
    finished_on: str | None = None,
    finished_at: str = "13:00",
) -> Row:
    energy = validate_float(kwh, "kwh", minimum=0.01, maximum=500)
    day = date_or_today(finished_on, "finished_on")
    minutes = parse_time_minutes(finished_at, "finished_at")
    with store.mutate(actor) as conn:
        charging = get_charging(store, charging_id)
        if charging["status"] != "charging":
            raise ConflictError("charging already finished", code="charging_finished")
        elapsed = (
            days_between(str(charging["started_on"]), day) * 1440
            + minutes
            - int(charging["started_minutes"])
        )
        if elapsed <= 0:
            raise ValidationError("finish predates start", code="date_order")
        bay = _bay_row(store, str(charging["bay_code"]))
        # Energy cannot exceed what the charger could deliver.
        max_kwh = float(bay["charger_kw"] or 0) * elapsed / 60.0
        if energy > max_kwh + 0.01:
            raise ValidationError(
                f"{energy:g} kWh in {elapsed} min exceeds a"
                f" {bay['charger_kw']} kW charger (max {max_kwh:.1f} kWh)",
                code="energy_exceeds_charger",
            )
        zone = _zone_row(store, str(bay["zone_code"]))
        cost_cents = round(energy * int(zone["ev_cents_per_kwh"]))
        conn.execute(
            "UPDATE ev_charging_sessions SET finished_on = ?,"
            " finished_minutes = ?, kwh = ?, cost_cents = ?,"
            " status = 'finished', updated_at = ? WHERE id = ?",
            (day, minutes, energy, cost_cents, now_iso(), charging_id),
        )
        store.audit(
            conn,
            actor,
            "ev_charging_finished",
            "parking_bay",
            str(bay["code"]),
            f"{energy:g} kWh for {cost_cents}c",
        )
    return get_charging(store, charging_id)


# -- coach bookings --------------------------------------------------------


def coach_capacity(store: Store) -> int:
    return int(
        store.scalar(
            "SELECT COUNT(*) FROM parking_bays"
            " WHERE kind = 'coach' AND status = 'in-service'"
        )
        or 0
    )


def create_coach_booking(
    store: Store,
    actor: str,
    *,
    code: str,
    operator: str,
    visit_on: str,
    arrival_at: str = "10:00",
    passengers: int = 0,
    contact: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "booking code")
    operator = validate_text(operator, "operator", max_len=100)
    day = date_or_today(visit_on, "visit_on")
    minutes = parse_time_minutes(arrival_at, "arrival_at")
    passengers = validate_int(passengers, "passengers", minimum=0, maximum=200)
    contact = optional_text(contact, "contact", max_len=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        capacity = coach_capacity(store)
        if capacity == 0:
            raise ConflictError(
                "there are no coach bays in service to book against",
                code="no_coach_capacity",
            )
        booked = conn.execute(
            "SELECT COUNT(*) AS n FROM coach_bookings WHERE visit_on = ?"
            " AND status IN ('booked', 'arrived')",
            (day,),
        ).fetchone()
        if booked and int(booked["n"]) >= capacity:
            raise ConflictError(
                f"coach capacity for {day} is {capacity} and already" " fully booked",
                code="coach_capacity_full",
            )
        if conn.execute(
            "SELECT code FROM coach_bookings WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"coach booking {code} already exists", code="booking_exists"
            )
        conn.execute(
            "INSERT INTO coach_bookings (code, operator, visit_on,"
            " arrival_minutes, passengers, contact, status,"
            " session_id, notes, created_at, updated_at) VALUES"
            " (?, ?, ?, ?, ?, ?, 'booked', NULL, ?, ?, ?)",
            (
                code,
                operator,
                day,
                minutes,
                passengers,
                contact,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "coach_booked",
            "coach_booking",
            code,
            f"{operator} on {day} with {passengers} passengers",
        )
    return get_coach_booking(store, code)


def get_coach_booking(store: Store, code: str) -> Row:
    code = validate_code(code, "booking code")
    row = store.one("SELECT * FROM coach_bookings WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"coach booking {code} does not exist", code="booking_not_found"
        )
    return dict(row)


def list_coach_bookings(
    store: Store, *, visit_on: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if visit_on is not None:
        clauses.append("visit_on = ?")
        params.append(date_or_today(visit_on, "visit_on"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, COACH_BOOKING_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM coach_bookings{where} ORDER BY visit_on, arrival_minutes, code",  # noqa: S608
        tuple(params),
    )
    return [dict(row) for row in rows]


def set_coach_booking_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    session_id: int | None = None,
) -> Row:
    status = validate_choice(status, COACH_BOOKING_STATUSES, "status")
    transitions = {
        "booked": ("arrived", "no-show", "cancelled"),
        "arrived": ("departed",),
        "departed": (),
        "no-show": (),
        "cancelled": (),
    }
    with store.mutate(actor) as conn:
        booking = get_coach_booking(store, code)
        if status not in transitions[str(booking["status"])]:
            raise ConflictError(
                f"a {booking['status']} booking cannot become {status}",
                code="booking_transition",
            )
        if status == "arrived" and session_id is not None:
            session = _session_row(store, session_id)
            bay = _bay_row(store, str(session["bay_code"]))
            if bay["kind"] != "coach" or session["vehicle_kind"] != "coach":
                raise ConflictError(
                    "an arriving coach links to a coach session in a" " coach bay",
                    code="coach_session_required",
                )
        conn.execute(
            "UPDATE coach_bookings SET status = ?,"
            " session_id = COALESCE(?, session_id), updated_at = ?"
            " WHERE code = ?",
            (status, session_id, now_iso(), booking["code"]),
        )
        store.audit(
            conn,
            actor,
            "coach_booking_status",
            "coach_booking",
            str(booking["code"]),
            f"{booking['status']} -> {status}",
        )
    return get_coach_booking(store, code)


# -- incidents -------------------------------------------------------------


def record_incident(
    store: Store,
    actor: str,
    *,
    bay_code: str,
    kind: str,
    registration: str,
    observed_on: str | None = None,
    observed_by: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, INCIDENT_KINDS, "kind")
    registration = validate_text(registration, "registration", max_len=20).upper()
    day = date_or_today(observed_on, "observed_on")
    observed_by = optional_text(observed_by, "observed_by", max_len=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        bay = _bay_row(store, bay_code)
        expected = {
            "accessible-misuse": "accessible",
            "ev-blocking": "ev",
            "staff-bay-misuse": "staff",
        }.get(kind)
        if expected and bay["kind"] != expected:
            raise ValidationError(
                f"{kind} happens on a {expected} bay, not a" f" {bay['kind']} bay",
                code="incident_bay_mismatch",
            )
        # Repeat misuse by the same vehicle escalates the count.
        prior = conn.execute(
            "SELECT COUNT(*) AS n FROM parking_incidents"
            " WHERE registration = ? AND kind = ?",
            (registration, kind),
        ).fetchone()
        repeat_count = int(prior["n"]) + 1 if prior else 1
        cursor = conn.execute(
            "INSERT INTO parking_incidents (bay_code, kind,"
            " registration, observed_on, observed_by, repeat_count,"
            " status, resolved_on, resolution, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'open', NULL,"
            " '', ?, ?, ?)",
            (
                bay["code"],
                kind,
                registration,
                day,
                observed_by,
                repeat_count,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "parking_incident",
            "parking_bay",
            str(bay["code"]),
            f"{kind} by {registration} (occurrence {repeat_count})",
        )
    return get_incident(store, incident_id)


def get_incident(store: Store, incident_id: int) -> Row:
    row = store.one(
        "SELECT * FROM parking_incidents WHERE id = ?",
        (validate_int(incident_id, "incident_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"parking incident {incident_id} does not exist", code="incident_not_found"
        )
    return dict(row)


def list_incidents(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM parking_incidents WHERE status = ?"
            " ORDER BY observed_on, id",
            (validate_choice(status, INCIDENT_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM parking_incidents ORDER BY observed_on, id")
    return [dict(row) for row in rows]


def resolve_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    resolution: str,
    resolved_on: str | None = None,
) -> Row:
    resolution = validate_text(resolution, "resolution")
    day = date_or_today(resolved_on, "resolved_on")
    with store.mutate(actor) as conn:
        incident = get_incident(store, incident_id)
        if incident["status"] != "open":
            raise ConflictError("incident already resolved", code="incident_resolved")
        if day < str(incident["observed_on"]):
            raise ValidationError("resolution predates the incident", code="date_order")
        conn.execute(
            "UPDATE parking_incidents SET status = 'resolved',"
            " resolved_on = ?, resolution = ?, updated_at = ?"
            " WHERE id = ?",
            (day, resolution, now_iso(), incident_id),
        )
        store.audit(
            conn,
            actor,
            "parking_incident_resolved",
            "parking_bay",
            str(incident["bay_code"]),
            resolution,
        )
    return get_incident(store, incident_id)


def parking_due(
    store: Store, *, as_of: str | None = None, at: str | None = None
) -> Row:
    day = date_or_today(as_of, "as_of")
    parked = list_sessions(store, status="parked", as_of=day, at=at)
    permits = list_permits(store, status="active", as_of=day)
    return {
        "as_of": day,
        "zones": list_zones(store),
        "parked": parked,
        "overstaying": [s for s in parked if s["overstaying"]],
        "permits_expiring_soon": [p for p in permits if p["expiring_soon"]],
        "permits_expired": [p for p in permits if str(p["expires_on"]) < day],
        "coach_bookings_today": list_coach_bookings(store, visit_on=day),
        "coach_capacity": coach_capacity(store),
        "charging_now": list_charging(store, status="charging"),
        "incidents_open": list_incidents(store, status="open"),
    }


def parking_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    zones = list_zones(store)
    bays = list_bays(store)
    departed = list_sessions(store, status="departed")
    charging = list_charging(store, status="finished")
    due = parking_due(store, as_of=day)
    return {
        "as_of": day,
        "zones_open": len([z for z in zones if z["status"] == "open"]),
        "bays_total": len(bays),
        "bays_occupied": sum(int(z["bays_occupied"]) for z in zones),
        "occupancy_percent": percent(
            sum(int(z["bays_occupied"]) for z in zones),
            sum(int(z["bays_in_service"]) for z in zones),
        ),
        "accessible_bays": len([b for b in bays if b["kind"] == "accessible"]),
        "ev_bays": len([b for b in bays if b["kind"] == "ev"]),
        "sessions_departed": len(departed),
        "sessions_overstayed": len(
            [s for s in departed if int(s["overstay_minutes"]) > 0]
        ),
        "overstay_charge_cents_total": sum(int(s["charge_cents"]) for s in departed),
        "overstaying_now": len(due["overstaying"]),
        "ev_sessions_finished": len(charging),
        "ev_kwh_total": round(sum(float(c["kwh"]) for c in charging), 2),
        "ev_cost_cents_total": sum(int(c["cost_cents"]) for c in charging),
        "permits_active": len(list_permits(store, status="active", as_of=day)),
        "permits_expiring_soon": len(due["permits_expiring_soon"]),
        "coach_capacity_per_day": coach_capacity(store),
        "incidents_open": len(due["incidents_open"]),
        "incidents_total": len(list_incidents(store)),
    }
