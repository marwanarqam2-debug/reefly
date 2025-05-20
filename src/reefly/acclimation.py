"""Drip acclimation sessions for arrivals and internal moves.

Quarantine decides *whether* an animal may join a tank; nothing
decided *how fast* its water may become tank water. Keepers ran drip
lines from memory, and the classic losses -- a salinity swing taken
in twenty minutes, a bag floated and emptied -- left no record.
This module makes the transition a computed, witnessed session:

* A plan is derived, not guessed. From the measured source water
  (the bag or transport vessel) and the destination tank's latest
  water test (or explicit targets), the required duration is the
  slowest of three rate limits -- salinity ppt/hour, temperature
  C/hour, pH/hour -- set by the animal's sensitivity class. The
  drip rate follows from the container volume and the exchange
  multiple: enough tank water must pass through that the source
  water is genuinely displaced, not merely diluted once.
* A session runs planned -> running -> completed/aborted, one open
  session per specimen. Readings taken during the session are
  judged against the linear path the plan implies; a reading far
  ahead of schedule means the drip is too fast and is flagged while
  there is still time to slow it.
* Completion is gated twice: enough of the planned duration must
  have elapsed, and a final reading must sit within tolerance of
  the destination on every parameter. Extending a session is
  allowed with a reason; shortening the plan after the fact is not
  a thing the schema can express.
* The destination must be a live tank (active or quarantine) whose
  salinity class suits the species, and a very large salinity gap
  refuses the standard sensitivity class outright -- that animal
  needs the slow protocol or a staged move through brackish water.
"""

from __future__ import annotations

import math

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.species import get_species
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    date_or_today,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_float,
    validate_int,
    validate_text,
)

SENSITIVITIES = ("standard", "sensitive", "fragile")
#: (salinity ppt/hour, temperature C/hour, pH/hour) ceilings.
RATE_LIMITS: dict[str, tuple[float, float, float]] = {
    "standard": (2.0, 1.5, 0.3),
    "sensitive": (1.0, 1.0, 0.2),
    "fragile": (0.5, 0.5, 0.1),
}
STATUSES = ("planned", "running", "completed", "aborted")
OPEN_STATUSES = ("planned", "running")
MIN_MINUTES = 30
MAX_MINUTES = 24 * 60
#: A salinity gap beyond this refuses the standard protocol.
LARGE_GAP_PPT = 8.0
#: Final-reading tolerances against the destination.
TOLERANCES = {"salinity_ppt": 0.5, "temperature_c": 0.5, "ph": 0.1}
#: How far ahead of the planned path a reading may run, as a
#: fraction of the total change, before it is flagged too fast.
PACE_TOLERANCE = 0.25
DEFAULT_EXCHANGE = 3.0


def plan_duration(
    *,
    sensitivity: str,
    source_salinity: float,
    target_salinity: float,
    source_temperature: float,
    target_temperature: float,
    source_ph: float,
    target_ph: float,
) -> Row:
    """Pure plan maths: duration and the parameter that drives it."""
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    sal_rate, temp_rate, ph_rate = RATE_LIMITS[sensitivity]
    needs = {
        "salinity": abs(target_salinity - source_salinity) / sal_rate * 60,
        "temperature": abs(target_temperature - source_temperature) / temp_rate * 60,
        "ph": abs(target_ph - source_ph) / ph_rate * 60,
    }
    driver = max(needs, key=lambda k: needs[k])
    minutes = int(math.ceil(max(MIN_MINUTES, needs[driver]) / 5.0) * 5)
    if minutes > MAX_MINUTES:
        raise ValidationError(
            f"this transition needs {minutes} minutes at the"
            f" {sensitivity} rate limits, beyond the {MAX_MINUTES}"
            " minute session ceiling; stage the move through"
            " intermediate water instead",
            code="transition_too_long",
        )
    return {
        "sensitivity": sensitivity,
        "required_minutes": minutes,
        "driving_parameter": driver,
        "salinity_delta_ppt": round(target_salinity - source_salinity, 3),
        "temperature_delta_c": round(target_temperature - source_temperature, 3),
        "ph_delta": round(target_ph - source_ph, 3),
    }


def _session_row(store: Store, session_id: int) -> Row:
    session_id = validate_int(session_id, "session_id", minimum=1)
    row = store.one(
        "SELECT s.*, sp.species_code FROM acclimation_sessions s"
        " JOIN specimens sp ON sp.code = s.specimen_code"
        " WHERE s.id = ?",
        (session_id,),
    )
    if row is None:
        raise NotFoundError(
            f"acclimation session {session_id} does not exist",
            code="session_not_found",
        )
    return row


def _decorate(store: Store, row: Row) -> Row:
    readings = (
        store.one(
            "SELECT COUNT(*) AS readings,"
            " COALESCE(SUM(flagged), 0) AS flagged_readings,"
            " MAX(elapsed_minutes) AS last_elapsed"
            " FROM acclimation_readings WHERE session_id = ?",
            (row["id"],),
        )
        or {}
    )
    row["readings"] = int(readings.get("readings") or 0)
    row["flagged_readings"] = int(readings.get("flagged_readings") or 0)
    row["last_elapsed_minutes"] = readings.get("last_elapsed")
    planned = int(row["required_minutes"]) + int(row["extension_minutes"])
    row["planned_minutes"] = planned
    if row["status"] == "running" and readings.get("last_elapsed") is not None:
        row["progress_percent"] = percent(float(readings["last_elapsed"]), planned)
    else:
        row["progress_percent"] = None
    return row


def get_session(store: Store, session_id: int) -> Row:
    return _decorate(store, _session_row(store, session_id))


def _destination_targets(
    store: Store,
    tank: Row,
    *,
    target_salinity: float | None,
    target_temperature: float | None,
    target_ph: float | None,
) -> tuple[float, float, float]:
    latest = store.one(
        "SELECT salinity_ppt, temperature_c, ph FROM water_tests"
        " WHERE tank_code = ? AND salinity_ppt IS NOT NULL"
        " AND temperature_c IS NOT NULL AND ph IS NOT NULL"
        " ORDER BY tested_at DESC, id DESC LIMIT 1",
        (tank["code"],),
    )
    resolved: list[float] = []
    for name, explicit, column in (
        ("target_salinity", target_salinity, "salinity_ppt"),
        ("target_temperature", target_temperature, "temperature_c"),
        ("target_ph", target_ph, "ph"),
    ):
        if explicit is not None:
            resolved.append(float(explicit))
        elif latest is not None:
            resolved.append(float(latest[column]))
        else:
            raise ValidationError(
                f"no {name} given and tank {tank['code']} has no"
                " complete water test to take it from; test the"
                " tank or pass the target explicitly",
                code="target_unknown",
            )
    return resolved[0], resolved[1], resolved[2]


def plan_session(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    tank_code: str,
    source_salinity: float,
    source_temperature: float,
    source_ph: float,
    container_litres: float,
    sensitivity: str = "standard",
    exchange_multiple: float = DEFAULT_EXCHANGE,
    target_salinity: float | None = None,
    target_temperature: float | None = None,
    target_ph: float | None = None,
    planned_on: str | None = None,
    notes: str = "",
) -> Row:
    source_salinity = validate_float(
        source_salinity, "source_salinity", minimum=0, maximum=60
    )
    source_temperature = validate_float(
        source_temperature, "source_temperature", minimum=-2, maximum=40
    )
    source_ph = validate_float(source_ph, "source_ph", minimum=0, maximum=14)
    container_litres = validate_float(
        container_litres, "container_litres", minimum=0.1, maximum=10_000
    )
    exchange_multiple = validate_float(
        exchange_multiple, "exchange_multiple", minimum=1, maximum=10
    )
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    day = date_or_today(planned_on, "planned_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " only a live animal in the building acclimates",
                code="specimen_not_present",
            )
        tank = get_tank(store, tank_code)
        if tank["status"] not in ("active", "quarantine"):
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']}; acclimation"
                " targets a live tank",
                code="tank_not_live",
            )
        species = get_species(store, str(specimen["species_code"]))
        if species["salinity_class"] != tank["salinity_class"]:
            raise ConflictError(
                f"{species['code']} is a {species['salinity_class']}"
                f" species and tank {tank['code']} is"
                f" {tank['salinity_class']}; no drip rate fixes that",
                code="salinity_class_mismatch",
            )
        open_session = conn.execute(
            "SELECT id FROM acclimation_sessions"
            " WHERE specimen_code = ? AND status IN ('planned', 'running')",
            (specimen["code"],),
        ).fetchone()
        if open_session:
            raise ConflictError(
                f"specimen {specimen['code']} already has open"
                f" acclimation session {open_session[0]}",
                code="session_already_open",
            )
        t_sal, t_temp, t_ph = _destination_targets(
            store,
            tank,
            target_salinity=target_salinity,
            target_temperature=target_temperature,
            target_ph=target_ph,
        )
        gap = abs(t_sal - source_salinity)
        if gap > LARGE_GAP_PPT and sensitivity == "standard":
            raise ValidationError(
                f"a {gap:.1f} ppt salinity gap refuses the standard"
                " protocol; use sensitive or fragile, or stage the"
                " move through intermediate water",
                code="gap_too_large_for_standard",
            )
        plan = plan_duration(
            sensitivity=sensitivity,
            source_salinity=source_salinity,
            target_salinity=t_sal,
            source_temperature=source_temperature,
            target_temperature=t_temp,
            source_ph=source_ph,
            target_ph=t_ph,
        )
        drip_ml_min = round(
            container_litres * exchange_multiple * 1000 / int(plan["required_minutes"]),
            2,
        )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO acclimation_sessions (specimen_code,"
            " tank_code, sensitivity, status, planned_on,"
            " source_salinity_ppt, source_temperature_c, source_ph,"
            " target_salinity_ppt, target_temperature_c, target_ph,"
            " container_litres, exchange_multiple, required_minutes,"
            " driving_parameter, drip_ml_per_min, planned_by, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                tank["code"],
                sensitivity,
                day,
                source_salinity,
                source_temperature,
                source_ph,
                t_sal,
                t_temp,
                t_ph,
                container_litres,
                exchange_multiple,
                plan["required_minutes"],
                plan["driving_parameter"],
                drip_ml_min,
                actor,
                notes,
                stamp,
                stamp,
            ),
        )
        session_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "acclimation_plan",
            "acclimation_session",
            str(session_id),
            f"{specimen['code']} into {tank['code']}:"
            f" {plan['required_minutes']} min"
            f" ({plan['driving_parameter']}-driven),"
            f" drip {drip_ml_min} ml/min",
        )
    return get_session(store, session_id)


def list_sessions(
    store: Store,
    *,
    status: str | None = None,
    specimen_code: str | None = None,
    tank_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if specimen_code is not None:
        clauses.append("s.specimen_code = ?")
        params.append(str(get_specimen(store, specimen_code)["code"]))
    if tank_code is not None:
        clauses.append("s.tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    sql = (
        "SELECT s.*, sp.species_code FROM acclimation_sessions s"
        " JOIN specimens sp ON sp.code = s.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.id DESC"
    return [_decorate(store, row) for row in store.all(sql, tuple(params))]


def start_session(
    store: Store, actor: str, session_id: int, *, on: str | None = None
) -> Row:
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "a session cannot start in the future", code="start_in_future"
        )
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "planned":
            raise ConflictError(
                f"session {session_id} is {session['status']}; only a"
                " planned session starts",
                code="session_not_planned",
            )
        specimen = get_specimen(store, str(session["specimen_code"]))
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']}"
                " since planning; abort the session instead",
                code="specimen_not_present",
            )
        tank = get_tank(store, str(session["tank_code"]))
        if tank["status"] not in ("active", "quarantine"):
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']} since"
                " planning; abort and replan",
                code="tank_not_live",
            )
        conn.execute(
            "UPDATE acclimation_sessions SET status = 'running',"
            " started_on = ?, started_by = ?, updated_at = ?"
            " WHERE id = ?",
            (day, actor, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "acclimation_start",
            "acclimation_session",
            str(session_id),
            f"{session['specimen_code']} into {session['tank_code']}",
        )
    return get_session(store, session_id)


def _expected(session: Row, elapsed: int) -> dict[str, float]:
    planned = int(session["required_minutes"]) + int(session["extension_minutes"])
    fraction = min(1.0, elapsed / planned) if planned else 1.0
    expected: dict[str, float] = {}
    for key, source, target in (
        ("salinity_ppt", "source_salinity_ppt", "target_salinity_ppt"),
        ("temperature_c", "source_temperature_c", "target_temperature_c"),
        ("ph", "source_ph", "target_ph"),
    ):
        expected[key] = float(session[source]) + fraction * (
            float(session[target]) - float(session[source])
        )
    return expected


def record_reading(
    store: Store,
    actor: str,
    session_id: int,
    *,
    elapsed_minutes: int,
    salinity: float | None = None,
    temperature: float | None = None,
    ph: float | None = None,
    notes: str = "",
) -> Row:
    elapsed_minutes = validate_int(
        elapsed_minutes, "elapsed_minutes", minimum=0, maximum=MAX_MINUTES * 2
    )
    if salinity is None and temperature is None and ph is None:
        raise ValidationError(
            "a reading needs at least one measurement",
            code="reading_empty",
        )
    if salinity is not None:
        salinity = validate_float(salinity, "salinity", minimum=0, maximum=60)
    if temperature is not None:
        temperature = validate_float(temperature, "temperature", minimum=-2, maximum=40)
    if ph is not None:
        ph = validate_float(ph, "ph", minimum=0, maximum=14)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "running":
            raise ConflictError(
                f"session {session_id} is {session['status']};"
                " readings belong to a running session",
                code="session_not_running",
            )
        last = store.scalar(
            "SELECT MAX(elapsed_minutes) FROM acclimation_readings"
            " WHERE session_id = ?",
            (session_id,),
        )
        if last is not None and elapsed_minutes < int(last):
            raise ValidationError(
                f"elapsed {elapsed_minutes} min is before the last"
                f" reading at {last} min; the clock does not run"
                " backwards",
                code="elapsed_before_last",
            )
        expected = _expected(session, elapsed_minutes)
        measured = {
            "salinity_ppt": salinity,
            "temperature_c": temperature,
            "ph": ph,
        }
        flags: list[str] = []
        for key, value in measured.items():
            if value is None:
                continue
            source = float(
                session[
                    {
                        "salinity_ppt": "source_salinity_ppt",
                        "temperature_c": "source_temperature_c",
                        "ph": "source_ph",
                    }[key]
                ]
            )
            target = float(
                session[
                    {
                        "salinity_ppt": "target_salinity_ppt",
                        "temperature_c": "target_temperature_c",
                        "ph": "target_ph",
                    }[key]
                ]
            )
            total = abs(target - source)
            if total == 0:
                continue
            ahead = abs(value - expected[key]) / total
            overshoot = (value - target) * (1 if target > source else -1)
            if overshoot > TOLERANCES[key]:
                flags.append(f"{key} overshot the destination")
            elif ahead > PACE_TOLERANCE and (
                (value - expected[key]) * (target - source) > 0
            ):
                flags.append(f"{key} ahead of the planned pace")
        cursor = conn.execute(
            "INSERT INTO acclimation_readings (session_id,"
            " elapsed_minutes, salinity_ppt, temperature_c, ph,"
            " flagged, flag_reason, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                elapsed_minutes,
                salinity,
                temperature,
                ph,
                1 if flags else 0,
                "; ".join(flags),
                actor,
                notes,
                now_iso(),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        if flags:
            store.audit(
                conn,
                actor,
                "acclimation_flag",
                "acclimation_session",
                str(session_id),
                f"reading at {elapsed_minutes} min: {'; '.join(flags)}",
            )
    row = (
        store.one("SELECT * FROM acclimation_readings WHERE id = ?", (reading_id,))
        or {}
    )
    row["flagged"] = bool(row["flagged"])
    row["expected"] = {k: round(v, 3) for k, v in expected.items()}
    return row


def list_readings(store: Store, session_id: int) -> list[Row]:
    session = _session_row(store, session_id)
    rows = store.all(
        "SELECT * FROM acclimation_readings WHERE session_id = ?"
        " ORDER BY elapsed_minutes, id",
        (session["id"],),
    )
    for row in rows:
        row["flagged"] = bool(row["flagged"])
        row["expected"] = {
            k: round(v, 3)
            for k, v in _expected(session, int(row["elapsed_minutes"])).items()
        }
    return rows


def extend_session(
    store: Store,
    actor: str,
    session_id: int,
    *,
    extra_minutes: int,
    reason: str,
) -> Row:
    extra_minutes = validate_int(
        extra_minutes, "extra_minutes", minimum=5, maximum=MAX_MINUTES
    )
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] not in OPEN_STATUSES:
            raise ConflictError(
                f"session {session_id} is {session['status']}; only"
                " an open session extends",
                code="session_not_open",
            )
        planned = (
            int(session["required_minutes"])
            + int(session["extension_minutes"])
            + extra_minutes
        )
        if planned > MAX_MINUTES:
            raise ValidationError(
                f"extending to {planned} minutes passes the"
                f" {MAX_MINUTES} minute ceiling; abort and stage"
                " the move instead",
                code="transition_too_long",
            )
        conn.execute(
            "UPDATE acclimation_sessions SET extension_minutes ="
            " extension_minutes + ?, extension_reason = ?,"
            " updated_at = ? WHERE id = ?",
            (extra_minutes, reason, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "acclimation_extend",
            "acclimation_session",
            str(session_id),
            f"+{extra_minutes} min: {reason}",
        )
    return get_session(store, session_id)


def complete_session(
    store: Store,
    actor: str,
    session_id: int,
    *,
    elapsed_minutes: int,
    final_salinity: float,
    final_temperature: float,
    final_ph: float,
    on: str | None = None,
    outcome: str = "",
) -> Row:
    elapsed_minutes = validate_int(
        elapsed_minutes, "elapsed_minutes", minimum=0, maximum=MAX_MINUTES * 2
    )
    final_salinity = validate_float(
        final_salinity, "final_salinity", minimum=0, maximum=60
    )
    final_temperature = validate_float(
        final_temperature, "final_temperature", minimum=-2, maximum=40
    )
    final_ph = validate_float(final_ph, "final_ph", minimum=0, maximum=14)
    day = date_or_today(on, "on")
    outcome = optional_text(outcome, "outcome", max_len=500)
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] != "running":
            raise ConflictError(
                f"session {session_id} is {session['status']}; only"
                " a running session completes",
                code="session_not_running",
            )
        planned = int(session["required_minutes"]) + int(session["extension_minutes"])
        if elapsed_minutes < planned:
            raise ConflictError(
                f"{elapsed_minutes} of {planned} planned minutes"
                " elapsed; the rate limits are the point of the"
                " session -- extend it or let it run",
                code="completed_too_early",
            )
        finals = {
            "salinity_ppt": (final_salinity, "target_salinity_ppt"),
            "temperature_c": (final_temperature, "target_temperature_c"),
            "ph": (final_ph, "target_ph"),
        }
        for key, (value, column) in finals.items():
            target = float(session[column])
            if abs(value - target) > TOLERANCES[key]:
                raise ConflictError(
                    f"final {key} {value} is not within"
                    f" {TOLERANCES[key]} of the destination {target};"
                    " keep dripping or extend the session",
                    code="final_out_of_tolerance",
                )
        conn.execute(
            "INSERT INTO acclimation_readings (session_id,"
            " elapsed_minutes, salinity_ppt, temperature_c, ph,"
            " flagged, flag_reason, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, 0, '', ?, 'final reading', ?)",
            (
                session_id,
                elapsed_minutes,
                final_salinity,
                final_temperature,
                final_ph,
                actor,
                now_iso(),
            ),
        )
        conn.execute(
            "UPDATE acclimation_sessions SET status = 'completed',"
            " completed_on = ?, completed_by = ?,"
            " actual_minutes = ?, outcome = ?, updated_at = ?"
            " WHERE id = ?",
            (day, actor, elapsed_minutes, outcome, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "acclimation_complete",
            "acclimation_session",
            str(session_id),
            f"{session['specimen_code']} into {session['tank_code']}"
            f" in {elapsed_minutes} min (planned {planned})",
        )
    return get_session(store, session_id)


def abort_session(store: Store, actor: str, session_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        session = _session_row(store, session_id)
        if session["status"] not in OPEN_STATUSES:
            raise ConflictError(
                f"session {session_id} is {session['status']}; only"
                " an open session aborts",
                code="session_not_open",
            )
        conn.execute(
            "UPDATE acclimation_sessions SET status = 'aborted',"
            " outcome = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), session_id),
        )
        store.audit(
            conn,
            actor,
            "acclimation_abort",
            "acclimation_session",
            str(session_id),
            f"{session['specimen_code']}: {reason}",
        )
    return get_session(store, session_id)


def acclimation_report(store: Store) -> Row:
    totals = (
        store.one(
            "SELECT COUNT(*) AS sessions,"
            " COALESCE(SUM(status = 'planned'), 0) AS planned,"
            " COALESCE(SUM(status = 'running'), 0) AS running,"
            " COALESCE(SUM(status = 'completed'), 0) AS completed,"
            " COALESCE(SUM(status = 'aborted'), 0) AS aborted,"
            " AVG(CASE WHEN status = 'completed'"
            "   THEN actual_minutes END) AS avg_actual_minutes,"
            " AVG(CASE WHEN status = 'completed'"
            "   THEN required_minutes + extension_minutes END)"
            "   AS avg_planned_minutes"
            " FROM acclimation_sessions"
        )
        or {}
    )
    flagged = store.scalar(
        "SELECT COUNT(*) FROM acclimation_readings WHERE flagged = 1"
    )
    readings = store.scalar("SELECT COUNT(*) FROM acclimation_readings")
    by_sensitivity = store.all(
        "SELECT sensitivity, COUNT(*) AS sessions,"
        " COALESCE(SUM(status = 'completed'), 0) AS completed,"
        " COALESCE(SUM(status = 'aborted'), 0) AS aborted"
        " FROM acclimation_sessions GROUP BY sensitivity"
        " ORDER BY sensitivity"
    )
    completed = int(totals.get("completed") or 0)
    aborted = int(totals.get("aborted") or 0)
    return {
        "sessions": int(totals.get("sessions") or 0),
        "planned": int(totals.get("planned") or 0),
        "running": int(totals.get("running") or 0),
        "completed": completed,
        "aborted": aborted,
        "abort_rate_percent": (
            percent(aborted, completed + aborted) if completed + aborted else None
        ),
        "avg_actual_minutes": (
            round(float(totals["avg_actual_minutes"]), 1)
            if totals.get("avg_actual_minutes") is not None
            else None
        ),
        "avg_planned_minutes": (
            round(float(totals["avg_planned_minutes"]), 1)
            if totals.get("avg_planned_minutes") is not None
            else None
        ),
        "readings": int(readings or 0),
        "flagged_readings": int(flagged or 0),
        "by_sensitivity": by_sensitivity,
    }
