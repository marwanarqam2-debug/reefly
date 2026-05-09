"""Touch pools: supervised handling sessions with animal rest rules.

A touch pool is the one place visitors put their hands in the
water, so it is governed from both sides -- the animals' welfare
and the visitors' safety:

* **Only handleable species live in a touch pool.** A species whose
  temperament is aggressive or territorial is refused at stocking
  time, whatever its size, and every stocked species carries a
  daily handling cap in minutes plus whole rest days each week.
* **Sessions respect the animals' clock.** Scheduling a session
  checks the pool is open, the visitor count fits the pool
  capacity, staffing meets the ratio, the session fits the pool's
  maximum length, no other session overlaps (rest buffer
  included), and no stocked species would exceed its daily
  handling cap or lose its rest days that week.
* **Opening is gated on evidence.** A session opens only with a
  named hand-washing attestation and a same-day water check taken
  shortly before the start whose temperature sits inside every
  stocked species' range -- the narrowest resident sets the band.
* **Incidents are followed up.** Bites, scratches, slips and
  allergic reactions are logged against the session with first
  aid named; a serious incident always needs follow-up, resolved
  by someone other than the first-aider, and open follow-ups age
  into ``touchpool due``.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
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

POOL_STATUSES = ("open", "closed", "maintenance")
SESSION_STATUSES = ("scheduled", "open", "closed", "cancelled")
INCIDENT_KINDS = ("bite", "scratch", "slip", "allergic", "other")
INCIDENT_SEVERITIES = ("minor", "moderate", "serious")
INCIDENT_STATUSES = ("open", "resolved")

# Temperaments that never belong under visitors' hands.
UNHANDLEABLE = ("aggressive", "territorial")
# One staff member supervises at most this many visitors.
VISITORS_PER_STAFF = 15
# The opening water check must be this fresh, in minutes.
WATER_CHECK_FRESH_MINUTES = 120
# Open incident follow-ups surface as overdue after this many days.
FOLLOW_UP_DAYS = 3


def staff_required(visitor_count: int) -> int:
    """Staff needed for ``visitor_count`` visitors at the ratio."""
    if visitor_count <= 0:
        return 1
    return max(1, -(-visitor_count // VISITORS_PER_STAFF))


def _pool_row(store: Store, code: str) -> Row:
    code = validate_code(code, "pool code")
    row = store.one("SELECT * FROM touch_pools WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"touch pool {code} does not exist", code="pool_not_found")
    return row


def create_pool(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    exhibit_code: str,
    capacity: int,
    max_session_minutes: int = 45,
    rest_minutes_between: int = 30,
    notes: str = "",
) -> Row:
    code = validate_code(code, "pool code")
    name = validate_text(name, "name", max_len=120)
    capacity = validate_int(capacity, "capacity", minimum=1, maximum=60)
    max_session_minutes = validate_int(
        max_session_minutes, "max_session_minutes", minimum=15, maximum=120
    )
    rest_minutes_between = validate_int(
        rest_minutes_between, "rest_minutes_between", minimum=0, maximum=240
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = validate_code(exhibit_code, "exhibit code")
        if not conn.execute(
            "SELECT code FROM exhibits WHERE code = ?", (exhibit,)
        ).fetchone():
            raise NotFoundError(
                f"exhibit {exhibit} does not exist", code="exhibit_not_found"
            )
        if conn.execute(
            "SELECT code FROM touch_pools WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"touch pool {code} already exists", code="pool_exists")
        conn.execute(
            "INSERT INTO touch_pools (code, name, exhibit_code, capacity,"
            " max_session_minutes, rest_minutes_between, status, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'open',"
            " ?, ?, ?)",
            (
                code,
                name,
                exhibit,
                capacity,
                max_session_minutes,
                rest_minutes_between,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "touch_pool_created",
            "touch_pool",
            code,
            f"{name} in {exhibit}, capacity {capacity}",
        )
    return get_pool(store, code)


def _decorate_pool(store: Store, row: Row) -> Row:
    row = dict(row)
    stocked = store.all(
        "SELECT ps.species_code, ps.max_handling_minutes_per_day,"
        " ps.rest_days_per_week, s.common_name, s.temperament,"
        " s.temp_min_c, s.temp_max_c"
        " FROM touch_pool_species ps"
        " JOIN species s ON s.code = ps.species_code"
        " WHERE ps.pool_code = ? ORDER BY ps.species_code",
        (row["code"],),
    )
    row["species"] = stocked
    row["species_count"] = len(stocked)
    if stocked:
        row["temp_band_c"] = [
            max(float(s["temp_min_c"]) for s in stocked),
            min(float(s["temp_max_c"]) for s in stocked),
        ]
    else:
        row["temp_band_c"] = None
    return row


def get_pool(store: Store, code: str) -> Row:
    return _decorate_pool(store, _pool_row(store, code))


def list_pools(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        status = validate_choice(status, POOL_STATUSES, "status")
        rows = store.all(
            "SELECT * FROM touch_pools WHERE status = ? ORDER BY code", (status,)
        )
    else:
        rows = store.all("SELECT * FROM touch_pools ORDER BY code")
    return [_decorate_pool(store, row) for row in rows]


def set_pool_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, POOL_STATUSES, "status")
    with store.mutate(actor) as conn:
        pool = _pool_row(store, code)
        if pool["status"] == status:
            raise ConflictError(
                f"touch pool {pool['code']} is already {status}",
                code="status_unchanged",
            )
        if (
            status != "open"
            and conn.execute(
                "SELECT id FROM touch_sessions WHERE pool_code = ?"
                " AND status = 'open'",
                (pool["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"touch pool {pool['code']} has a session open;" " it closes empty",
                code="session_open",
            )
        conn.execute(
            "UPDATE touch_pools SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), pool["code"]),
        )
        store.audit(
            conn,
            actor,
            "touch_pool_status",
            "touch_pool",
            str(pool["code"]),
            f"{pool['status']} -> {status}",
        )
    return get_pool(store, code)


def stock_species(
    store: Store,
    actor: str,
    *,
    pool_code: str,
    species_code: str,
    max_handling_minutes_per_day: int = 180,
    rest_days_per_week: int = 2,
) -> Row:
    max_handling_minutes_per_day = validate_int(
        max_handling_minutes_per_day,
        "max_handling_minutes_per_day",
        minimum=15,
        maximum=720,
    )
    rest_days_per_week = validate_int(
        rest_days_per_week, "rest_days_per_week", minimum=0, maximum=6
    )
    with store.mutate(actor) as conn:
        pool = _pool_row(store, pool_code)
        species_code = validate_code(species_code, "species code")
        species = store.one("SELECT * FROM species WHERE code = ?", (species_code,))
        if species is None:
            raise NotFoundError(
                f"species {species_code} does not exist", code="species_not_found"
            )
        if species["temperament"] in UNHANDLEABLE:
            raise ValidationError(
                f"{species_code} is {species['temperament']}; it does not"
                " belong under visitors' hands",
                code="species_unhandleable",
            )
        if conn.execute(
            "SELECT pool_code FROM touch_pool_species"
            " WHERE pool_code = ? AND species_code = ?",
            (pool["code"], species_code),
        ).fetchone():
            raise ConflictError(
                f"{species_code} already lives in {pool['code']}",
                code="species_stocked",
            )
        conn.execute(
            "INSERT INTO touch_pool_species (pool_code, species_code,"
            " max_handling_minutes_per_day, rest_days_per_week,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                pool["code"],
                species_code,
                max_handling_minutes_per_day,
                rest_days_per_week,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "touch_pool_stocked",
            "touch_pool",
            str(pool["code"]),
            f"{species_code} stocked, cap"
            f" {max_handling_minutes_per_day} min/day,"
            f" {rest_days_per_week} rest days/week",
        )
    return get_pool(store, pool_code)


def unstock_species(
    store: Store, actor: str, *, pool_code: str, species_code: str
) -> Row:
    with store.mutate(actor) as conn:
        pool = _pool_row(store, pool_code)
        species_code = validate_code(species_code, "species code")
        if conn.execute(
            "SELECT id FROM touch_sessions WHERE pool_code = ?"
            " AND status IN ('scheduled', 'open')",
            (pool["code"],),
        ).fetchone():
            raise ConflictError(
                f"touch pool {pool['code']} has sessions booked;"
                " unstock between bookings",
                code="sessions_booked",
            )
        cursor = conn.execute(
            "DELETE FROM touch_pool_species"
            " WHERE pool_code = ? AND species_code = ?",
            (pool["code"], species_code),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"{species_code} does not live in {pool['code']}",
                code="species_not_stocked",
            )
        store.audit(
            conn,
            actor,
            "touch_pool_unstocked",
            "touch_pool",
            str(pool["code"]),
            f"{species_code} removed",
        )
    return get_pool(store, pool_code)


# -- sessions ---------------------------------------------------------------


def _handled_minutes(store: Store, pool_code: str, day: str) -> int:
    """Session minutes already booked on ``day`` for the pool."""
    total = store.scalar(
        "SELECT COALESCE(SUM(planned_end_minutes - start_minutes), 0)"
        " FROM touch_sessions WHERE pool_code = ? AND session_on = ?"
        " AND status IN ('scheduled', 'open', 'closed')",
        (pool_code, day),
    )
    return int(total or 0)


def _handled_days(store: Store, pool_code: str, day: str) -> int:
    """Distinct handled days in the seven days ending on ``day``."""
    count = store.scalar(
        "SELECT COUNT(DISTINCT session_on) FROM touch_sessions"
        " WHERE pool_code = ? AND session_on BETWEEN ? AND ?"
        " AND status IN ('scheduled', 'open', 'closed')",
        (pool_code, add_days(day, -6), day),
    )
    return int(count or 0)


def schedule_session(
    store: Store,
    actor: str,
    *,
    pool_code: str,
    session_on: str | None = None,
    start_at: str = "10:00",
    duration_minutes: int = 30,
    visitor_count: int,
    staff_count: int,
    notes: str = "",
) -> Row:
    day = date_or_today(session_on, "session_on")
    start = parse_time_minutes(start_at, "start_at")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=5, maximum=240
    )
    visitor_count = validate_int(visitor_count, "visitor_count", minimum=1)
    staff_count = validate_int(staff_count, "staff_count", minimum=1)
    notes = optional_text(notes, "notes")
    end = start + duration_minutes
    if end > 1439:
        raise ValidationError(
            "session would run past midnight", code="session_too_late"
        )
    with store.mutate(actor) as conn:
        pool = _pool_row(store, pool_code)
        if pool["status"] != "open":
            raise ConflictError(
                f"touch pool {pool['code']} is {pool['status']}",
                code="pool_not_open",
            )
        if visitor_count > int(pool["capacity"]):
            raise ValidationError(
                f"{visitor_count} visitors exceed pool capacity" f" {pool['capacity']}",
                code="over_capacity",
            )
        if duration_minutes > int(pool["max_session_minutes"]):
            raise ValidationError(
                f"session of {duration_minutes} minutes exceeds the"
                f" pool maximum {pool['max_session_minutes']}",
                code="session_too_long",
            )
        needed = staff_required(visitor_count)
        if staff_count < needed:
            raise ValidationError(
                f"{visitor_count} visitors need {needed} staff at"
                f" 1:{VISITORS_PER_STAFF}; got {staff_count}",
                code="understaffed",
            )
        stocked = _decorate_pool(store, pool)["species"]
        if not stocked:
            raise ConflictError(
                f"touch pool {pool['code']} has no species stocked",
                code="pool_unstocked",
            )
        buffer = int(pool["rest_minutes_between"])
        clash = conn.execute(
            "SELECT id, start_minutes, planned_end_minutes"
            " FROM touch_sessions WHERE pool_code = ? AND session_on = ?"
            " AND status IN ('scheduled', 'open')"
            " AND start_minutes < ? AND planned_end_minutes > ?",
            (pool["code"], day, end + buffer, start - buffer),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"session overlaps session {clash[0]}"
                f" ({format_minutes(int(clash[1]))}-"
                f"{format_minutes(int(clash[2]))}) including the"
                f" {buffer}-minute rest buffer",
                code="session_overlap",
            )
        handled = _handled_minutes(store, str(pool["code"]), day)
        handled_days = _handled_days(store, str(pool["code"]), day)
        already_today = handled > 0
        for species in stocked:
            cap = int(species["max_handling_minutes_per_day"])
            if handled + duration_minutes > cap:
                raise ConflictError(
                    f"{species['species_code']} would be handled"
                    f" {handled + duration_minutes} minutes on {day},"
                    f" over its {cap}-minute daily cap",
                    code="handling_cap",
                )
            rest_days = int(species["rest_days_per_week"])
            projected = handled_days + (0 if already_today else 1)
            if projected > 7 - rest_days:
                raise ConflictError(
                    f"{species['species_code']} needs {rest_days} rest"
                    f" days a week; {day} would be handled day"
                    f" {projected} of seven",
                    code="rest_days",
                )
        cursor = conn.execute(
            "INSERT INTO touch_sessions (pool_code, session_on,"
            " start_minutes, planned_end_minutes, visitor_count,"
            " staff_count, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?)",
            (
                pool["code"],
                day,
                start,
                end,
                visitor_count,
                staff_count,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        session_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "touch_session_scheduled",
            "touch_session",
            str(session_id),
            f"{pool['code']} {day} {format_minutes(start)}"
            f"-{format_minutes(end)}, {visitor_count} visitors,"
            f" {staff_count} staff",
        )
    return get_session(store, session_id)


def _session_row(store: Store, session_id: int) -> Row:
    session_id = validate_int(session_id, "session_id", minimum=1)
    row = store.one("SELECT * FROM touch_sessions WHERE id = ?", (session_id,))
    if row is None:
        raise NotFoundError(
            f"touch session {session_id} does not exist", code="session_not_found"
        )
    return row


def _decorate_session(store: Store, row: Row) -> Row:
    row = dict(row)
    row["start_at"] = format_minutes(int(row["start_minutes"]))
    row["planned_end_at"] = format_minutes(int(row["planned_end_minutes"]))
    row["duration_minutes"] = int(row["planned_end_minutes"]) - int(
        row["start_minutes"]
    )
    if row["actual_end_minutes"] is not None:
        row["actual_end_at"] = format_minutes(int(row["actual_end_minutes"]))
        row["overran_minutes"] = max(
            0, int(row["actual_end_minutes"]) - int(row["planned_end_minutes"])
        )
    incidents = store.all(
        "SELECT * FROM touch_incidents WHERE session_id = ? ORDER BY id",
        (row["id"],),
    )
    row["incidents"] = incidents
    row["incident_count"] = len(incidents)
    row["open_incidents"] = sum(1 for i in incidents if i["status"] == "open")
    return row


def get_session(store: Store, session_id: int) -> Row:
    return _decorate_session(store, _session_row(store, session_id))


def list_sessions(
    store: Store,
    *,
    pool_code: str | None = None,
    status: str | None = None,
    on: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if pool_code is not None:
        clauses.append("pool_code = ?")
        params.append(validate_code(pool_code, "pool code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SESSION_STATUSES, "status"))
    if on is not None:
        clauses.append("session_on = ?")
        params.append(date_or_today(on, "on"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM touch_sessions{where}"  # noqa: S608
        " ORDER BY session_on, start_minutes, id",
        tuple(params),
    )
    return [_decorate_session(store, row) for row in rows]


def open_session(
    store: Store,
    actor: str,
    session_id: int,
    *,
    handwash_attested_by: str,
    water_checked_at: str,
    water_temp_c: float,
) -> Row:
    handwash_attested_by = validate_text(
        handwash_attested_by, "handwash_attested_by", max_len=100
    )
    checked_minutes = parse_time_minutes(water_checked_at, "water_checked_at")
    water_temp_c = validate_float(water_temp_c, "water_temp_c", minimum=-5, maximum=45)
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "scheduled":
            raise ConflictError(
                f"session {session_id} is {session['status']}, not scheduled",
                code="session_not_scheduled",
            )
        pool = _decorate_pool(store, _pool_row(store, str(session["pool_code"])))
        if pool["status"] != "open":
            raise ConflictError(
                f"touch pool {pool['code']} is {pool['status']}",
                code="pool_not_open",
            )
        start = int(session["start_minutes"])
        age = start - checked_minutes
        if age < 0 or age > WATER_CHECK_FRESH_MINUTES:
            raise ValidationError(
                f"water check at {water_checked_at} is not within"
                f" {WATER_CHECK_FRESH_MINUTES} minutes before the"
                f" {format_minutes(start)} start",
                code="water_check_stale",
            )
        band = pool["temp_band_c"]
        if band is not None and not band[0] <= water_temp_c <= band[1]:
            raise ValidationError(
                f"water at {water_temp_c}C is outside the stocked"
                f" species band {band[0]}-{band[1]}C",
                code="water_out_of_band",
            )
        conn.execute(
            "UPDATE touch_sessions SET status = 'open',"
            " handwash_attested_by = ?, water_checked_minutes = ?,"
            " water_temp_c = ?, updated_at = ? WHERE id = ?",
            (
                handwash_attested_by,
                checked_minutes,
                water_temp_c,
                now_iso(),
                session_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "touch_session_opened",
            "touch_session",
            str(session_id),
            f"handwash attested by {handwash_attested_by},"
            f" water {water_temp_c}C at {water_checked_at}",
        )
    return get_session(store, session_id)


def close_session(store: Store, actor: str, session_id: int, *, ended_at: str) -> Row:
    ended_minutes = parse_time_minutes(ended_at, "ended_at")
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "open":
            raise ConflictError(
                f"session {session_id} is {session['status']}, not open",
                code="session_not_open",
            )
        if ended_minutes <= int(session["start_minutes"]):
            raise ValidationError(
                "session cannot end at or before its start", code="date_order"
            )
        conn.execute(
            "UPDATE touch_sessions SET status = 'closed',"
            " actual_end_minutes = ?, updated_at = ? WHERE id = ?",
            (ended_minutes, now_iso(), session_id),
        )
        overran = max(0, ended_minutes - int(session["planned_end_minutes"]))
        store.audit(
            conn,
            actor,
            "touch_session_closed",
            "touch_session",
            str(session_id),
            f"ended {ended_at}" + (f", overran {overran} minutes" if overran else ""),
        )
    return get_session(store, session_id)


def cancel_session(store: Store, actor: str, session_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=200)
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "scheduled":
            raise ConflictError(
                f"session {session_id} is {session['status']};"
                " only a scheduled session cancels",
                code="session_not_scheduled",
            )
        conn.execute(
            "UPDATE touch_sessions SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "touch_session_cancelled",
            "touch_session",
            str(session_id),
            reason,
        )
    return get_session(store, session_id)


# -- incidents ---------------------------------------------------------------


def log_incident(
    store: Store,
    actor: str,
    session_id: int,
    *,
    kind: str,
    severity: str,
    description: str,
    first_aid_by: str,
    reported_at: str | None = None,
    follow_up: bool = False,
) -> Row:
    kind = validate_choice(kind, INCIDENT_KINDS, "kind")
    severity = validate_choice(severity, INCIDENT_SEVERITIES, "severity")
    description = validate_text(description, "description", max_len=300)
    first_aid_by = validate_text(first_aid_by, "first_aid_by", max_len=100)
    reported_minutes = (
        parse_time_minutes(reported_at, "reported_at") if reported_at else None
    )
    if severity == "serious":
        follow_up = True
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] not in ("open", "closed"):
            raise ConflictError(
                f"session {session_id} is {session['status']};"
                " incidents belong to a session that ran",
                code="session_not_run",
            )
        cursor = conn.execute(
            "INSERT INTO touch_incidents (session_id, kind, severity,"
            " description, first_aid_by, reported_on, reported_minutes,"
            " follow_up_required, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                session_id,
                kind,
                severity,
                description,
                first_aid_by,
                session["session_on"],
                reported_minutes,
                int(follow_up),
                now_iso(),
                now_iso(),
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "touch_incident_logged",
            "touch_incident",
            str(incident_id),
            f"{severity} {kind} in session {session_id},"
            f" first aid by {first_aid_by}",
        )
    return get_incident(store, incident_id)


def get_incident(store: Store, incident_id: int) -> Row:
    incident_id = validate_int(incident_id, "incident_id", minimum=1)
    row = store.one("SELECT * FROM touch_incidents WHERE id = ?", (incident_id,))
    if row is None:
        raise NotFoundError(
            f"touch incident {incident_id} does not exist",
            code="incident_not_found",
        )
    return dict(row)


def list_incidents(
    store: Store, *, status: str | None = None, severity: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, INCIDENT_STATUSES, "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, INCIDENT_SEVERITIES, "severity"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM touch_incidents{where} ORDER BY id",  # noqa: S608
        tuple(params),
    )


def resolve_incident(
    store: Store,
    actor: str,
    incident_id: int,
    *,
    resolved_by: str,
    resolved_on: str | None = None,
    resolution: str = "",
) -> Row:
    resolved_by = validate_text(resolved_by, "resolved_by", max_len=100)
    day = date_or_today(resolved_on, "resolved_on")
    resolution = optional_text(resolution, "resolution")
    with store.mutate(actor) as conn:
        incident = get_incident(store, incident_id)
        if incident["status"] != "open":
            raise ConflictError(
                f"incident {incident_id} is already resolved",
                code="incident_resolved",
            )
        if day < str(incident["reported_on"]):
            raise ValidationError(
                "incident cannot resolve before it was reported",
                code="date_order",
            )
        if (
            incident["severity"] == "serious"
            and resolved_by.lower() == str(incident["first_aid_by"]).lower()
        ):
            raise ValidationError(
                "a serious incident is followed up by someone other"
                " than the first-aider",
                code="same_person",
            )
        conn.execute(
            "UPDATE touch_incidents SET status = 'resolved',"
            " resolved_by = ?, resolved_on = ?, resolution = ?,"
            " updated_at = ? WHERE id = ?",
            (resolved_by, day, resolution, now_iso(), incident_id),
        )
        store.audit(
            conn,
            actor,
            "touch_incident_resolved",
            "touch_incident",
            str(incident_id),
            f"resolved by {resolved_by} on {day}",
        )
    return get_incident(store, incident_id)


# -- due and report ----------------------------------------------------------


def touchpool_due(
    store: Store, *, as_of: str | None = None, at: str | None = None
) -> Row:
    day = date_or_today(as_of, "as_of")
    now_minutes = parse_time_minutes(at, "at") if at else 1439
    unopened = [
        _decorate_session(store, row)
        for row in store.all(
            "SELECT * FROM touch_sessions WHERE status = 'scheduled'"
            " AND (session_on < ? OR (session_on = ?"
            " AND start_minutes < ?))"
            " ORDER BY session_on, start_minutes",
            (day, day, now_minutes),
        )
    ]
    still_open = [
        _decorate_session(store, row)
        for row in store.all(
            "SELECT * FROM touch_sessions WHERE status = 'open'"
            " AND session_on <= ? ORDER BY session_on, start_minutes",
            (day,),
        )
    ]
    overdue_follow_ups = []
    for row in store.all(
        "SELECT * FROM touch_incidents WHERE status = 'open'"
        " AND follow_up_required = 1 ORDER BY reported_on, id"
    ):
        age = days_between(str(row["reported_on"]), day)
        if age > FOLLOW_UP_DAYS:
            entry = dict(row)
            entry["days_open"] = age
            overdue_follow_ups.append(entry)
    pools_down = [
        _decorate_pool(store, row)
        for row in store.all(
            "SELECT * FROM touch_pools WHERE status != 'open' ORDER BY code"
        )
    ]
    return {
        "as_of": day,
        "unopened_sessions": unopened,
        "still_open_sessions": still_open,
        "overdue_follow_ups": overdue_follow_ups,
        "pools_not_open": pools_down,
        "due_count": len(unopened)
        + len(still_open)
        + len(overdue_follow_ups)
        + len(pools_down),
    }


def touchpool_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    pools = list_pools(store)
    sessions = store.all(
        "SELECT * FROM touch_sessions WHERE session_on <= ?"
        " AND status IN ('open', 'closed')",
        (day,),
    )
    visitors = sum(int(s["visitor_count"]) for s in sessions)
    handled = sum(
        int(s["planned_end_minutes"]) - int(s["start_minutes"]) for s in sessions
    )
    overruns = [
        s
        for s in sessions
        if s["actual_end_minutes"] is not None
        and int(s["actual_end_minutes"]) > int(s["planned_end_minutes"])
    ]
    incidents = store.all("SELECT * FROM touch_incidents")
    by_severity = {
        severity: sum(1 for i in incidents if i["severity"] == severity)
        for severity in INCIDENT_SEVERITIES
    }
    by_kind = {
        kind: sum(1 for i in incidents if i["kind"] == kind) for kind in INCIDENT_KINDS
    }
    capacity_minutes = sum(
        int(p["capacity"]) * handled for p in pools if p["status"] == "open"
    )
    return {
        "as_of": day,
        "pools": len(pools),
        "pools_open": sum(1 for p in pools if p["status"] == "open"),
        "sessions_run": len(sessions),
        "visitors_handled": visitors,
        "handling_minutes": handled,
        "sessions_overran": len(overruns),
        "overrun_percent": percent(len(overruns), len(sessions)),
        "incidents": len(incidents),
        "incidents_by_severity": by_severity,
        "incidents_by_kind": by_kind,
        "incidents_open": sum(1 for i in incidents if i["status"] == "open"),
        "incident_rate_per_100_visitors": (
            round(100.0 * len(incidents) / visitors, 2) if visitors else 0.0
        ),
        "capacity_minutes_offered": capacity_minutes,
    }
