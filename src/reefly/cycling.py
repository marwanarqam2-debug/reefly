"""Nitrogen-cycle establishment for new and renovated tanks.

A tank that has never held animals -- or was stripped back to bare
glass in a renovation -- has no nitrifying biofilter. Stocking it
anyway is the classic new-tank syndrome: ammonia from the first
feeding has nowhere to go. This module makes establishment a tracked
workflow instead of keeper folklore:

* A cycle case opens on an empty tank (fishless cycling only; a
  cycle with residents is refused, because the ammonia dosing that
  feeds the filter would poison them) by one of four methods:
  fishless ammonia dosing, fish-food decay, seeded media from a
  mature tank, or bottled bacteria.
* Ammonia doses are recorded with a calculator (target mg/L and
  solution strength against tank volume give the millilitres), and
  progress is judged from the tank's own recorded water-chemistry
  tests -- never from elapsed time alone. ``evaluate`` walks the
  phase machine setup -> dosing -> nitrite-spike -> nitrate-present
  -> cycled from the ammonia/nitrite/nitrate readings: nitrite must
  have spiked and fallen, nitrate must be present, and ammonia and
  nitrite must both read clean (<= 0.02 mg/L) on two consecutive
  full-panel test days after a dose, past a minimum establishment
  period (shorter for seeded media). A cycled tank whose later
  readings go dirty again regresses -- the gate re-closes.
* Stocking is gated in ``specimens.check_placement``: a tank whose
  latest cycle is not ``cycled`` refuses animals. Tanks with no
  cycle case at all are grandfathered (they predate the workflow).
  The one way through is an explicit override by an active
  senior-keeper or manager (PIN-verified where enrolled) with a
  reason, recorded as a cycle event and in the audit trail.
* While a cycle is open, the generic ammonia/nitrite water alerts
  are suppressed for that tank (see ``water``): those readings are
  the process working, not an emergency. Nitrate and species-range
  alerts still fire.
"""

from __future__ import annotations

import sqlite3

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import SENIOR_ROLES, require_active_keeper
from reefly.store import Row, Store, require_row
from reefly.values import (
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    require_not_before,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_text,
)

METHODS = ("fishless-ammonia", "fish-food", "seeded-media", "bottled-bacteria")
STATUSES = (
    "setup",
    "dosing",
    "nitrite-spike",
    "nitrate-present",
    "cycled",
    "failed",
    "abandoned",
)
OPEN_STATUSES = ("setup", "dosing", "nitrite-spike", "nitrate-present")
TERMINAL_STATUSES = ("cycled", "failed", "abandoned")
# Phase order for advance/regress comparisons (terminal failure aside).
PHASE_ORDER = {name: index for index, name in enumerate(OPEN_STATUSES + ("cycled",))}
# Clean means at or below the generic warning bands in water.py.
CLEAN_MG_L = 0.02
NITRITE_SPIKE_MG_L = 0.25
NITRATE_PRESENT_MG_L = 5.0
AMMONIA_OVERDOSE_MG_L = 8.0
# Minimum days from start to the second clean day, by method: seeded
# media arrives with a working colony, the rest must grow one.
MIN_DAYS = {
    "fishless-ammonia": 7,
    "fish-food": 7,
    "seeded-media": 3,
    "bottled-bacteria": 5,
}
# Methods that must show a recorded ammonia source before "cycled".
DOSE_REQUIRED_METHODS = ("fishless-ammonia", "fish-food")
STALL_DAYS = 21
TEST_INTERVAL_DAYS = 2


def _cycle_row(store: Store, code: str) -> Row:
    code = validate_code(code, "cycle code")
    row = store.one("SELECT * FROM tank_cycles WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"tank cycle {code} does not exist", code="cycle_not_found")
    return row


def latest_cycle_for_tank(store: Store, tank_code: str) -> Row | None:
    if not store.table_exists("tank_cycles"):
        return None
    return store.one(
        "SELECT * FROM tank_cycles WHERE tank_code = ? ORDER BY id DESC LIMIT 1",
        (tank_code,),
    )


def open_cycle_for_tank(store: Store, tank_code: str) -> Row | None:
    if not store.table_exists("tank_cycles"):
        return None
    return store.one(
        "SELECT * FROM tank_cycles WHERE tank_code = ?"
        " AND status IN ('setup', 'dosing', 'nitrite-spike', 'nitrate-present')"
        " ORDER BY id DESC LIMIT 1",
        (tank_code,),
    )


def _event(
    conn: sqlite3.Connection,
    cycle_id: int,
    kind: str,
    *,
    from_status: str | None,
    to_status: str | None,
    on: str,
    detail: str,
    actor: str,
) -> None:
    conn.execute(
        "INSERT INTO tank_cycle_events (cycle_id, kind, from_status,"
        " to_status, on_date, detail, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (cycle_id, kind, from_status, to_status, on, detail, actor, now_iso()),
    )


def start_cycle(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    method: str = "fishless-ammonia",
    target_ammonia_mg_l: float = 2.0,
    seeded_from_tank_code: str | None = None,
    started_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "cycle code")
    method = validate_choice(method, METHODS, "method")
    target = validate_float(
        target_ammonia_mg_l, "target_ammonia_mg_l", minimum=0.1, maximum=8.0
    )
    started = date_or_today(started_on, "started_on")
    if started > today_iso():
        raise ValidationError(
            "a cycle cannot start in the future", code="started_in_future"
        )
    notes = optional_text(notes, "notes")
    if method == "seeded-media" and not seeded_from_tank_code:
        raise ValidationError(
            "seeded-media cycling needs --seeded-from naming the mature"
            " tank the media came from",
            code="seeded_from_required",
        )
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned and cannot be cycled",
                code="tank_decommissioned",
            )
        residents = tanks_mod.resident_count(store, str(tank["code"]))
        if residents:
            raise ConflictError(
                f"tank {tank['code']} holds {residents} live animals;"
                " fishless cycling doses ammonia and needs an empty tank",
                code="tank_not_empty",
            )
        if conn.execute("SELECT 1 FROM tank_cycles WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"tank cycle {code} already exists", code="duplicate")
        existing = open_cycle_for_tank(store, str(tank["code"]))
        if existing is not None:
            raise ConflictError(
                f"tank {tank['code']} already has open cycle"
                f" {existing['code']} ({existing['status']})",
                code="cycle_already_open",
            )
        seeded_from: str | None = None
        if seeded_from_tank_code:
            source = tanks_mod.get_tank(store, seeded_from_tank_code)
            if source["code"] == tank["code"]:
                raise ConflictError(
                    "a tank cannot seed its own cycle", code="seeded_from_self"
                )
            source_cycle = latest_cycle_for_tank(store, str(source["code"]))
            mature = tanks_mod.resident_count(store, str(source["code"])) > 0 or (
                source_cycle is not None and source_cycle["status"] == "cycled"
            )
            if not mature:
                raise ConflictError(
                    f"seed tank {source['code']} is not mature: it holds no"
                    " animals and has no cycled cycle case, so its media"
                    " carries no established colony",
                    code="seed_tank_not_mature",
                )
            seeded_from = str(source["code"])
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO tank_cycles (code, tank_code, status, method,"
            " target_ammonia_mg_l, seeded_from_tank_code, started_on,"
            " created_by, notes, created_at, updated_at)"
            " VALUES (?, ?, 'setup', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                method,
                target,
                seeded_from,
                started,
                actor,
                notes,
                stamp,
                stamp,
            ),
        )
        cycle_id = int(cursor.lastrowid or 0)
        _event(
            conn,
            cycle_id,
            "started",
            from_status=None,
            to_status="setup",
            on=started,
            detail=f"{method} cycle for {tank['code']}"
            + (f" seeded from {seeded_from}" if seeded_from else ""),
            actor=actor,
        )
        store.audit(
            conn,
            actor,
            "cycle_start",
            "tank_cycle",
            code,
            f"{method} on {tank['code']}",
        )
    return get_cycle(store, code)


def dose_millilitres(
    *, volume_litres: float, target_mg_l: float, solution_percent: float
) -> float:
    """Millilitres of ammonia solution to reach ``target_mg_l``.

    Pure ammonia solution at P percent carries P*10 mg of ammonia per
    millilitre, so ml = target(mg/L) * volume(L) / (P * 10).
    """
    volume = validate_float(volume_litres, "volume_litres", minimum=1)
    target = validate_float(target_mg_l, "target_mg_l", minimum=0.01, maximum=20)
    percent = validate_float(
        solution_percent, "solution_percent", minimum=0.1, maximum=35
    )
    return round(target * volume / (percent * 10), 2)


def record_dose(
    store: Store,
    actor: str,
    code: str,
    *,
    amount_ml: float | None = None,
    solution_percent: float | None = None,
    target_mg_l: float | None = None,
    source: str = "",
    dosed_on: str | None = None,
    notes: str = "",
) -> Row:
    """Record an ammonia-source dose; the first dose leaves setup."""
    dosed = date_or_today(dosed_on, "dosed_on")
    source = optional_text(source, "source", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cycle = _cycle_row(store, code)
        if cycle["status"] not in OPEN_STATUSES:
            raise ConflictError(
                f"cycle {code} is {cycle['status']}; no further doses",
                code="cycle_closed",
            )
        require_not_before(dosed, str(cycle["started_on"]), "dosed_on", "started_on")
        if dosed > today_iso():
            raise ValidationError(
                "a dose cannot be dated in the future", code="dosed_in_future"
            )
        tank = tanks_mod.get_tank(store, str(cycle["tank_code"]))
        target = (
            validate_float(target_mg_l, "target_mg_l", minimum=0.01, maximum=20)
            if target_mg_l is not None
            else float(cycle["target_ammonia_mg_l"])
        )
        if amount_ml is None:
            if solution_percent is None:
                raise ValidationError(
                    "give --amount-ml, or --solution-percent to compute it"
                    " from the target concentration",
                    code="dose_amount_required",
                )
            amount = dose_millilitres(
                volume_litres=float(tank["volume_litres"]),
                target_mg_l=target,
                solution_percent=solution_percent,
            )
        else:
            amount = validate_float(
                amount_ml, "amount_ml", minimum=0.01, maximum=1_000_000
            )
        cursor = conn.execute(
            "INSERT INTO tank_cycle_doses (cycle_id, dosed_on, amount_ml,"
            " solution_percent, target_mg_l, source, actor, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cycle["id"],
                dosed,
                amount,
                solution_percent,
                target,
                source,
                actor,
                notes,
                now_iso(),
            ),
        )
        dose_id = int(cursor.lastrowid or 0)
        if cycle["status"] == "setup":
            conn.execute(
                "UPDATE tank_cycles SET status = 'dosing', updated_at = ?"
                " WHERE id = ?",
                (now_iso(), cycle["id"]),
            )
            _event(
                conn,
                int(cycle["id"]),
                "phase",
                from_status="setup",
                to_status="dosing",
                on=dosed,
                detail=f"first dose {amount:g} ml",
                actor=actor,
            )
        store.audit(
            conn,
            actor,
            "cycle_dose",
            "tank_cycle",
            str(cycle["code"]),
            f"{amount:g} ml toward {target:g} mg/L on {dosed}",
        )
    row = require_row(
        store.one("SELECT * FROM tank_cycle_doses WHERE id = ?", (dose_id,)),
        "dose",
    )
    row["cycle_code"] = code
    row["cycle_status"] = _cycle_row(store, code)["status"]
    return row


def _readings(store: Store, cycle: Row) -> list[Row]:
    return store.all(
        "SELECT id, tested_at, ammonia_mg_l, nitrite_mg_l, nitrate_mg_l"
        " FROM water_tests WHERE tank_code = ? AND tested_at >= ?"
        " AND (ammonia_mg_l IS NOT NULL OR nitrite_mg_l IS NOT NULL"
        "      OR nitrate_mg_l IS NOT NULL)"
        " ORDER BY tested_at, id",
        (cycle["tank_code"], cycle["started_on"]),
    )


def _doses(store: Store, cycle: Row) -> list[Row]:
    return store.all(
        "SELECT * FROM tank_cycle_doses WHERE cycle_id = ?" " ORDER BY dosed_on, id",
        (cycle["id"],),
    )


def _assess(store: Store, cycle: Row, as_of: str) -> Row:
    """Phase and criteria from recorded readings; persists nothing."""
    readings = _readings(store, cycle)
    doses = _doses(store, cycle)

    def peak(field: str) -> float | None:
        values = [float(r[field]) for r in readings if r[field] is not None]
        return max(values) if values else None

    def latest(field: str) -> float | None:
        for row in reversed(readings):
            if row[field] is not None:
                return float(row[field])
        return None

    # Full-panel days: worst reading of each parameter that day.
    days: dict[str, dict[str, float]] = {}
    for row in readings:
        day = days.setdefault(str(row["tested_at"]), {})
        for field in ("ammonia_mg_l", "nitrite_mg_l", "nitrate_mg_l"):
            if row[field] is not None:
                day[field] = max(day.get(field, 0.0), float(row[field]))
    panel_days = sorted(day for day, values in days.items() if len(values) == 3)
    clean_days = [
        day
        for day in panel_days
        if days[day]["ammonia_mg_l"] <= CLEAN_MG_L
        and days[day]["nitrite_mg_l"] <= CLEAN_MG_L
        and days[day]["nitrate_mg_l"] >= NITRATE_PRESENT_MG_L
    ]
    # The last two panel days must both be clean and close together:
    # one clean reading after a dirty one proves nothing yet.
    consecutive_clean = (
        len(panel_days) >= 2
        and panel_days[-1] in clean_days
        and panel_days[-2] in clean_days
        and 1 <= days_between(panel_days[-2], panel_days[-1]) <= 3
    )
    min_days = MIN_DAYS[str(cycle["method"])]
    duration_ok = bool(
        consecutive_clean
        and days_between(str(cycle["started_on"]), panel_days[-1]) >= min_days
    )
    dose_ok = bool(doses) or cycle["method"] not in DOSE_REQUIRED_METHODS
    dose_before_clean = bool(
        consecutive_clean
        and (
            cycle["method"] not in DOSE_REQUIRED_METHODS
            or any(str(d["dosed_on"]) <= panel_days[-2] for d in doses)
        )
    )
    criteria = {
        "dose_recorded": dose_ok,
        "nitrite_spiked": (peak("nitrite_mg_l") or 0) >= NITRITE_SPIKE_MG_L
        or str(cycle["method"]) == "seeded-media",
        "nitrate_present": (peak("nitrate_mg_l") or 0) >= NITRATE_PRESENT_MG_L,
        "two_consecutive_clean_days": consecutive_clean,
        "minimum_duration": duration_ok,
        "dose_before_clean_days": dose_before_clean,
    }
    ammonia_latest = latest("ammonia_mg_l")
    nitrite_latest = latest("nitrite_mg_l")
    if all(criteria.values()):
        phase = "cycled"
    elif (
        criteria["nitrate_present"]
        and (nitrite_latest is None or nitrite_latest < NITRITE_SPIKE_MG_L)
        and (ammonia_latest is None or ammonia_latest <= 0.1)
    ):
        phase = "nitrate-present"
    elif (peak("nitrite_mg_l") or 0) >= NITRITE_SPIKE_MG_L:
        phase = "nitrite-spike"
    elif doses or (peak("ammonia_mg_l") or 0) > CLEAN_MG_L:
        phase = "dosing"
    else:
        phase = "setup"
    elapsed = days_between(str(cycle["started_on"]), as_of)
    stalled = bool(
        phase in ("setup", "dosing")
        and elapsed >= STALL_DAYS
        and len(doses) >= 3
        and (peak("nitrite_mg_l") or 0) < 0.05
    )
    warnings: list[str] = []
    if ammonia_latest is not None and ammonia_latest > AMMONIA_OVERDOSE_MG_L:
        warnings.append(
            f"ammonia {ammonia_latest:g} mg/L is an overdose; it stalls"
            " the nitrite oxidisers -- dilute with a water change"
        )
    if stalled:
        warnings.append(
            f"no nitrite after {elapsed} days and {len(doses)} doses;"
            " check temperature, pH and dechlorination, or fail and"
            " restart the cycle"
        )
    last_test_on = str(readings[-1]["tested_at"]) if readings else None
    next_action = {
        "setup": "record the first ammonia dose",
        "dosing": "test ammonia and nitrite daily; wait for nitrite",
        "nitrite-spike": "keep testing; nitrite must fall to zero",
        "nitrate-present": "challenge with a dose and confirm two"
        " consecutive clean full-panel days",
        "cycled": "ready to stock",
    }[phase]
    return {
        "phase": phase,
        "criteria": criteria,
        "warnings": warnings,
        "stalled": stalled,
        "next_action": next_action,
        "elapsed_days": elapsed,
        "minimum_days": min_days,
        "test_count": len(readings),
        "panel_days": panel_days,
        "clean_days": clean_days,
        "last_test_on": last_test_on,
        "peak_ammonia_mg_l": peak("ammonia_mg_l"),
        "peak_nitrite_mg_l": peak("nitrite_mg_l"),
        "peak_nitrate_mg_l": peak("nitrate_mg_l"),
        "latest_ammonia_mg_l": ammonia_latest,
        "latest_nitrite_mg_l": nitrite_latest,
        "latest_nitrate_mg_l": latest("nitrate_mg_l"),
        "dose_count": len(doses),
        "total_dosed_ml": round(sum(float(d["amount_ml"]) for d in doses), 2),
    }


def get_cycle(store: Store, code: str) -> Row:
    cycle = _cycle_row(store, code)
    cycle["doses"] = _doses(store, cycle)
    cycle["events"] = store.all(
        "SELECT * FROM tank_cycle_events WHERE cycle_id = ? ORDER BY id",
        (cycle["id"],),
    )
    return cycle


def list_cycles(
    store: Store, *, tank_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    sql = "SELECT * FROM tank_cycles"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY started_on DESC, code"
    return store.all(sql, tuple(params))


def evaluate_cycle(
    store: Store, actor: str, code: str, *, as_of: str | None = None
) -> Row:
    """Judge the phase from readings and persist any transition.

    Advance and regress both persist: a cycled tank whose readings go
    dirty again drops back to nitrate-present and the stocking gate
    re-closes. Failed/abandoned cycles are final and refuse.
    """
    day = date_or_today(as_of, "as_of")
    with store.mutate(actor) as conn:
        cycle = _cycle_row(store, code)
        if cycle["status"] in ("failed", "abandoned"):
            raise ConflictError(
                f"cycle {code} is {cycle['status']} and final;"
                " start a new cycle to try again",
                code="cycle_closed",
            )
        require_not_before(day, str(cycle["started_on"]), "as_of", "started_on")
        assessment = _assess(store, cycle, day)
        phase = str(assessment["phase"])
        current = str(cycle["status"])
        changed = phase != current
        if changed:
            cycled_on = day if phase == "cycled" else None
            conn.execute(
                "UPDATE tank_cycles SET status = ?, cycled_on = ?,"
                " updated_at = ? WHERE id = ?",
                (phase, cycled_on, now_iso(), cycle["id"]),
            )
            _event(
                conn,
                int(cycle["id"]),
                "phase",
                from_status=current,
                to_status=phase,
                on=day,
                detail="; ".join(
                    f"{name}={'yes' if ok else 'no'}"
                    for name, ok in assessment["criteria"].items()
                ),
                actor=actor,
            )
            store.audit(
                conn,
                actor,
                "cycle_evaluate",
                "tank_cycle",
                code,
                f"{current} -> {phase}",
            )
    result = get_cycle(store, code)
    result["assessment"] = assessment
    result["changed"] = changed
    return result


def _close_cycle(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str,
    on: str | None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        cycle = _cycle_row(store, code)
        if cycle["status"] not in OPEN_STATUSES:
            raise ConflictError(
                f"cycle {code} is {cycle['status']}; only an open cycle"
                f" can be marked {status}",
                code="cycle_closed",
            )
        require_not_before(day, str(cycle["started_on"]), "on", "started_on")
        conn.execute(
            "UPDATE tank_cycles SET status = ?, closed_on = ?,"
            " close_reason = ?, updated_at = ? WHERE id = ?",
            (status, day, reason, now_iso(), cycle["id"]),
        )
        _event(
            conn,
            int(cycle["id"]),
            status,
            from_status=str(cycle["status"]),
            to_status=status,
            on=day,
            detail=reason,
            actor=actor,
        )
        store.audit(conn, actor, f"cycle_{status}", "tank_cycle", code, reason)
    return get_cycle(store, code)


def fail_cycle(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _close_cycle(store, actor, code, "failed", reason=reason, on=on)


def abandon_cycle(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _close_cycle(store, actor, code, "abandoned", reason=reason, on=on)


def cycle_report(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    cycle = get_cycle(store, code)
    cycle["assessment"] = _assess(store, cycle, day)
    cycle["as_of"] = day
    cycle["stocking_allowed"] = cycle["status"] == "cycled"
    return cycle


def due_cycles(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Open cycles needing a test, stalled, or ready to evaluate."""
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for cycle in list_cycles(store):
        if cycle["status"] not in OPEN_STATUSES:
            continue
        assessment = _assess(store, cycle, day)
        reasons: list[str] = []
        last = assessment["last_test_on"]
        if last is None or days_between(str(last), day) > TEST_INTERVAL_DAYS:
            reasons.append("water test overdue")
        if assessment["stalled"]:
            reasons.append("stalled: no nitrite")
        if assessment["phase"] != cycle["status"]:
            reasons.append(f"readings show {assessment['phase']}; run evaluate")
        if reasons:
            row = dict(cycle)
            row["due_reasons"] = reasons
            row["assessment"] = assessment
            due.append(row)
    return due


def assert_stocking_allowed(
    store: Store,
    tank: Row,
    *,
    override_by: str | None = None,
    override_reason: str = "",
) -> Row | None:
    """Refuse stocking an uncycled tank; return the cycle if overridden.

    No cycle case (grandfathered tank) or a cycled latest case
    returns ``None``. Otherwise the only way through is an override
    by an active senior-keeper/manager with a reason; the caller
    records it with :func:`record_stocking_override` inside the same
    transaction that stocks the animals.
    """
    cycle = latest_cycle_for_tank(store, str(tank["code"]))
    if cycle is None or cycle["status"] == "cycled":
        return None
    if not override_by:
        raise ConflictError(
            f"tank {tank['code']} is not cycled (cycle {cycle['code']}"
            f" is {cycle['status']}); finish the nitrogen cycle or"
            " stock with a senior override (--cycle-override-by and"
            " --cycle-override-reason)",
            code="tank_not_cycled",
        )
    if not override_reason.strip():
        raise ValidationError("a cycle override needs a reason", code="reason_required")
    keeper = require_active_keeper(store, override_by, "override a tank cycle")
    if keeper["role"] not in SENIOR_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; overriding"
            " an uncycled tank needs a senior-keeper or manager",
            code="override_role_required",
        )
    return cycle


def record_stocking_override(
    store: Store,
    conn: sqlite3.Connection,
    cycle: Row,
    *,
    actor: str,
    override_by: str,
    override_reason: str,
    specimen_code: str,
) -> None:
    _event(
        conn,
        int(cycle["id"]),
        "stocking-override",
        from_status=str(cycle["status"]),
        to_status=str(cycle["status"]),
        on=today_iso(),
        detail=f"{specimen_code} stocked into uncycled tank"
        f" {cycle['tank_code']} on {override_by}'s authority:"
        f" {override_reason.strip()}",
        actor=actor,
    )
    store.audit(
        conn,
        actor,
        "cycle_override",
        "tank_cycle",
        str(cycle["code"]),
        f"{specimen_code} stocked uncycled; approved by {override_by}:"
        f" {override_reason.strip()}",
    )
