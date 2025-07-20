"""Circulation and flow audits: turnover, dead zones, uniformity.

Equipment readings say a pump runs; they do not say the water in the
display actually moves where the animals live. This module audits
circulation per tank:

* **A target per tank.** Each tank may carry one active circulation
  target: a total-flow turnover (tank volumes per hour) inside the
  plausible band for its salinity class, and a maximum dead-zone
  share. Replacing a target retires the old one, so the standard a
  survey was judged against is never rewritten.
* **A survey measures, then judges.** A survey records return-pump
  and in-tank (powerhead/wavemaker) flow in litres per hour, from
  which total turnover follows by the tank's volume, plus velocity
  readings at named zones. A point under 2 cm/s is a dead zone --
  detritus settles and oxygen thins there; a point over 60 cm/s is
  a blast zone small residents cannot hold station in. The verdict
  is computed: turnover within eighty to one-hundred-twenty percent
  of target, dead zones within the target share, no blast points,
  and at least four zones measured so one lucky reading cannot pass
  a tank. Uniformity is the coefficient of variation of the zone
  velocities.
* **Failure opens corrective work.** A failing survey opens a
  corrective action with a fourteen-day deadline. It closes only
  when a later survey of the same tank passes -- repositioning a
  powerhead is a claim, the re-survey is the evidence. One open
  corrective action per tank; a second failure while one is open
  extends its deadline rather than stacking duplicates.
* **Occupied tanks are surveyed on an interval.** The due list
  names occupied tanks with no survey inside ninety days, overdue
  corrective actions, and tanks whose latest survey failed.
"""

from __future__ import annotations

import math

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

#: salinity class -> (min, max) plausible total turnover, volumes/hour.
TURNOVER_BANDS: dict[str, tuple[float, float]] = {
    "marine": (5.0, 60.0),
    "brackish": (3.0, 30.0),
    "fresh": (2.0, 20.0),
}
ZONES = (
    "surface",
    "mid-water",
    "bottom",
    "front",
    "back",
    "left",
    "right",
    "rockwork",
    "open-water",
)
#: Velocity under this (cm/s) is a dead zone.
DEAD_ZONE_CM_S = 2.0
#: Velocity over this (cm/s) is a blast zone.
BLAST_ZONE_CM_S = 60.0
#: Minimum zones a survey must measure to earn a verdict.
MIN_POINTS = 4
#: Turnover must land within this fraction of target.
TURNOVER_TOLERANCE = 0.20
#: Days to fix a failing tank.
CORRECTIVE_DAYS = 14
#: Survey interval for occupied tanks.
SURVEY_INTERVAL_DAYS = 90


def _target_row(store: Store, target_id: int) -> Row:
    target_id = validate_int(target_id, "target_id", minimum=1)
    row = store.one("SELECT * FROM circulation_targets WHERE id = ?", (target_id,))
    if row is None:
        raise NotFoundError(
            f"circulation target {target_id} does not exist",
            code="target_not_found",
        )
    return row


def active_target(store: Store, tank_code: str) -> Row | None:
    tank = get_tank(store, tank_code)
    return store.one(
        "SELECT * FROM circulation_targets WHERE tank_code = ?"
        " AND status = 'active'",
        (tank["code"],),
    )


def set_target(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    turnover_per_hour: float,
    max_dead_zone_percent: float = 20.0,
    replace: bool = False,
    notes: str = "",
) -> Row:
    turnover = validate_float(
        turnover_per_hour, "turnover_per_hour", minimum=0.1, maximum=200
    )
    max_dead = validate_float(
        max_dead_zone_percent, "max_dead_zone_percent", minimum=0, maximum=100
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        low, high = TURNOVER_BANDS[str(tank["salinity_class"])]
        if not low <= turnover <= high:
            raise ValidationError(
                f"a {tank['salinity_class']} tank turns over"
                f" {low:g}-{high:g} volumes/hour; {turnover:g} is"
                " outside the plausible band",
                code="turnover_out_of_band",
            )
        existing = conn.execute(
            "SELECT id FROM circulation_targets WHERE tank_code = ?"
            " AND status = 'active'",
            (tank["code"],),
        ).fetchone()
        if existing and not replace:
            raise ConflictError(
                f"{tank['code']} already has active circulation"
                f" target {existing[0]}; pass replace to retire it",
                code="target_already_active",
            )
        if existing:
            conn.execute(
                "UPDATE circulation_targets SET status = 'retired',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), existing[0]),
            )
        cursor = conn.execute(
            "INSERT INTO circulation_targets (tank_code,"
            " turnover_per_hour, max_dead_zone_percent, status,"
            " set_by, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                tank["code"],
                turnover,
                max_dead,
                actor,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        target_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "circulation_target_set",
            "circulation_target",
            str(target_id),
            f"{tank['code']} target {turnover:g}x/hour, dead zones"
            f" at most {max_dead:g}%",
        )
    return _target_row(store, target_id)


def list_targets(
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
    sql = "SELECT * FROM circulation_targets"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tank_code, id"
    return store.all(sql, tuple(params))


def _survey_row(store: Store, survey_id: int) -> Row:
    survey_id = validate_int(survey_id, "survey_id", minimum=1)
    row = store.one(
        "SELECT s.*, t.volume_litres, t.salinity_class"
        " FROM flow_surveys s JOIN tanks t ON t.code = s.tank_code"
        " WHERE s.id = ?",
        (survey_id,),
    )
    if row is None:
        raise NotFoundError(
            f"flow survey {survey_id} does not exist",
            code="survey_not_found",
        )
    return row


def _points(store: Store, survey_id: int) -> list[Row]:
    rows = store.all(
        "SELECT * FROM flow_points WHERE survey_id = ? ORDER BY zone, id",
        (survey_id,),
    )
    for row in rows:
        velocity = float(row["velocity_cm_s"])
        row["dead_zone"] = velocity < DEAD_ZONE_CM_S
        row["blast_zone"] = velocity > BLAST_ZONE_CM_S
    return rows


def _decorate(store: Store, row: Row) -> Row:
    row = dict(row)
    points = _points(store, int(row["id"]))
    velocities = [float(p["velocity_cm_s"]) for p in points]
    dead = sum(1 for p in points if p["dead_zone"])
    blast = sum(1 for p in points if p["blast_zone"])
    row["points"] = len(points)
    row["dead_zone_points"] = dead
    row["blast_zone_points"] = blast
    row["dead_zone_percent"] = percent(dead, len(points)) if points else None
    if velocities:
        mean = sum(velocities) / len(velocities)
        variance = sum((v - mean) ** 2 for v in velocities) / len(velocities)
        row["mean_velocity_cm_s"] = round(mean, 2)
        row["velocity_cv_percent"] = (
            round(100.0 * math.sqrt(variance) / mean, 1) if mean else None
        )
    else:
        row["mean_velocity_cm_s"] = None
        row["velocity_cv_percent"] = None
    return row


def get_survey(store: Store, survey_id: int) -> Row:
    row = _decorate(store, _survey_row(store, survey_id))
    row["zone_points"] = _points(store, survey_id)
    return row


def record_survey(
    store: Store,
    actor: str,
    *,
    tank_code: str,
    return_flow_lph: float,
    intank_flow_lph: float = 0.0,
    surveyed_on: str | None = None,
    points: list[tuple[str, float]] | None = None,
    notes: str = "",
) -> Row:
    return_flow = validate_float(return_flow_lph, "return_flow_lph", minimum=0)
    intank_flow = validate_float(intank_flow_lph, "intank_flow_lph", minimum=0)
    if return_flow + intank_flow <= 0:
        raise ValidationError(
            "a survey with no flow at all is an outage report, not a"
            " circulation survey",
            code="no_flow",
        )
    day = date_or_today(surveyed_on, "surveyed_on")
    if day > today_iso():
        raise ValidationError(
            "a survey cannot be dated in the future",
            code="surveyed_in_future",
        )
    clean_points: list[tuple[str, float]] = []
    seen: set[str] = set()
    for zone, velocity in points or []:
        zone = validate_choice(zone, ZONES, "zone")
        if zone in seen:
            raise ValidationError(
                f"zone {zone} is measured twice in one survey",
                code="zone_measured_twice",
            )
        seen.add(zone)
        clean_points.append(
            (
                zone,
                validate_float(velocity, "velocity_cm_s", minimum=0, maximum=300),
            )
        )
    if len(clean_points) < MIN_POINTS:
        raise ValidationError(
            f"a survey measures at least {MIN_POINTS} zones before it"
            f" earns a verdict; got {len(clean_points)}",
            code="too_few_points",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned",
                code="tank_decommissioned",
            )
        target = conn.execute(
            "SELECT id, turnover_per_hour, max_dead_zone_percent"
            " FROM circulation_targets WHERE tank_code = ?"
            " AND status = 'active'",
            (tank["code"],),
        ).fetchone()
        if target is None:
            raise ConflictError(
                f"{tank['code']} has no active circulation target;"
                " set the standard before measuring against it",
                code="target_required",
            )
        total_lph = return_flow + intank_flow
        turnover = total_lph / float(tank["volume_litres"])
        dead = sum(1 for _, v in clean_points if v < DEAD_ZONE_CM_S)
        blast = sum(1 for _, v in clean_points if v > BLAST_ZONE_CM_S)
        dead_percent = percent(dead, len(clean_points))
        target_turnover = float(target[1])
        reasons: list[str] = []
        if turnover < target_turnover * (1 - TURNOVER_TOLERANCE):
            reasons.append(
                f"turnover {turnover:.2f}x/hour is under"
                f" {target_turnover * (1 - TURNOVER_TOLERANCE):.2f}"
                " (target"
                f" {target_turnover:g}x)"
            )
        if turnover > target_turnover * (1 + TURNOVER_TOLERANCE):
            reasons.append(
                f"turnover {turnover:.2f}x/hour is over"
                f" {target_turnover * (1 + TURNOVER_TOLERANCE):.2f}"
                " (target"
                f" {target_turnover:g}x); residents are swimming"
                " against a river"
            )
        if dead_percent > float(target[2]):
            reasons.append(
                f"dead zones are {dead_percent:g}% of measured zones,"
                f" over the {float(target[2]):g}% allowance"
            )
        if blast:
            reasons.append(
                f"{blast} blast-zone point(s) over" f" {BLAST_ZONE_CM_S:g} cm/s"
            )
        verdict = "fail" if reasons else "pass"
        cursor = conn.execute(
            "INSERT INTO flow_surveys (tank_code, target_id,"
            " surveyed_on, surveyed_by, return_flow_lph,"
            " intank_flow_lph, turnover_per_hour, verdict,"
            " verdict_reasons, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tank["code"],
                int(target[0]),
                day,
                actor,
                return_flow,
                intank_flow,
                round(turnover, 4),
                verdict,
                "; ".join(reasons),
                notes,
                now_iso(),
            ),
        )
        survey_id = int(cursor.lastrowid or 0)
        for zone, velocity in clean_points:
            conn.execute(
                "INSERT INTO flow_points (survey_id, zone,"
                " velocity_cm_s, created_at) VALUES (?, ?, ?, ?)",
                (survey_id, zone, velocity, now_iso()),
            )
        if verdict == "fail":
            open_action = conn.execute(
                "SELECT id FROM circulation_actions WHERE tank_code = ?"
                " AND status = 'open'",
                (tank["code"],),
            ).fetchone()
            if open_action:
                conn.execute(
                    "UPDATE circulation_actions SET due_on = ?,"
                    " survey_id = ?, updated_at = ? WHERE id = ?",
                    (
                        add_days(day, CORRECTIVE_DAYS),
                        survey_id,
                        now_iso(),
                        open_action[0],
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO circulation_actions (tank_code,"
                    " survey_id, status, opened_on, due_on, reason,"
                    " created_at, updated_at)"
                    " VALUES (?, ?, 'open', ?, ?, ?, ?, ?)",
                    (
                        tank["code"],
                        survey_id,
                        day,
                        add_days(day, CORRECTIVE_DAYS),
                        "; ".join(reasons),
                        now_iso(),
                        now_iso(),
                    ),
                )
        else:
            # A passing re-survey is the evidence that closes the
            # corrective action opened by an earlier failure.
            conn.execute(
                "UPDATE circulation_actions SET status = 'closed',"
                " closed_on = ?, closed_by_survey_id = ?,"
                " updated_at = ? WHERE tank_code = ?"
                " AND status = 'open' AND opened_on <= ?",
                (day, survey_id, now_iso(), tank["code"], day),
            )
        store.audit(
            conn,
            actor,
            "circulation_survey",
            "flow_survey",
            str(survey_id),
            f"{tank['code']} turnover {turnover:.2f}x/hour,"
            f" dead zones {dead_percent:g}%: {verdict}",
        )
    return get_survey(store, survey_id)


def list_surveys(
    store: Store,
    *,
    tank_code: str | None = None,
    verdict: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("s.tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if verdict is not None:
        clauses.append("s.verdict = ?")
        params.append(validate_choice(verdict, ("pass", "fail"), "verdict"))
    sql = (
        "SELECT s.*, t.volume_litres, t.salinity_class"
        " FROM flow_surveys s JOIN tanks t ON t.code = s.tank_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.surveyed_on, s.id"
    return [_decorate(store, row) for row in store.all(sql, tuple(params))]


def list_actions(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = "SELECT * FROM circulation_actions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY due_on, id"
    return store.all(sql, tuple(params))


def note_action(store: Store, actor: str, action_id: int, *, note: str) -> Row:
    """Record what was changed; closure still needs a passing survey."""
    note = validate_text(note, "note", max_len=500)
    action_id = validate_int(action_id, "action_id", minimum=1)
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT tank_code, status, work_notes FROM"
            " circulation_actions WHERE id = ?",
            (action_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"circulation action {action_id} does not exist",
                code="action_not_found",
            )
        if row[1] != "open":
            raise ConflictError(
                f"action {action_id} is {row[1]}",
                code="action_not_open",
            )
        combined = f"{row[2]}\n{note}".strip() if row[2] else note
        conn.execute(
            "UPDATE circulation_actions SET work_notes = ?,"
            " updated_at = ? WHERE id = ?",
            (combined, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "circulation_action_note",
            "circulation_action",
            str(action_id),
            f"{row[0]}: {note}",
        )
    result = store.one("SELECT * FROM circulation_actions WHERE id = ?", (action_id,))
    return result or {}


def circulation_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    occupied = store.all(
        "SELECT t.code AS tank_code FROM tanks t"
        " WHERE t.status != 'decommissioned' AND EXISTS"
        " (SELECT 1 FROM specimens sp WHERE sp.tank_code = t.code"
        "  AND sp.status IN ('resident', 'quarantine'))"
        " ORDER BY t.code"
    )
    overdue_surveys = []
    for tank in occupied:
        latest = store.one(
            "SELECT surveyed_on, verdict FROM flow_surveys"
            " WHERE tank_code = ? ORDER BY surveyed_on DESC, id DESC"
            " LIMIT 1",
            (tank["tank_code"],),
        )
        if latest is None:
            overdue_surveys.append(
                {
                    "tank_code": tank["tank_code"],
                    "last_surveyed_on": None,
                    "days_overdue": None,
                }
            )
        elif days_between(str(latest["surveyed_on"]), day) > (SURVEY_INTERVAL_DAYS):
            overdue_surveys.append(
                {
                    "tank_code": tank["tank_code"],
                    "last_surveyed_on": latest["surveyed_on"],
                    "days_overdue": days_between(str(latest["surveyed_on"]), day)
                    - SURVEY_INTERVAL_DAYS,
                }
            )
    open_actions = list_actions(store, status="open")
    for action in open_actions:
        action["days_overdue"] = max(0, days_between(str(action["due_on"]), day))
    failing = []
    for tank in occupied:
        latest = store.one(
            "SELECT id, surveyed_on, verdict, verdict_reasons"
            " FROM flow_surveys WHERE tank_code = ?"
            " ORDER BY surveyed_on DESC, id DESC LIMIT 1",
            (tank["tank_code"],),
        )
        if latest and latest["verdict"] == "fail":
            failing.append({"tank_code": tank["tank_code"], **latest})
    return {
        "as_of": day,
        "overdue_surveys": overdue_surveys,
        "open_actions": open_actions,
        "overdue_actions": [a for a in open_actions if int(a["days_overdue"]) > 0],
        "failing_tanks": failing,
    }


def circulation_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    totals = (
        store.one(
            "SELECT COUNT(*) AS surveys,"
            " COALESCE(SUM(verdict = 'pass'), 0) AS passes,"
            " COALESCE(SUM(verdict = 'fail'), 0) AS fails,"
            " COUNT(DISTINCT tank_code) AS tanks_surveyed"
            " FROM flow_surveys"
        )
        or {}
    )
    surveys = int(totals.get("surveys") or 0)
    passes = int(totals.get("passes") or 0)
    actions = (
        store.one(
            "SELECT COUNT(*) AS actions,"
            " COALESCE(SUM(status = 'open'), 0) AS open_actions,"
            " COALESCE(SUM(status = 'closed'), 0) AS closed_actions"
            " FROM circulation_actions"
        )
        or {}
    )
    due = circulation_due(store, as_of=day)
    return {
        "as_of": day,
        "surveys": surveys,
        "passes": passes,
        "fails": int(totals.get("fails") or 0),
        "pass_percent": percent(passes, surveys) if surveys else None,
        "tanks_surveyed": int(totals.get("tanks_surveyed") or 0),
        "active_targets": int(
            store.scalar(
                "SELECT COUNT(*) FROM circulation_targets" " WHERE status = 'active'"
            )
            or 0
        ),
        "corrective_actions": int(actions.get("actions") or 0),
        "open_actions": int(actions.get("open_actions") or 0),
        "closed_actions": int(actions.get("closed_actions") or 0),
        "overdue_surveys": len(due["overdue_surveys"]),
        "overdue_actions": len(due["overdue_actions"]),
        "failing_tanks": len(due["failing_tanks"]),
    }
