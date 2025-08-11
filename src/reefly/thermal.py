"""Thermal stress and bleaching response: degree-heating accumulation.

A single hot afternoon rarely bleaches a reef tank; sustained heat
does. This module therefore tracks heat the way reef science does --
as an accumulation, not a spot reading:

* **A threshold per tank.** Each tank may carry one active thermal
  profile: the bleaching threshold (the daily-maximum temperature
  above which residents start accumulating stress) and a sensitivity
  class. When no threshold is given it is derived from the most
  heat-sensitive resident species' upper limit, falling back to the
  tank's own maximum, and the basis is recorded so the number can be
  defended later. Replacing a profile retires the old one; past
  observations keep pointing at the profile they were judged
  against.
* **Daily maxima accumulate degree-heating.** An observation records
  one day's maximum (and optionally minimum) temperature. The
  hotspot is how far the maximum sits above the threshold;
  degree-heating-weeks (DHW) is the hotspot summed over the trailing
  eighty-four days, divided by seven -- the NOAA accumulation window.
  Observations arrive in chronological order per tank, like a logger
  upload, so the accumulation and the event walk are forward-only.
* **Levels escalate, recovery must be earned.** Hotspot alone opens
  a *watch*; DHW crossing scaled bands raises *warning*, *alert*
  and *severe* (fragile collections cross at half the standard
  accumulation). An open event never downgrades on one cool day: it
  moves to *recovering* only after seven consecutive hotspot-free
  days, and a fresh hotspot during recovery relapses it. Closing
  needs recovery, a bleaching survey taken after the peak, and no
  planned response action left hanging.
* **Response actions carry gates.** Shade, lighting reduction,
  chiller boost, water change, feeding reduction, relocation and
  increased monitoring are planned against the event with
  kind-specific deadlines. Relocating sensitive animals requires a
  named destination tank that is actually cooler than the source
  threshold on its latest observation -- moving animals from hot
  water into hot water is not a rescue.
* **Bleaching surveys measure the damage.** A survey counts colonies
  surveyed, paled and bleached; percentages and a severity grade are
  computed, and the weighted bleached share feeds the report.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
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
#: Sensitivity scales the DHW bands: fragile stock stresses sooner.
DHW_SCALE: dict[str, float] = {
    "standard": 1.0,
    "sensitive": 0.75,
    "fragile": 0.5,
}
SOURCES = ("logger", "manual", "water-test")
#: Trailing accumulation window, days (the NOAA twelve weeks).
WINDOW_DAYS = 84
#: Consecutive hotspot-free days before an event is recovering.
RECOVERY_DAYS = 7
#: Occupied tanks with a profile should report a daily maximum.
OBSERVATION_STALE_DAYS = 2
ACTION_KINDS = (
    "shade",
    "lighting-reduction",
    "chiller-boost",
    "water-change",
    "feeding-reduction",
    "relocate-sensitive",
    "increased-monitoring",
)
#: Days from planning to due, per response kind.
ACTION_DUE_DAYS: dict[str, int] = {
    "increased-monitoring": 1,
    "shade": 2,
    "lighting-reduction": 2,
    "chiller-boost": 2,
    "feeding-reduction": 3,
    "water-change": 5,
    "relocate-sensitive": 7,
}
LEVELS = ("none", "watch", "warning", "alert", "severe")
_RANK = {level: rank for rank, level in enumerate(LEVELS)}


def level_for(hotspot_c: float, dhw: float, sensitivity: str) -> str:
    """Stress level from today's hotspot and accumulated DHW."""
    scale = DHW_SCALE[sensitivity]
    if dhw >= 8.0 * scale:
        return "severe"
    if dhw >= 4.0 * scale:
        return "alert"
    if dhw >= 1.0 * scale:
        return "warning"
    if hotspot_c > 0:
        return "watch"
    return "none"


def _profile_row(store: Store, profile_id: int) -> Row:
    row = store.one("SELECT * FROM thermal_profiles WHERE id = ?", (profile_id,))
    if row is None:
        raise NotFoundError(
            f"thermal profile {profile_id} does not exist",
            code="profile_not_found",
        )
    return row


def active_profile(store: Store, tank_code: str) -> Row | None:
    tank = get_tank(store, tank_code)
    return store.one(
        "SELECT * FROM thermal_profiles WHERE tank_code = ?" " AND status = 'active'",
        (tank["code"],),
    )


def set_profile(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    threshold_c: float | None = None,
    sensitivity: str = "standard",
    replace: bool = False,
    notes: str = "",
) -> Row:
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        if threshold_c is None:
            resident = conn.execute(
                "SELECT MIN(s.temp_max_c) FROM specimens sp"
                " JOIN species s ON s.code = sp.species_code"
                " WHERE sp.tank_code = ?"
                " AND sp.status IN ('resident', 'quarantine')",
                (tank["code"],),
            ).fetchone()
            if resident and resident[0] is not None:
                threshold = float(resident[0]) + 1.0
                basis = "derived-species"
            else:
                threshold = float(tank["temp_max_c"]) + 1.0
                basis = "derived-tank"
        else:
            threshold = validate_float(
                threshold_c, "threshold_c", minimum=-2, maximum=45
            )
            basis = "explicit"
        low = float(tank["temp_min_c"])
        high = float(tank["temp_max_c"]) + 3.0
        if not low <= threshold <= high:
            raise ValidationError(
                f"a threshold for {tank['code']} must sit between its"
                f" minimum {low:g} C and three degrees over its maximum"
                f" {high:g} C; {threshold:g} C would either alarm"
                " permanently or never",
                code="threshold_out_of_band",
            )
        existing = conn.execute(
            "SELECT id FROM thermal_profiles WHERE tank_code = ?"
            " AND status = 'active'",
            (tank["code"],),
        ).fetchone()
        if existing and not replace:
            raise ConflictError(
                f"{tank['code']} already has active thermal profile"
                f" {existing[0]}; pass replace to retire it",
                code="profile_already_active",
            )
        if existing:
            conn.execute(
                "UPDATE thermal_profiles SET status = 'retired',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), existing[0]),
            )
        cursor = conn.execute(
            "INSERT INTO thermal_profiles (tank_code, threshold_c,"
            " threshold_basis, sensitivity, status, set_by, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                tank["code"],
                round(threshold, 2),
                basis,
                sensitivity,
                actor,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        profile_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "thermal_profile_set",
            "thermal_profile",
            str(profile_id),
            f"{tank['code']} threshold {threshold:g} C ({basis}),"
            f" sensitivity {sensitivity}",
        )
    return _profile_row(store, profile_id)


def list_profiles(
    store: Store, *, tank_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM thermal_profiles"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tank_code, id"
    return store.all(sql, tuple(params))


def _dhw(store: Store, tank_code: str, as_of: str) -> float:
    """Degree-heating-weeks over the trailing window ending ``as_of``."""
    row = store.one(
        "SELECT COALESCE(SUM(hotspot_c), 0) AS total"
        " FROM thermal_observations WHERE tank_code = ?"
        " AND observed_on > ? AND observed_on <= ?",
        (tank_code, add_days(as_of, -WINDOW_DAYS), as_of),
    )
    return round(float(row["total"] if row else 0) / 7.0, 3)


def _open_event(store: Store, tank_code: str) -> Row | None:
    return store.one(
        "SELECT * FROM thermal_events WHERE tank_code = ?"
        " AND status != 'closed' ORDER BY id DESC LIMIT 1",
        (tank_code,),
    )


def _decorate_event(store: Store, row: Row) -> Row:
    row = dict(row)
    latest = store.one(
        "SELECT observed_on, max_temp_c, hotspot_c"
        " FROM thermal_observations WHERE tank_code = ?"
        " ORDER BY observed_on DESC LIMIT 1",
        (row["tank_code"],),
    )
    row["latest_observed_on"] = latest["observed_on"] if latest else None
    row["current_dhw"] = (
        _dhw(store, str(row["tank_code"]), str(latest["observed_on"]))
        if latest
        else 0.0
    )
    row["planned_actions"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM thermal_actions"
            " WHERE event_id = ? AND status = 'planned'",
            (row["id"],),
        )
        or 0
    )
    row["surveys"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM bleaching_surveys WHERE event_id = ?",
            (row["id"],),
        )
        or 0
    )
    return row


def get_event(store: Store, event_id: int) -> Row:
    event_id = validate_int(event_id, "event_id", minimum=1)
    row = store.one("SELECT * FROM thermal_events WHERE id = ?", (event_id,))
    if row is None:
        raise NotFoundError(
            f"thermal event {event_id} does not exist",
            code="event_not_found",
        )
    result = _decorate_event(store, row)
    result["actions"] = list_actions(store, event_id=event_id)
    result["bleaching_surveys"] = list_surveys(store, event_id=event_id)
    return result


def list_events(
    store: Store, *, tank_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(
            validate_choice(
                status,
                ("watch", "warning", "alert", "severe", "recovering", "closed"),
                "status",
            )
        )
    sql = "SELECT * FROM thermal_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY opened_on, id"
    return [_decorate_event(store, row) for row in store.all(sql, tuple(params))]


def record_observation(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    max_temp_c: float,
    min_temp_c: float | None = None,
    observed_on: str | None = None,
    source: str = "logger",
    notes: str = "",
) -> Row:
    max_temp = validate_float(max_temp_c, "max_temp_c", minimum=-2, maximum=45)
    min_temp = (
        validate_float(min_temp_c, "min_temp_c", minimum=-2, maximum=45)
        if min_temp_c is not None
        else None
    )
    if min_temp is not None and min_temp > max_temp:
        raise ValidationError(
            f"minimum {min_temp:g} C is above maximum {max_temp:g} C",
            code="min_above_max",
        )
    if min_temp is not None and max_temp - min_temp > 8:
        raise ValidationError(
            f"a diurnal swing of {max_temp - min_temp:g} C in one tank"
            " is a sensor fault or a drained exhibit, not weather",
            code="diurnal_swing_implausible",
        )
    day = date_or_today(observed_on, "observed_on")
    if day > today_iso():
        raise ValidationError(
            "an observation cannot be dated in the future",
            code="observed_in_future",
        )
    source = validate_choice(source, SOURCES, "source")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        profile = conn.execute(
            "SELECT id, threshold_c, sensitivity FROM thermal_profiles"
            " WHERE tank_code = ? AND status = 'active'",
            (tank["code"],),
        ).fetchone()
        if profile is None:
            raise ConflictError(
                f"{tank['code']} has no active thermal profile; set the"
                " threshold before accumulating against it",
                code="profile_required",
            )
        latest = conn.execute(
            "SELECT MAX(observed_on) FROM thermal_observations" " WHERE tank_code = ?",
            (tank["code"],),
        ).fetchone()
        if latest and latest[0] is not None and day <= str(latest[0]):
            raise ConflictError(
                f"{tank['code']} already has an observation on"
                f" {latest[0]}; daily maxima arrive in chronological"
                " order so the accumulation stays forward-only",
                code="observation_out_of_order",
            )
        threshold = float(profile[1])
        hotspot = round(max(0.0, max_temp - threshold), 3)
        cursor = conn.execute(
            "INSERT INTO thermal_observations (tank_code, profile_id,"
            " observed_on, max_temp_c, min_temp_c, hotspot_c, source,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                int(profile[0]),
                day,
                max_temp,
                min_temp,
                hotspot,
                source,
                actor,
                notes,
                now_iso(),
            ),
        )
        observation_id = int(cursor.lastrowid or 0)
        dhw = _dhw(store, str(tank["code"]), day)
        level = level_for(hotspot, dhw, str(profile[2]))
        event = conn.execute(
            "SELECT id, status, peak_dhw, peak_level FROM thermal_events"
            " WHERE tank_code = ? AND status != 'closed'"
            " ORDER BY id DESC LIMIT 1",
            (tank["code"],),
        ).fetchone()
        event_id: int | None = None
        event_status: str | None = None
        if event is None and level != "none":
            cursor = conn.execute(
                "INSERT INTO thermal_events (tank_code, profile_id,"
                " status, opened_on, peak_dhw, peak_level, peak_on,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tank["code"],
                    int(profile[0]),
                    level,
                    day,
                    dhw,
                    level,
                    day,
                    now_iso(),
                    now_iso(),
                ),
            )
            event_id = int(cursor.lastrowid or 0)
            event_status = level
        elif event is not None:
            event_id = int(event[0])
            status = str(event[1])
            peak_dhw = float(event[2])
            if dhw > peak_dhw:
                conn.execute(
                    "UPDATE thermal_events SET peak_dhw = ?,"
                    " peak_on = ? WHERE id = ?",
                    (dhw, day, event_id),
                )
                peak_dhw = dhw
            if level != "none" and _RANK[level] > _RANK[str(event[3])]:
                conn.execute(
                    "UPDATE thermal_events SET peak_level = ? WHERE id = ?",
                    (level, event_id),
                )
            if status == "recovering" and hotspot > 0:
                # Relapse: heat returned before the event closed.
                status = level if level != "none" else "watch"
            elif level != "none" and _RANK[level] > _RANK.get(status, 0):
                status = level
            elif hotspot == 0 and status != "recovering":
                cool = conn.execute(
                    "SELECT COUNT(*) FROM thermal_observations"
                    " WHERE tank_code = ? AND hotspot_c = 0"
                    " AND observed_on > COALESCE("
                    "  (SELECT MAX(observed_on)"
                    "   FROM thermal_observations"
                    "   WHERE tank_code = ? AND hotspot_c > 0),"
                    "  '0000-01-01')"
                    " AND observed_on <= ?",
                    (tank["code"], tank["code"], day),
                ).fetchone()
                if cool and int(cool[0]) >= RECOVERY_DAYS:
                    status = "recovering"
            conn.execute(
                "UPDATE thermal_events SET status = ?, updated_at = ?" " WHERE id = ?",
                (status, now_iso(), event_id),
            )
            event_status = status
        store.audit(
            conn,
            actor,
            "thermal_observation",
            "thermal_observation",
            str(observation_id),
            f"{tank['code']} max {max_temp:g} C, hotspot"
            f" {hotspot:g} C, DHW {dhw:g}: {level}",
        )
    row = store.one(
        "SELECT * FROM thermal_observations WHERE id = ?", (observation_id,)
    )
    result = dict(row or {})
    result["dhw"] = dhw
    result["level"] = level
    result["event_id"] = event_id
    result["event_status"] = event_status
    return result


def list_observations(
    store: Store, *, tank_code: str | None = None, limit: int = 100
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    sql = "SELECT * FROM thermal_observations"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY observed_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def _event_row(store: Store, event_id: int) -> Row:
    event_id = validate_int(event_id, "event_id", minimum=1)
    row = store.one("SELECT * FROM thermal_events WHERE id = ?", (event_id,))
    if row is None:
        raise NotFoundError(
            f"thermal event {event_id} does not exist",
            code="event_not_found",
        )
    return row


def plan_action(
    store: Store,
    actor: str,
    event_id: int,
    *,
    kind: str,
    destination_tank_code: str | None = None,
    planned_on: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, ACTION_KINDS, "kind")
    day = date_or_today(planned_on, "planned_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] == "closed":
            raise ConflictError(
                f"thermal event {event_id} is closed",
                code="event_closed",
            )
        if day < str(event["opened_on"]):
            raise ValidationError(
                "an action cannot be planned before its event opened",
                code="planned_before_event",
            )
        duplicate = conn.execute(
            "SELECT id FROM thermal_actions WHERE event_id = ?"
            " AND kind = ? AND status = 'planned'",
            (event_id, kind),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"event {event_id} already has a planned {kind}"
                f" action {duplicate[0]}",
                code="action_already_planned",
            )
        destination: str | None = None
        if kind == "relocate-sensitive":
            if not destination_tank_code:
                raise ValidationError(
                    "relocating sensitive animals needs a destination"
                    " tank; unnamed refuges do not exist",
                    code="destination_required",
                )
            dest = get_tank(store, destination_tank_code)
            destination = str(dest["code"])
            if destination == event["tank_code"]:
                raise ValidationError(
                    "the destination is the tank that is overheating",
                    code="destination_is_source",
                )
            if dest["status"] == "decommissioned":
                raise ConflictError(
                    f"destination tank {destination} is decommissioned",
                    code="tank_decommissioned",
                )
            profile = conn.execute(
                "SELECT threshold_c FROM thermal_profiles WHERE id = ?",
                (event["profile_id"],),
            ).fetchone()
            latest = conn.execute(
                "SELECT max_temp_c, observed_on"
                " FROM thermal_observations WHERE tank_code = ?"
                " ORDER BY observed_on DESC LIMIT 1",
                (destination,),
            ).fetchone()
            if latest is None:
                raise ConflictError(
                    f"destination {destination} has no temperature"
                    " observation; prove it is cooler before moving"
                    " stressed animals into it",
                    code="destination_unproven",
                )
            if profile and float(latest[0]) >= float(profile[0]):
                raise ConflictError(
                    f"destination {destination} last peaked at"
                    f" {float(latest[0]):g} C, at or over the source"
                    f" threshold {float(profile[0]):g} C",
                    code="destination_too_warm",
                )
        elif destination_tank_code:
            raise ValidationError(
                "only relocate-sensitive takes a destination tank",
                code="destination_not_applicable",
            )
        due_on = add_days(day, ACTION_DUE_DAYS[kind])
        cursor = conn.execute(
            "INSERT INTO thermal_actions (event_id, kind, status,"
            " destination_tank_code, planned_on, due_on, planned_by,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                kind,
                destination,
                day,
                due_on,
                actor,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "thermal_action_planned",
            "thermal_action",
            str(action_id),
            f"event {event_id} ({event['tank_code']}): {kind}" f" due {due_on}",
        )
    row = store.one("SELECT * FROM thermal_actions WHERE id = ?", (action_id,))
    return row or {}


def list_actions(
    store: Store,
    *,
    event_id: int | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if event_id is not None:
        clauses.append("event_id = ?")
        params.append(validate_int(event_id, "event_id", minimum=1))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("planned", "done", "skipped"), "status"))
    sql = "SELECT * FROM thermal_actions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY due_on, id"
    return store.all(sql, tuple(params))


def _finish_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    status: str,
    on: str | None,
    reason: str,
) -> Row:
    action_id = validate_int(action_id, "action_id", minimum=1)
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "an action cannot finish in the future",
            code="finished_in_future",
        )
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT a.kind, a.status, a.planned_on, e.status,"
            " e.tank_code FROM thermal_actions a"
            " JOIN thermal_events e ON e.id = a.event_id"
            " WHERE a.id = ?",
            (action_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"thermal action {action_id} does not exist",
                code="action_not_found",
            )
        if row[1] != "planned":
            raise ConflictError(
                f"action {action_id} is already {row[1]}",
                code="action_not_planned",
            )
        if day < str(row[2]):
            raise ValidationError(
                "an action cannot finish before it was planned",
                code="finished_before_planned",
            )
        if status == "skipped":
            reason = validate_text(reason, "reason", max_len=500)
            if row[3] in ("alert", "severe") and row[0] in (
                "chiller-boost",
                "relocate-sensitive",
            ):
                raise ConflictError(
                    f"a {row[0]} action cannot be skipped while the"
                    f" event is {row[3]}; do it or close the event"
                    " through recovery first",
                    code="critical_action_skip",
                )
        conn.execute(
            "UPDATE thermal_actions SET status = ?, done_on = ?,"
            " done_by = ?, skip_reason = ?, updated_at = ?"
            " WHERE id = ?",
            (
                status,
                day if status == "done" else None,
                actor if status == "done" else "",
                reason if status == "skipped" else "",
                now_iso(),
                action_id,
            ),
        )
        store.audit(
            conn,
            actor,
            f"thermal_action_{status}",
            "thermal_action",
            str(action_id),
            f"{row[4]} {row[0]}: {status}" + (f" ({reason})" if reason else ""),
        )
    result = store.one("SELECT * FROM thermal_actions WHERE id = ?", (action_id,))
    return result or {}


def complete_action(
    store: Store, actor: str, action_id: int, *, on: str | None = None
) -> Row:
    return _finish_action(store, actor, action_id, status="done", on=on, reason="")


def skip_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _finish_action(
        store, actor, action_id, status="skipped", on=on, reason=reason
    )


def record_survey(
    store: Store,
    actor: str,
    event_id: int,
    *,
    colonies_surveyed: int,
    colonies_paled: int = 0,
    colonies_bleached: int = 0,
    surveyed_on: str | None = None,
    notes: str = "",
) -> Row:
    surveyed = validate_int(colonies_surveyed, "colonies_surveyed", minimum=1)
    paled = validate_int(colonies_paled, "colonies_paled", minimum=0)
    bleached = validate_int(colonies_bleached, "colonies_bleached", minimum=0)
    if paled + bleached > surveyed:
        raise ValidationError(
            f"{paled} paled plus {bleached} bleached exceeds the"
            f" {surveyed} colonies surveyed",
            code="survey_counts_exceed",
        )
    day = date_or_today(surveyed_on, "surveyed_on")
    if day > today_iso():
        raise ValidationError(
            "a survey cannot be dated in the future",
            code="surveyed_in_future",
        )
    notes = optional_text(notes, "notes")
    bleached_percent = percent(bleached, surveyed)
    if bleached_percent >= 50:
        grade = "severe"
    elif bleached_percent >= 25:
        grade = "moderate"
    elif bleached_percent > 0 or paled:
        grade = "mild"
    else:
        grade = "none"
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] == "closed":
            raise ConflictError(
                f"thermal event {event_id} is closed",
                code="event_closed",
            )
        if day < str(event["opened_on"]):
            raise ValidationError(
                "a bleaching survey cannot predate its event",
                code="surveyed_before_event",
            )
        cursor = conn.execute(
            "INSERT INTO bleaching_surveys (event_id, tank_code,"
            " surveyed_on, surveyed_by, colonies_surveyed,"
            " colonies_paled, colonies_bleached, bleached_percent,"
            " severity_grade, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                event["tank_code"],
                day,
                actor,
                surveyed,
                paled,
                bleached,
                bleached_percent,
                grade,
                notes,
                now_iso(),
            ),
        )
        survey_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "bleaching_survey",
            "bleaching_survey",
            str(survey_id),
            f"{event['tank_code']} event {event_id}:"
            f" {bleached_percent:g}% bleached of {surveyed} ({grade})",
        )
    row = store.one("SELECT * FROM bleaching_surveys WHERE id = ?", (survey_id,))
    return row or {}


def list_surveys(store: Store, *, event_id: int | None = None) -> list[Row]:
    if event_id is None:
        return store.all("SELECT * FROM bleaching_surveys ORDER BY surveyed_on, id")
    return store.all(
        "SELECT * FROM bleaching_surveys WHERE event_id = ?"
        " ORDER BY surveyed_on, id",
        (validate_int(event_id, "event_id", minimum=1),),
    )


def close_event(
    store: Store,
    actor: str,
    event_id: int,
    *,
    closed_on: str | None = None,
    reason: str = "",
) -> Row:
    day = date_or_today(closed_on, "closed_on")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        event = _event_row(store, event_id)
        if event["status"] == "closed":
            raise ConflictError(
                f"thermal event {event_id} is already closed",
                code="event_closed",
            )
        if event["status"] != "recovering":
            raise ConflictError(
                f"event {event_id} is {event['status']}; it closes"
                f" only from recovering, after {RECOVERY_DAYS}"
                " hotspot-free days",
                code="event_not_recovering",
            )
        if day < str(event["opened_on"]) or day > today_iso():
            raise ValidationError(
                "closed_on must fall between the event opening and today",
                code="closed_on_out_of_range",
            )
        survey = conn.execute(
            "SELECT COUNT(*) FROM bleaching_surveys"
            " WHERE event_id = ? AND surveyed_on >= ?",
            (event_id, event["peak_on"]),
        ).fetchone()
        if not survey or int(survey[0]) == 0:
            raise ConflictError(
                "no bleaching survey since the peak"
                f" ({event['peak_on']}); measure the damage before"
                " closing the event",
                code="survey_required",
            )
        planned = conn.execute(
            "SELECT COUNT(*) FROM thermal_actions"
            " WHERE event_id = ? AND status = 'planned'",
            (event_id,),
        ).fetchone()
        if planned and int(planned[0]):
            raise ConflictError(
                f"{planned[0]} planned response action(s) still open;"
                " finish or skip them before closing",
                code="actions_still_planned",
            )
        conn.execute(
            "UPDATE thermal_events SET status = 'closed',"
            " closed_on = ?, close_reason = ?, updated_at = ?"
            " WHERE id = ?",
            (day, reason, now_iso(), event_id),
        )
        store.audit(
            conn,
            actor,
            "thermal_event_closed",
            "thermal_event",
            str(event_id),
            f"{event['tank_code']} peak DHW {event['peak_dhw']:g}"
            f" ({event['peak_level']}) closed {day}",
        )
    return get_event(store, event_id)


def thermal_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    occupied = store.all(
        "SELECT t.code AS tank_code FROM tanks t"
        " WHERE t.status != 'decommissioned' AND EXISTS"
        " (SELECT 1 FROM specimens sp WHERE sp.tank_code = t.code"
        "  AND sp.status IN ('resident', 'quarantine'))"
        " ORDER BY t.code"
    )
    without_profile: list[str] = []
    stale_observations: list[Row] = []
    for tank in occupied:
        code = str(tank["tank_code"])
        if active_profile(store, code) is None:
            without_profile.append(code)
            continue
        latest = store.one(
            "SELECT MAX(observed_on) AS last_on"
            " FROM thermal_observations WHERE tank_code = ?",
            (code,),
        )
        last_on = latest["last_on"] if latest else None
        if last_on is None or days_between(str(last_on), day) > (
            OBSERVATION_STALE_DAYS
        ):
            stale_observations.append({"tank_code": code, "last_observed_on": last_on})
    open_events = [
        _decorate_event(store, row)
        for row in store.all(
            "SELECT * FROM thermal_events WHERE status != 'closed'"
            " ORDER BY opened_on, id"
        )
    ]
    overdue_actions = []
    for action in list_actions(store, status="planned"):
        overdue = days_between(str(action["due_on"]), day)
        if overdue > 0:
            action["days_overdue"] = overdue
            overdue_actions.append(action)
    return {
        "as_of": day,
        "occupied_without_profile": without_profile,
        "stale_observations": stale_observations,
        "open_events": open_events,
        "severe_events": [e for e in open_events if e["status"] == "severe"],
        "recovering_awaiting_survey": [
            e
            for e in open_events
            if e["status"] == "recovering" and int(e["surveys"]) == 0
        ],
        "overdue_actions": overdue_actions,
    }


def thermal_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    events = (
        store.one(
            "SELECT COUNT(*) AS events,"
            " COALESCE(SUM(status != 'closed'), 0) AS open_events,"
            " COALESCE(SUM(status = 'closed'), 0) AS closed_events,"
            " COALESCE(SUM(status = 'severe'), 0) AS severe_open,"
            " COALESCE(MAX(peak_dhw), 0) AS max_peak_dhw"
            " FROM thermal_events"
        )
        or {}
    )
    surveys = (
        store.one(
            "SELECT COUNT(*) AS surveys,"
            " COALESCE(SUM(colonies_surveyed), 0) AS colonies,"
            " COALESCE(SUM(colonies_bleached), 0) AS bleached,"
            " COALESCE(SUM(colonies_paled), 0) AS paled"
            " FROM bleaching_surveys"
        )
        or {}
    )
    colonies = int(surveys.get("colonies") or 0)
    durations = [
        days_between(str(row["opened_on"]), str(row["closed_on"]))
        for row in store.all(
            "SELECT opened_on, closed_on FROM thermal_events" " WHERE status = 'closed'"
        )
    ]
    due = thermal_due(store, as_of=day)
    return {
        "as_of": day,
        "active_profiles": int(
            store.scalar(
                "SELECT COUNT(*) FROM thermal_profiles" " WHERE status = 'active'"
            )
            or 0
        ),
        "observations": int(
            store.scalar("SELECT COUNT(*) FROM thermal_observations") or 0
        ),
        "events": int(events.get("events") or 0),
        "open_events": int(events.get("open_events") or 0),
        "closed_events": int(events.get("closed_events") or 0),
        "severe_open": int(events.get("severe_open") or 0),
        "max_peak_dhw": float(events.get("max_peak_dhw") or 0),
        "mean_closed_days": (
            round(sum(durations) / len(durations), 1) if durations else None
        ),
        "surveys": int(surveys.get("surveys") or 0),
        "colonies_surveyed": colonies,
        "bleached_percent": (
            percent(int(surveys.get("bleached") or 0), colonies) if colonies else None
        ),
        "paled_percent": (
            percent(int(surveys.get("paled") or 0), colonies) if colonies else None
        ),
        "occupied_without_profile": len(due["occupied_without_profile"]),
        "stale_observations": len(due["stale_observations"]),
        "overdue_actions": len(due["overdue_actions"]),
    }
