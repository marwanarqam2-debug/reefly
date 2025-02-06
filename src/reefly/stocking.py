"""What-if stocking simulator: try a tank composition before animals move.

Placement rules in :mod:`reefly.specimens` answer one animal at a
time, at the moment it is already being moved. Curators planning a
re-stock need the opposite: propose adding and removing whole groups,
see every consequence at once, and keep the proposal on file for
review -- without touching a single specimen row.

A scenario is a named set of add/remove changes against one tank.
Evaluating it projects the tank's composition (current live residents
plus the net changes) and checks the projection the way placement
would, but for the whole community at once:

* bioload against capacity (over capacity blocks; over 85% warns);
* every projected species against the tank's salinity class and
  temperature band, and the shared temperature/pH/salinity window
  left when all projected species' ranges are intersected -- an
  empty window blocks, a narrow one warns, because one heater drift
  then stresses somebody;
* recorded species incompatibilities inside the projection;
* minimum group sizes (a blocker, matching placement);
* temperament friction placement cannot see: aggressive species
  projected alongside peaceful ones, several territorial species
  sharing one tank, several aggressive conspecifics;
* removing more animals than the tank holds, stocking a tank that
  is in maintenance/decommissioned, and adding a threatened species
  (a warning to confirm permits, not a block).

Findings are stored with the evaluation snapshot, so an approved
scenario shows exactly what was reviewed. A scenario moves
draft -> evaluated -> approved/rejected (or archived); editing the
changes of an evaluated scenario drops it back to draft and clears
the snapshot, so approval can never ride on stale numbers. Approving
a blocked scenario is refused; approving a caution needs a reason.
``simulate`` runs the same projection ephemerally, saving nothing.
"""

from __future__ import annotations

import sqlite3

from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    date_or_today,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

STATUSES = ("draft", "evaluated", "approved", "rejected", "archived")
ACTIONS = ("add", "remove")
SEVERITIES = ("blocker", "warning", "info")
VERDICTS = ("ok", "caution", "blocked")
# Above this share of bioload capacity a projection still fits but
# leaves no room for growth or a rescue intake.
TIGHT_PERCENT = 85.0
# Shared-window widths below which the community is fragile.
NARROW = {"temperature_c": 1.0, "ph": 0.3, "salinity_ppt": 2.0}
THREATENED = ("vulnerable", "endangered", "critically-endangered", "extinct-in-wild")


def _scenario_row(store: Store, code: str) -> Row:
    code = validate_code(code, "scenario code")
    row = store.one("SELECT * FROM stocking_scenarios WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"stocking scenario {code} does not exist", code="scenario_not_found"
        )
    return row


def _residents(store: Store, tank_code: str) -> dict[str, int]:
    rows = store.all(
        "SELECT species_code, SUM(quantity) AS qty FROM specimens"
        " WHERE tank_code = ? AND status IN ('resident', 'quarantine')"
        " GROUP BY species_code",
        (tank_code,),
    )
    return {str(r["species_code"]): int(r["qty"]) for r in rows}


def _finding(
    severity: str, kind: str, detail: str, species_code: str | None = None
) -> Row:
    return {
        "severity": severity,
        "kind": kind,
        "species_code": species_code,
        "detail": detail,
    }


def _project(store: Store, tank: Row, changes: list[tuple[str, str, int]]) -> Row:
    """Project ``changes`` onto ``tank``; pure read, mutates nothing."""
    current = _residents(store, str(tank["code"]))
    projected = dict(current)
    findings: list[Row] = []
    added: set[str] = set()
    for species_code, action, quantity in changes:
        if action == "add":
            projected[species_code] = projected.get(species_code, 0) + quantity
            added.add(species_code)
        else:
            held = projected.get(species_code, 0)
            if quantity > held:
                findings.append(
                    _finding(
                        "blocker",
                        "remove-exceeds-held",
                        f"removing {quantity} x {species_code} but tank"
                        f" {tank['code']} holds {held}",
                        species_code,
                    )
                )
            projected[species_code] = max(0, held - quantity)
    projected = {code: qty for code, qty in projected.items() if qty > 0}

    profiles = {
        code: species_mod.get_species(store, code) for code in sorted(projected)
    }
    current_bioload = round(
        sum(
            float(species_mod.get_species(store, code)["bioload_kg"]) * qty
            for code, qty in current.items()
        ),
        3,
    )
    projected_bioload = round(
        sum(float(p["bioload_kg"]) * projected[code] for code, p in profiles.items()),
        3,
    )
    capacity = float(tank["bioload_capacity_kg"])
    load_percent = percent(projected_bioload, capacity)

    if tank["status"] in ("maintenance", "decommissioned"):
        findings.append(
            _finding(
                "blocker",
                "tank-status",
                f"tank {tank['code']} is {tank['status']}; it cannot"
                " be stocked until it returns to service",
            )
        )
    elif tank["status"] == "quarantine":
        findings.append(
            _finding(
                "warning",
                "tank-status",
                f"tank {tank['code']} is a quarantine tank; a display"
                " stocking plan here would mix intakes with residents",
            )
        )
    if projected_bioload > capacity:
        findings.append(
            _finding(
                "blocker",
                "bioload-over-capacity",
                f"projected bioload {projected_bioload:g} kg exceeds"
                f" capacity {capacity:g} kg ({load_percent:g}%)",
            )
        )
    elif load_percent > TIGHT_PERCENT:
        findings.append(
            _finding(
                "warning",
                "bioload-tight",
                f"projected bioload {projected_bioload:g} kg is"
                f" {load_percent:g}% of capacity {capacity:g} kg;"
                " little room for growth or intakes",
            )
        )
    if not projected:
        findings.append(
            _finding(
                "info",
                "empty-tank",
                f"projection leaves tank {tank['code']} empty",
            )
        )

    for code, profile in profiles.items():
        qty = projected[code]
        for problem in species_mod.check_tank_fit(profile, tank):
            findings.append(_finding("blocker", "tank-fit", f"{code}: {problem}", code))
        if qty < int(profile["min_group_size"]):
            findings.append(
                _finding(
                    "blocker",
                    "min-group-size",
                    f"{code} would number {qty}, below its minimum"
                    f" group size {profile['min_group_size']}",
                    code,
                )
            )
        if code in added and profile["conservation_status"] in THREATENED:
            findings.append(
                _finding(
                    "warning",
                    "threatened-species",
                    f"{code} is {profile['conservation_status']};"
                    " confirm permits and a breeding/loan agreement"
                    " before acquiring",
                    code,
                )
            )
        if (
            float(profile["adult_size_cm"]) >= 100
            and float(tank["volume_litres"]) < 50_000
        ):
            findings.append(
                _finding(
                    "warning",
                    "adult-size-volume",
                    f"{code} reaches {profile['adult_size_cm']:g} cm as"
                    f" an adult in a {float(tank['volume_litres']):g} L"
                    " tank; confirm swimming/turning room",
                    code,
                )
            )

    codes = sorted(profiles)
    for index, first in enumerate(codes):
        for second in codes[index + 1 :]:
            reason = species_mod.are_incompatible(store, first, second)
            if reason is not None:
                findings.append(
                    _finding(
                        "blocker",
                        "incompatible",
                        f"{first} and {second} must not share a tank"
                        + (f": {reason}" if reason else ""),
                        first,
                    )
                )

    temperaments = {code: str(p["temperament"]) for code, p in profiles.items()}
    aggressive = [c for c, t in temperaments.items() if t == "aggressive"]
    peaceful = [c for c, t in temperaments.items() if t == "peaceful"]
    territorial = [c for c, t in temperaments.items() if t == "territorial"]
    if aggressive and peaceful:
        findings.append(
            _finding(
                "warning",
                "temperament-mix",
                f"aggressive {', '.join(aggressive)} projected with"
                f" peaceful {', '.join(peaceful)}; expect chasing and"
                " feeding competition",
            )
        )
    if len(territorial) > 1:
        findings.append(
            _finding(
                "warning",
                "territorial-crowding",
                f"territorial species {', '.join(territorial)} share"
                " one tank; each needs a defensible territory",
            )
        )
    for code in aggressive:
        if projected[code] > 1:
            findings.append(
                _finding(
                    "warning",
                    "aggressive-conspecifics",
                    f"{projected[code]} x aggressive {code}; conspecific"
                    " aggression is likely without visual barriers",
                    code,
                )
            )

    windows: dict[str, list[float] | None] = {}
    if profiles:
        spans = {
            "temperature_c": (
                max(
                    [float(tank["temp_min_c"])]
                    + [float(p["temp_min_c"]) for p in profiles.values()]
                ),
                min(
                    [float(tank["temp_max_c"])]
                    + [float(p["temp_max_c"]) for p in profiles.values()]
                ),
            ),
            "ph": (
                max(float(p["ph_min"]) for p in profiles.values()),
                min(float(p["ph_max"]) for p in profiles.values()),
            ),
            "salinity_ppt": (
                max(float(p["salinity_min_ppt"]) for p in profiles.values()),
                min(float(p["salinity_max_ppt"]) for p in profiles.values()),
            ),
        }
        for name, (low, high) in spans.items():
            if low > high:
                windows[name] = None
                findings.append(
                    _finding(
                        "blocker",
                        "parameter-window-empty",
                        f"no shared {name} window: the projection needs"
                        f" at least {low:g} and at most {high:g} at once",
                    )
                )
            else:
                windows[name] = [round(low, 3), round(high, 3)]
                if high - low < NARROW[name]:
                    findings.append(
                        _finding(
                            "warning",
                            "parameter-window-narrow",
                            f"shared {name} window is only"
                            f" {low:g}-{high:g}; small drift stresses"
                            " part of the community",
                        )
                    )

    order = {"blocker": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order[str(f["severity"])], str(f["kind"])))
    blockers = sum(1 for f in findings if f["severity"] == "blocker")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    verdict = "blocked" if blockers else "caution" if warnings else "ok"
    return {
        "tank_code": tank["code"],
        "current": [
            {"species_code": code, "quantity": current[code]}
            for code in sorted(current)
        ],
        "projected": [
            {
                "species_code": code,
                "common_name": profiles[code]["common_name"],
                "quantity": projected[code],
                "bioload_kg": round(
                    float(profiles[code]["bioload_kg"]) * projected[code], 3
                ),
            }
            for code in codes
        ],
        "current_bioload_kg": current_bioload,
        "projected_bioload_kg": projected_bioload,
        "bioload_capacity_kg": capacity,
        "bioload_percent": load_percent,
        "bioload_headroom_kg": round(capacity - projected_bioload, 3),
        "projected_count": sum(projected.values()),
        "windows": windows,
        "findings": findings,
        "blocker_count": blockers,
        "warning_count": warnings,
        "verdict": verdict,
    }


def simulate(
    store: Store,
    tank_code: str,
    changes: list[tuple[str, str, int]],
) -> Row:
    """Ephemeral projection: same rules as evaluation, nothing saved."""
    tank = tanks_mod.get_tank(store, tank_code)
    parsed: list[tuple[str, str, int]] = []
    for species_code, action, quantity in changes:
        species = species_mod.get_species(store, species_code)
        parsed.append(
            (
                str(species["code"]),
                validate_choice(action, ACTIONS, "action"),
                validate_int(quantity, "quantity", minimum=1, maximum=100_000),
            )
        )
    result = _project(store, tank, parsed)
    result["changes"] = [
        {"species_code": s, "action": a, "quantity": q} for s, a, q in parsed
    ]
    return result


def create_scenario(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    title: str,
    notes: str = "",
) -> Row:
    code = validate_code(code, "scenario code")
    title = validate_text(title, "title")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if conn.execute(
            "SELECT 1 FROM stocking_scenarios WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"stocking scenario {code} already exists", code="duplicate"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO stocking_scenarios (code, tank_code, title,"
            " status, created_by, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'draft', ?, ?, ?, ?)",
            (code, tank["code"], title, actor, notes, stamp, stamp),
        )
        store.audit(
            conn, actor, "create", "stocking_scenario", code, f"tank {tank['code']}"
        )
    return get_scenario(store, code)


def _editable(store: Store, code: str) -> Row:
    scenario = _scenario_row(store, code)
    if scenario["status"] not in ("draft", "evaluated"):
        raise ConflictError(
            f"scenario {scenario['code']} is {scenario['status']};"
            " its changes are frozen",
            code="scenario_frozen",
        )
    return scenario


def _invalidate(conn: sqlite3.Connection, scenario: Row) -> None:
    """Editing an evaluated scenario returns it to draft, snapshot gone."""
    if scenario["status"] == "evaluated":
        conn.execute(
            "UPDATE stocking_scenarios SET status = 'draft', verdict = NULL,"
            " current_bioload_kg = NULL, projected_bioload_kg = NULL,"
            " projected_count = NULL, blocker_count = NULL,"
            " warning_count = NULL, evaluated_on = NULL, updated_at = ?"
            " WHERE id = ?",
            (now_iso(), scenario["id"]),
        )
        conn.execute(
            "DELETE FROM stocking_findings WHERE scenario_id = ?",
            (scenario["id"],),
        )


def add_change(
    store: Store,
    actor: str,
    code: str,
    species_code: str,
    action: str,
    quantity: int,
    *,
    notes: str = "",
) -> Row:
    action = validate_choice(action, ACTIONS, "action")
    quantity = validate_int(quantity, "quantity", minimum=1, maximum=100_000)
    notes = optional_text(notes, "notes", max_len=300)
    with store.mutate(actor) as conn:
        scenario = _editable(store, code)
        species = species_mod.get_species(store, species_code)
        existing = conn.execute(
            "SELECT id, quantity FROM stocking_changes"
            " WHERE scenario_id = ? AND species_code = ? AND action = ?",
            (scenario["id"], species["code"], action),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE stocking_changes SET quantity = quantity + ?" " WHERE id = ?",
                (quantity, existing[0]),
            )
        else:
            conn.execute(
                "INSERT INTO stocking_changes (scenario_id, species_code,"
                " action, quantity, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (scenario["id"], species["code"], action, quantity, notes, now_iso()),
            )
        _invalidate(conn, scenario)
        store.audit(
            conn,
            actor,
            "stocking_change",
            "stocking_scenario",
            str(scenario["code"]),
            f"{action} {quantity} x {species['code']}",
        )
    return get_scenario(store, code)


def remove_change(
    store: Store, actor: str, code: str, species_code: str, action: str
) -> Row:
    action = validate_choice(action, ACTIONS, "action")
    with store.mutate(actor) as conn:
        scenario = _editable(store, code)
        species = species_mod.get_species(store, species_code)
        cursor = conn.execute(
            "DELETE FROM stocking_changes WHERE scenario_id = ?"
            " AND species_code = ? AND action = ?",
            (scenario["id"], species["code"], action),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"scenario {scenario['code']} has no {action} change"
                f" for {species['code']}",
                code="change_not_found",
            )
        _invalidate(conn, scenario)
        store.audit(
            conn,
            actor,
            "stocking_change_remove",
            "stocking_scenario",
            str(scenario["code"]),
            f"drop {action} {species['code']}",
        )
    return get_scenario(store, code)


def _changes(store: Store, scenario_id: int) -> list[Row]:
    return store.all(
        "SELECT c.*, s.common_name FROM stocking_changes c"
        " JOIN species s ON s.code = c.species_code"
        " WHERE c.scenario_id = ? ORDER BY c.action, c.species_code",
        (scenario_id,),
    )


def get_scenario(store: Store, code: str) -> Row:
    scenario = _scenario_row(store, code)
    scenario["changes"] = _changes(store, int(scenario["id"]))
    scenario["findings"] = store.all(
        "SELECT * FROM stocking_findings WHERE scenario_id = ?"
        " ORDER BY CASE severity WHEN 'blocker' THEN 0"
        " WHEN 'warning' THEN 1 ELSE 2 END, kind, id",
        (scenario["id"],),
    )
    return scenario


def list_scenarios(
    store: Store,
    *,
    tank_code: str | None = None,
    status: str | None = None,
    verdict: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("sc.tank_code = ?")
        params.append(str(tanks_mod.get_tank(store, tank_code)["code"]))
    if status is not None:
        clauses.append("sc.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if verdict is not None:
        clauses.append("sc.verdict = ?")
        params.append(validate_choice(verdict, VERDICTS, "verdict"))
    sql = (
        "SELECT sc.*, COUNT(c.id) AS change_count"
        " FROM stocking_scenarios sc"
        " LEFT JOIN stocking_changes c ON c.scenario_id = sc.id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY sc.id ORDER BY sc.created_at DESC, sc.code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["change_count"] = int(row["change_count"])
    return rows


def evaluate_scenario(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "an evaluation cannot be dated in the future", code="evaluated_in_future"
        )
    with store.mutate(actor) as conn:
        scenario = _editable(store, code)
        changes = _changes(store, int(scenario["id"]))
        if not changes:
            raise ConflictError(
                f"scenario {scenario['code']} has no changes to evaluate",
                code="no_changes",
            )
        tank = tanks_mod.get_tank(store, str(scenario["tank_code"]))
        result = _project(
            store,
            tank,
            [
                (str(c["species_code"]), str(c["action"]), int(c["quantity"]))
                for c in changes
            ],
        )
        conn.execute(
            "DELETE FROM stocking_findings WHERE scenario_id = ?",
            (scenario["id"],),
        )
        for finding in result["findings"]:
            conn.execute(
                "INSERT INTO stocking_findings (scenario_id, severity,"
                " kind, species_code, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    scenario["id"],
                    finding["severity"],
                    finding["kind"],
                    finding["species_code"],
                    finding["detail"],
                    now_iso(),
                ),
            )
        conn.execute(
            "UPDATE stocking_scenarios SET status = 'evaluated',"
            " verdict = ?, current_bioload_kg = ?,"
            " projected_bioload_kg = ?, projected_count = ?,"
            " blocker_count = ?, warning_count = ?, evaluated_on = ?,"
            " updated_at = ? WHERE id = ?",
            (
                result["verdict"],
                result["current_bioload_kg"],
                result["projected_bioload_kg"],
                result["projected_count"],
                result["blocker_count"],
                result["warning_count"],
                day,
                now_iso(),
                scenario["id"],
            ),
        )
        store.audit(
            conn,
            actor,
            "stocking_evaluate",
            "stocking_scenario",
            str(scenario["code"]),
            f"verdict {result['verdict']}: {result['blocker_count']}"
            f" blockers, {result['warning_count']} warnings,"
            f" projected {result['projected_bioload_kg']:g} kg",
        )
    evaluated = get_scenario(store, code)
    evaluated["projection"] = result
    return evaluated


def decide_scenario(
    store: Store,
    actor: str,
    code: str,
    decision: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    decision = validate_choice(decision, ("approved", "rejected"), "decision")
    reason = optional_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        scenario = _scenario_row(store, code)
        if scenario["status"] != "evaluated":
            raise ConflictError(
                f"scenario {scenario['code']} is {scenario['status']};"
                " only an evaluated scenario can be decided",
                code="not_evaluated",
            )
        if decision == "approved" and scenario["verdict"] == "blocked":
            raise ConflictError(
                f"scenario {scenario['code']} is blocked by"
                f" {scenario['blocker_count']} finding(s); fix the"
                " projection and re-evaluate instead of approving it",
                code="scenario_blocked",
            )
        if decision == "approved" and scenario["verdict"] == "caution" and not reason:
            raise ValidationError(
                "approving a caution verdict needs a reason naming"
                " how the warnings will be handled",
                code="reason_required",
            )
        if decision == "rejected" and not reason:
            raise ValidationError(
                "rejecting a scenario needs a reason", code="reason_required"
            )
        conn.execute(
            "UPDATE stocking_scenarios SET status = ?, decided_by = ?,"
            " decided_on = ?, decision_reason = ?, updated_at = ?"
            " WHERE id = ?",
            (decision, actor, day, reason, now_iso(), scenario["id"]),
        )
        store.audit(
            conn,
            actor,
            "stocking_decision",
            "stocking_scenario",
            str(scenario["code"]),
            f"{decision} (verdict {scenario['verdict']})"
            + (f": {reason}" if reason else ""),
        )
    return get_scenario(store, code)


def archive_scenario(store: Store, actor: str, code: str) -> Row:
    with store.mutate(actor) as conn:
        scenario = _scenario_row(store, code)
        if scenario["status"] == "archived":
            raise ConflictError(
                f"scenario {scenario['code']} is already archived",
                code="no_change",
            )
        conn.execute(
            "UPDATE stocking_scenarios SET status = 'archived',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), scenario["id"]),
        )
        store.audit(
            conn,
            actor,
            "stocking_archive",
            "stocking_scenario",
            str(scenario["code"]),
            f"was {scenario['status']}",
        )
    return get_scenario(store, code)


def compare_scenarios(store: Store, code_a: str, code_b: str) -> Row:
    """Side-by-side deltas for two evaluated scenarios on one tank."""
    first = _scenario_row(store, code_a)
    second = _scenario_row(store, code_b)
    if first["tank_code"] != second["tank_code"]:
        raise ConflictError(
            f"scenarios {first['code']} and {second['code']} target"
            " different tanks and cannot be compared",
            code="different_tanks",
        )
    for scenario in (first, second):
        if scenario["verdict"] is None:
            raise ConflictError(
                f"scenario {scenario['code']} has not been evaluated",
                code="not_evaluated",
            )
    tank = tanks_mod.get_tank(store, str(first["tank_code"]))

    def summary(scenario: Row) -> Row:
        return {
            "code": scenario["code"],
            "status": scenario["status"],
            "verdict": scenario["verdict"],
            "projected_bioload_kg": scenario["projected_bioload_kg"],
            "bioload_percent": percent(
                float(scenario["projected_bioload_kg"]),
                float(tank["bioload_capacity_kg"]),
            ),
            "projected_count": scenario["projected_count"],
            "blocker_count": scenario["blocker_count"],
            "warning_count": scenario["warning_count"],
        }

    a, b = summary(first), summary(second)
    return {
        "tank_code": first["tank_code"],
        "a": a,
        "b": b,
        "bioload_delta_kg": round(
            float(b["projected_bioload_kg"]) - float(a["projected_bioload_kg"]), 3
        ),
        "count_delta": int(b["projected_count"]) - int(a["projected_count"]),
    }


def stocking_report(store: Store) -> Row:
    scenarios = list_scenarios(store)
    by_status: dict[str, int] = {}
    by_verdict: dict[str, int] = {}
    for scenario in scenarios:
        by_status[str(scenario["status"])] = (
            by_status.get(str(scenario["status"]), 0) + 1
        )
        if scenario["verdict"]:
            by_verdict[str(scenario["verdict"])] = (
                by_verdict.get(str(scenario["verdict"]), 0) + 1
            )
    return {
        "scenarios": len(scenarios),
        "by_status": by_status,
        "by_verdict": by_verdict,
        "awaiting_decision": [
            s["code"] for s in scenarios if s["status"] == "evaluated"
        ],
        "recent": scenarios[:10],
    }
