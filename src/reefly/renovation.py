"""Habitat renovation and decant projects.

Refurbishing a live habitat is the riskiest routine operation an
aquarium runs: every resident must be caught, held somewhere safe for
weeks, and returned to water that has been proven stable again. This
module makes that a project with gates instead of a whiteboard:

* A project moves ``planned -> decanting -> works -> recommissioning
  -> restocking -> complete`` (or ``cancelled``). One live project per
  tank; the tank itself goes to ``maintenance`` for the works and only
  returns to ``active`` when restocking is allowed.
* Work phases are ordered, may depend on an earlier phase, carry an
  owner and a slice of the budget, and surface overdue. A phase kind
  belongs to a project stage: decant phases run while decanting,
  works phases during works, and so on.
* The decant plan names a holding tank for every resident specimen or
  group before decanting may start. Planning and moving reuse the
  placement rules (species/tank fit, incompatibility, bioload,
  minimum group size) and biosecurity transfer restrictions, and
  planning accounts cumulatively for animals already promised to the
  same holding tank, so two planned moves cannot jointly overfill it.
* Works cannot start while any animal remains in the tank.
* Recommissioning is earned from water chemistry: the latest test
  since recommissioning began must be recent, inside generic
  husbandry bands, and inside the temperature/pH/salinity ranges of
  every species waiting to return, with no critical alert open.
  Restocking requires a passing check no more than a week old.
* Money is integer cents. Commitments may not exceed the budget;
  spending against a commitment may not exceed it; spending past the
  whole budget needs a named override reason.
* Completion refuses open phases and unreturned animals unless a
  waiver reason is recorded, which marks the stragglers waived.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import get_keeper
from reefly.specimens import check_placement, get_specimen
from reefly.store import Row, Store, require_row
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import money_cents

PROJECT_KINDS = (
    "refurbishment",
    "retheme",
    "life-support",
    "structural",
    "substrate",
    "other",
)
PROJECT_STATUSES = (
    "planned",
    "decanting",
    "works",
    "recommissioning",
    "restocking",
    "complete",
    "cancelled",
)
LIVE_STATUSES = PROJECT_STATUSES[:-2]
PHASE_KINDS = ("decant", "works", "recommissioning", "restocking", "other")
PHASE_STATUSES = ("pending", "in-progress", "done", "skipped", "cancelled")
MOVE_STATUSES = ("planned", "moved", "returned", "waived", "cancelled")
COST_KINDS = ("committed", "spent")
COST_CATEGORIES = (
    "contractor",
    "materials",
    "life-support",
    "animals",
    "fees",
    "other",
)
# Which project stage each phase kind belongs to.
_PHASE_STAGE = {
    "decant": "decanting",
    "works": "works",
    "recommissioning": "recommissioning",
    "restocking": "restocking",
}
# A passing recommissioning check goes stale after this many days.
CHECK_FRESH_DAYS = 7
# Generic husbandry bands a recommissioned tank must satisfy. These
# mirror the warning thresholds in water.py: a tank being handed back
# to animals should not merely avoid critical alerts, it should be
# clean.
_GATE_BANDS = {
    "ammonia_mg_l": ("ammonia", None, 0.02),
    "nitrite_mg_l": ("nitrite", None, 0.05),
    "nitrate_mg_l": ("nitrate", None, 40.0),
    "dissolved_oxygen_mg_l": ("dissolved oxygen", 5.0, None),
}


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _days_between(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _residents(store: Store, tank_code: str) -> list[Row]:
    return store.all(
        "SELECT * FROM specimens WHERE tank_code = ?"
        " AND status IN ('resident', 'quarantine') ORDER BY code",
        (tank_code,),
    )


def _cost_totals(store: Store, project_code: str) -> tuple[int, int]:
    row = require_row(
        store.one(
            "SELECT COALESCE(SUM(CASE WHEN entry_kind = 'committed'"
            " THEN amount_cents END), 0) AS committed,"
            " COALESCE(SUM(CASE WHEN entry_kind = 'spent'"
            " THEN amount_cents END), 0) AS spent"
            " FROM renovation_costs WHERE project_code = ?",
            (project_code,),
        )
    )
    return int(row["committed"]), int(row["spent"])


def _project_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    code = str(row["code"])
    committed, spent = _cost_totals(store, code)
    budget = int(row["budget_cents"])
    row["committed_cents"] = committed
    row["spent_cents"] = spent
    row["budget_remaining_cents"] = budget - spent
    row["uncommitted_cents"] = budget - committed
    row["spent_percent"] = percent(spent, budget)
    row["over_budget"] = bool(budget and spent > budget)
    phases = list_phases(store, code)
    row["phases"] = phases
    row["phase_count"] = len(phases)
    row["open_phase_count"] = sum(
        1 for p in phases if p["status"] in ("pending", "in-progress")
    )
    reference = as_of or today_iso()
    row["overdue_phase_count"] = sum(
        1
        for p in phases
        if p["status"] in ("pending", "in-progress")
        and p["planned_due_on"]
        and str(p["planned_due_on"]) < reference
        and row["status"] in LIVE_STATUSES
    )
    moves = list_decant_moves(store, code)
    row["decant_moves"] = moves
    row["decant_total"] = len(moves)
    row["decant_moved"] = sum(1 for m in moves if m["status"] == "moved")
    row["decant_returned"] = sum(1 for m in moves if m["status"] == "returned")
    row["decant_outstanding"] = sum(
        1 for m in moves if m["status"] in ("planned", "moved")
    )
    row["residents_remaining"] = tanks_mod.resident_count(store, str(row["tank_code"]))
    latest = store.one(
        "SELECT * FROM recommissioning_checks WHERE project_code = ?"
        " ORDER BY checked_on DESC, id DESC LIMIT 1",
        (code,),
    )
    row["latest_check"] = latest
    row["recommissioning_passed"] = bool(latest and latest["outcome"] == "pass")
    if row["status"] in LIVE_STATUSES:
        row["days_to_planned_end"] = _days_between(
            reference, str(row["planned_end_on"])
        )
    return row


def get_project(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "project code")
    row = store.one("SELECT * FROM renovation_projects WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"renovation project {code} does not exist",
            code="project_not_found",
        )
    return _project_extras(store, row, as_of=as_of)


def _raw_project(store: Store, code: str) -> Row:
    code = validate_code(code, "project code")
    row = store.one("SELECT * FROM renovation_projects WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"renovation project {code} does not exist",
            code="project_not_found",
        )
    return row


def create_project(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    title: str,
    kind: str = "refurbishment",
    budget: str | None = None,
    planned_start_on: str | None = None,
    planned_end_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "project code")
    title = validate_text(title, "title")
    kind = validate_choice(kind, PROJECT_KINDS, "kind")
    budget_cents = money_cents(budget, "budget", default=0)
    start = _date_or_today(planned_start_on, "planned_start_on")
    end = parse_date(planned_end_on, "planned_end_on") if planned_end_on else start
    if end < start:
        raise ValidationError(
            "planned_end_on is before planned_start_on", code="invalid_range"
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned; there is no"
                " habitat left to renovate",
                code="tank_decommissioned",
            )
        if conn.execute(
            "SELECT 1 FROM renovation_projects WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"renovation project {code} already exists", code="duplicate"
            )
        live = conn.execute(
            "SELECT code FROM renovation_projects WHERE tank_code = ?"
            " AND status IN ('planned', 'decanting', 'works',"
            " 'recommissioning', 'restocking')",
            (tank["code"],),
        ).fetchone()
        if live:
            raise ConflictError(
                f"tank {tank['code']} already has live renovation"
                f" project {live[0]}",
                code="project_exists_for_tank",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO renovation_projects (code, tank_code, title,"
            " kind, status, budget_cents, planned_start_on,"
            " planned_end_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                title,
                kind,
                budget_cents,
                start,
                end,
                notes,
                stamp,
                stamp,
            ),
        )
        residents = tanks_mod.resident_count(store, str(tank["code"]))
        store.audit(
            conn,
            actor,
            "create",
            "renovation_project",
            code,
            f"{kind} of {tank['code']}; {residents} residents to decant",
        )
    return get_project(store, code)


def list_projects(
    store: Store,
    *,
    status: str | None = None,
    tank_code: str | None = None,
    live_only: bool = False,
    as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM renovation_projects WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, PROJECT_STATUSES, "status"))
    if tank_code:
        sql += " AND tank_code = ?"
        params.append(validate_code(tank_code, "tank code"))
    if live_only:
        sql += (
            " AND status IN ('planned', 'decanting', 'works',"
            " 'recommissioning', 'restocking')"
        )
    sql += " ORDER BY planned_end_on, code"
    return [
        _project_extras(store, row, as_of=as_of)
        for row in store.all(sql, tuple(params))
    ]


# -- phases -------------------------------------------------------------------


def _phase_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    totals = require_row(
        store.one(
            "SELECT COALESCE(SUM(CASE WHEN entry_kind = 'committed'"
            " THEN amount_cents END), 0) AS committed,"
            " COALESCE(SUM(CASE WHEN entry_kind = 'spent'"
            " THEN amount_cents END), 0) AS spent"
            " FROM renovation_costs WHERE phase_id = ?",
            (row["id"],),
        )
    )
    row["committed_cents"] = int(totals["committed"])
    row["spent_cents"] = int(totals["spent"])
    if row["depends_on_phase_id"]:
        dependency = store.one(
            "SELECT seq, title, status FROM renovation_phases WHERE id = ?",
            (row["depends_on_phase_id"],),
        )
        row["depends_on"] = dependency
    else:
        row["depends_on"] = None
    return row


def get_phase(store: Store, phase_id: int) -> Row:
    phase_id = validate_int(phase_id, "phase_id", minimum=1)
    row = store.one("SELECT * FROM renovation_phases WHERE id = ?", (phase_id,))
    if row is None:
        raise NotFoundError(
            f"renovation phase {phase_id} does not exist",
            code="phase_not_found",
        )
    return _phase_extras(store, row)


def list_phases(store: Store, project_code: str) -> list[Row]:
    project = _raw_project(store, project_code)
    return [
        _phase_extras(store, row)
        for row in store.all(
            "SELECT * FROM renovation_phases WHERE project_code = ?" " ORDER BY seq",
            (project["code"],),
        )
    ]


def add_phase(
    store: Store,
    actor: str,
    project_code: str,
    *,
    seq: int,
    title: str,
    kind: str = "works",
    depends_on_seq: int | None = None,
    owner_keeper_code: str | None = None,
    budget: str | None = None,
    planned_start_on: str | None = None,
    planned_due_on: str | None = None,
    notes: str = "",
) -> Row:
    seq = validate_int(seq, "seq", minimum=1, maximum=1000)
    title = validate_text(title, "title")
    kind = validate_choice(kind, PHASE_KINDS, "kind")
    budget_cents = money_cents(budget, "budget", default=0)
    start = (
        parse_date(planned_start_on, "planned_start_on") if planned_start_on else None
    )
    due = parse_date(planned_due_on, "planned_due_on") if planned_due_on else None
    if start and due and due < start:
        raise ValidationError(
            "planned_due_on is before planned_start_on", code="invalid_range"
        )
    if depends_on_seq is not None:
        depends_on_seq = validate_int(depends_on_seq, "depends_on_seq", minimum=1)
        if depends_on_seq >= seq:
            raise ValidationError(
                "a phase can only depend on an earlier phase",
                code="invalid_dependency",
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        if project["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " phases can no longer be added",
                code="project_closed",
            )
        owner = get_keeper(store, owner_keeper_code) if owner_keeper_code else None
        dependency_id = None
        if depends_on_seq is not None:
            dependency = conn.execute(
                "SELECT id FROM renovation_phases WHERE project_code = ?"
                " AND seq = ?",
                (project["code"], depends_on_seq),
            ).fetchone()
            if dependency is None:
                raise NotFoundError(
                    f"project {project['code']} has no phase"
                    f" {depends_on_seq} to depend on",
                    code="phase_not_found",
                )
            dependency_id = int(dependency[0])
        if conn.execute(
            "SELECT 1 FROM renovation_phases WHERE project_code = ?" " AND seq = ?",
            (project["code"], seq),
        ).fetchone():
            raise ConflictError(
                f"project {project['code']} already has a phase {seq}",
                code="duplicate_phase",
            )
        if budget_cents and int(project["budget_cents"]):
            allocated = int(
                conn.execute(
                    "SELECT COALESCE(SUM(budget_cents), 0)"
                    " FROM renovation_phases WHERE project_code = ?"
                    " AND status != 'cancelled'",
                    (project["code"],),
                ).fetchone()[0]
            )
            if allocated + budget_cents > int(project["budget_cents"]):
                raise ConflictError(
                    f"phase budgets would reach {allocated + budget_cents}"
                    f" cents over the project budget of"
                    f" {project['budget_cents']} cents",
                    code="phase_budget_exceeds_project",
                )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO renovation_phases (project_code, seq, title,"
            " kind, status, depends_on_phase_id, owner_keeper_code,"
            " budget_cents, planned_start_on, planned_due_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                seq,
                title,
                kind,
                dependency_id,
                owner["code"] if owner else None,
                budget_cents,
                start,
                due,
                notes,
                stamp,
                stamp,
            ),
        )
        phase_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "add-phase",
            "renovation_project",
            str(project["code"]),
            f"phase {seq} ({kind}): {title}",
        )
    return get_phase(store, phase_id)


def _require_live(project: Row, what: str) -> None:
    if project["status"] not in LIVE_STATUSES:
        raise ConflictError(
            f"project {project['code']} is {project['status']} and" f" cannot {what}",
            code="project_closed",
        )


def _set_phase_status(
    store: Store,
    actor: str,
    phase_id: int,
    new_status: str,
    *,
    on: str | None,
    reason: str,
    notes: str,
) -> Row:
    day = _date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        phase = get_phase(store, phase_id)
        project = _raw_project(store, str(phase["project_code"]))
        _require_live(project, "change phases")
        current = str(phase["status"])
        allowed = {
            "in-progress": ("pending",),
            "done": ("in-progress",),
            "skipped": ("pending", "in-progress"),
            "cancelled": ("pending", "in-progress"),
        }[new_status]
        if current not in allowed:
            raise ConflictError(
                f"phase {phase['seq']} is {current} and cannot become" f" {new_status}",
                code="invalid_phase_transition",
            )
        stage = _PHASE_STAGE.get(str(phase["kind"]))
        if (
            new_status == "in-progress"
            and stage is not None
            and project["status"] != stage
        ):
            raise ConflictError(
                f"a {phase['kind']} phase runs while the project is"
                f" {stage}; project {project['code']} is"
                f" {project['status']}",
                code="wrong_project_stage",
            )
        if new_status in ("in-progress", "done") and phase["depends_on_phase_id"]:
            dependency = require_row(
                store.one(
                    "SELECT seq, status FROM renovation_phases WHERE id = ?",
                    (phase["depends_on_phase_id"],),
                )
            )
            if dependency["status"] not in ("done", "skipped"):
                raise ConflictError(
                    f"phase {phase['seq']} depends on phase"
                    f" {dependency['seq']}, which is"
                    f" {dependency['status']}",
                    code="dependency_open",
                )
        if new_status == "skipped" and not reason:
            raise ValidationError(
                "skipping a phase needs a reason", code="reason_required"
            )
        if (
            new_status == "done"
            and phase["started_on"]
            and day < str(phase["started_on"])
        ):
            raise ValidationError(
                "a phase cannot finish before it started",
                code="invalid_range",
            )
        conn.execute(
            "UPDATE renovation_phases SET status = ?,"
            " started_on = CASE WHEN ? = 'in-progress'"
            " THEN ? ELSE started_on END,"
            " completed_on = CASE WHEN ? IN ('done', 'skipped',"
            " 'cancelled') THEN ? ELSE completed_on END,"
            " skip_reason = CASE WHEN ? = 'skipped' THEN ?"
            " ELSE skip_reason END,"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (
                new_status,
                new_status,
                day,
                new_status,
                day,
                new_status,
                reason,
                notes,
                notes,
                now_iso(),
                phase["id"],
            ),
        )
        store.audit(
            conn,
            actor,
            f"phase-{new_status}",
            "renovation_project",
            str(project["code"]),
            f"phase {phase['seq']} {phase['title']}"
            + (f": {reason}" if reason else ""),
        )
    return get_phase(store, phase_id)


def start_phase(
    store: Store, actor: str, phase_id: int, *, on: str | None = None
) -> Row:
    return _set_phase_status(
        store, actor, phase_id, "in-progress", on=on, reason="", notes=""
    )


def complete_phase(
    store: Store,
    actor: str,
    phase_id: int,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    return _set_phase_status(
        store, actor, phase_id, "done", on=on, reason="", notes=notes
    )


def skip_phase(
    store: Store,
    actor: str,
    phase_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _set_phase_status(
        store, actor, phase_id, "skipped", on=on, reason=reason, notes=""
    )


def overdue_phases(store: Store, *, as_of: str | None = None) -> list[Row]:
    reference = _date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT ph.*, pr.tank_code, pr.status AS project_status"
        " FROM renovation_phases ph"
        " JOIN renovation_projects pr ON pr.code = ph.project_code"
        " WHERE ph.status IN ('pending', 'in-progress')"
        " AND ph.planned_due_on IS NOT NULL AND ph.planned_due_on < ?"
        " AND pr.status IN ('planned', 'decanting', 'works',"
        " 'recommissioning', 'restocking')"
        " ORDER BY ph.planned_due_on, ph.project_code, ph.seq",
        (reference,),
    )
    for row in rows:
        row["days_overdue"] = _days_between(str(row["planned_due_on"]), reference)
    return rows


# -- decant plan and moves ----------------------------------------------------


def _check_holding_plan(
    store: Store,
    project: Row,
    specimen: Row,
    holding: Row,
) -> None:
    """Placement check that also counts animals already promised here.

    ``check_placement`` sees the holding tank as it is now. Animals
    with a planned (not yet executed) decant move into the same tank
    are not residents yet, so without this overlay two plans could
    each pass and jointly overfill the tank or pair incompatible
    species. Moved animals are already residents and are counted by
    ``check_placement`` itself.
    """
    species = species_mod.get_species(store, str(specimen["species_code"]))
    check_placement(
        store,
        species,
        holding,
        int(specimen["quantity"]),
        exclude_specimen=str(specimen["code"]),
    )
    promised = store.all(
        "SELECT dm.specimen_code, sp.species_code, sp.quantity,"
        " s.bioload_kg FROM decant_moves dm"
        " JOIN specimens sp ON sp.code = dm.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE dm.holding_tank_code = ? AND dm.status = 'planned'"
        " AND dm.specimen_code != ?",
        (holding["code"], specimen["code"]),
    )
    if not promised:
        return
    for other in promised:
        if other["species_code"] == species["code"]:
            continue
        reason = species_mod.are_incompatible(
            store, str(species["code"]), str(other["species_code"])
        )
        if reason is not None:
            raise ConflictError(
                f"{species['code']} is incompatible with"
                f" {other['species_code']}, already promised to"
                f" {holding['code']} by the decant plan"
                + (f" ({reason})" if reason else ""),
                code="incompatible_planned",
            )
    promised_load = sum(float(p["bioload_kg"]) * int(p["quantity"]) for p in promised)
    current = tanks_mod.resident_bioload_kg(store, str(holding["code"]))
    added = float(species["bioload_kg"]) * int(specimen["quantity"])
    capacity = float(holding["bioload_capacity_kg"])
    if current + promised_load + added > capacity:
        raise ConflictError(
            f"holding tank {holding['code']} would reach"
            f" {current + promised_load + added:.2f} kg including"
            f" animals already promised to it, over its"
            f" {capacity:g} kg capacity",
            code="bioload_capacity",
        )


def get_decant_move(store: Store, move_id: int) -> Row:
    move_id = validate_int(move_id, "move_id", minimum=1)
    row = store.one(
        "SELECT dm.*, sp.species_code, sp.quantity FROM decant_moves dm"
        " JOIN specimens sp ON sp.code = dm.specimen_code WHERE dm.id = ?",
        (move_id,),
    )
    if row is None:
        raise NotFoundError(
            f"decant move {move_id} does not exist", code="move_not_found"
        )
    return row


def list_decant_moves(
    store: Store, project_code: str, *, status: str | None = None
) -> list[Row]:
    project = _raw_project(store, project_code)
    sql = (
        "SELECT dm.*, sp.species_code, sp.quantity,"
        " sp.tank_code AS specimen_tank_code FROM decant_moves dm"
        " JOIN specimens sp ON sp.code = dm.specimen_code"
        " WHERE dm.project_code = ?"
    )
    params: list[object] = [project["code"]]
    if status:
        sql += " AND dm.status = ?"
        params.append(validate_choice(status, MOVE_STATUSES, "status"))
    sql += " ORDER BY dm.id"
    return store.all(sql, tuple(params))


def plan_decant(
    store: Store,
    actor: str,
    project_code: str,
    specimen_code: str,
    holding_tank_code: str,
    *,
    planned_on: str | None = None,
    notes: str = "",
) -> Row:
    planned = parse_date(planned_on, "planned_on") if planned_on else None
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        if project["status"] not in ("planned", "decanting"):
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " the decant plan is closed",
                code="decant_plan_closed",
            )
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] != "resident":
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']}"
                " and cannot be decanted",
                code="specimen_not_live",
            )
        if specimen["tank_code"] != project["tank_code"]:
            raise ConflictError(
                f"specimen {specimen['code']} lives in"
                f" {specimen['tank_code']}, not in the project tank"
                f" {project['tank_code']}",
                code="specimen_not_in_project_tank",
            )
        holding = tanks_mod.get_tank(store, holding_tank_code)
        if holding["code"] == project["tank_code"]:
            raise ConflictError(
                "the holding tank cannot be the tank being renovated",
                code="holding_is_project_tank",
            )
        if conn.execute(
            "SELECT 1 FROM decant_moves WHERE project_code = ?"
            " AND specimen_code = ? AND status != 'cancelled'",
            (project["code"], specimen["code"]),
        ).fetchone():
            raise ConflictError(
                f"specimen {specimen['code']} already has a decant"
                f" move in project {project['code']}",
                code="decant_already_planned",
            )
        _check_holding_plan(store, project, specimen, holding)
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO decant_moves (project_code, specimen_code,"
            " from_tank_code, holding_tank_code, status, planned_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'planned', ?, ?, ?, ?)",
            (
                project["code"],
                specimen["code"],
                project["tank_code"],
                holding["code"],
                planned,
                notes,
                stamp,
                stamp,
            ),
        )
        move_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "plan-decant",
            "renovation_project",
            str(project["code"]),
            f"{specimen['code']} -> holding {holding['code']}",
        )
    return get_decant_move(store, move_id)


def _transfer_inside(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    specimen: Row,
    destination: Row,
    reason: str,
) -> None:
    """Move a specimen inside the caller's transaction.

    Mirrors ``specimens.transfer_specimen`` (placement and biosecurity
    checks, transfers row, audit) without opening a nested mutation.
    """
    from reefly import biosecurity as biosecurity_mod

    biosecurity_mod.assert_transfer_allowed(
        store,
        str(specimen["tank_code"]) if specimen["tank_code"] else None,
        str(destination["code"]),
    )
    species = species_mod.get_species(store, str(specimen["species_code"]))
    check_placement(
        store,
        species,
        destination,
        int(specimen["quantity"]),
        exclude_specimen=str(specimen["code"]),
    )
    conn.execute(
        "UPDATE specimens SET tank_code = ?, updated_at = ? WHERE code = ?",
        (destination["code"], now_iso(), specimen["code"]),
    )
    conn.execute(
        "INSERT INTO transfers (specimen_code, from_tank_code,"
        " to_tank_code, reason, actor, at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            specimen["code"],
            specimen["tank_code"],
            destination["code"],
            reason,
            actor,
            now_iso(),
        ),
    )
    store.audit(
        conn,
        actor,
        "transfer",
        "specimen",
        str(specimen["code"]),
        f"{specimen['tank_code']} -> {destination['code']}: {reason}",
    )


def execute_decant(
    store: Store,
    actor: str,
    move_id: int,
    *,
    on: str | None = None,
    holding_tank_code: str | None = None,
) -> Row:
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        move = get_decant_move(store, move_id)
        project = _raw_project(store, str(move["project_code"]))
        if project["status"] != "decanting":
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " decant moves run while decanting",
                code="wrong_project_stage",
            )
        if move["status"] != "planned":
            raise ConflictError(
                f"decant move {move_id} is {move['status']}",
                code="invalid_move_transition",
            )
        specimen = get_specimen(store, str(move["specimen_code"]))
        if specimen["tank_code"] != project["tank_code"] or (
            specimen["status"] != "resident"
        ):
            raise ConflictError(
                f"specimen {specimen['code']} is no longer resident"
                f" in {project['tank_code']}",
                code="specimen_not_in_project_tank",
            )
        holding = tanks_mod.get_tank(
            store, holding_tank_code or str(move["holding_tank_code"])
        )
        if holding["code"] == project["tank_code"]:
            raise ConflictError(
                "the holding tank cannot be the tank being renovated",
                code="holding_is_project_tank",
            )
        _transfer_inside(
            store,
            conn,
            actor,
            specimen,
            holding,
            f"decant for renovation {project['code']}",
        )
        conn.execute(
            "UPDATE decant_moves SET status = 'moved',"
            " holding_tank_code = ?, moved_on = ?, updated_at = ?"
            " WHERE id = ?",
            (holding["code"], day, now_iso(), move_id),
        )
        store.audit(
            conn,
            actor,
            "decant",
            "renovation_project",
            str(project["code"]),
            f"{specimen['code']} decanted to {holding['code']}",
        )
    return get_decant_move(store, move_id)


def return_decant(
    store: Store, actor: str, move_id: int, *, on: str | None = None
) -> Row:
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        move = get_decant_move(store, move_id)
        project = _raw_project(store, str(move["project_code"]))
        if project["status"] != "restocking":
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " animals return while restocking, after a passing"
                " recommissioning check",
                code="wrong_project_stage",
            )
        if move["status"] != "moved":
            raise ConflictError(
                f"decant move {move_id} is {move['status']} and" " cannot be returned",
                code="invalid_move_transition",
            )
        specimen = get_specimen(store, str(move["specimen_code"]))
        if specimen["status"] != "resident":
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']}"
                " and cannot return",
                code="specimen_not_live",
            )
        home = tanks_mod.get_tank(store, str(project["tank_code"]))
        _transfer_inside(
            store,
            conn,
            actor,
            specimen,
            home,
            f"return from renovation {project['code']}",
        )
        conn.execute(
            "UPDATE decant_moves SET status = 'returned',"
            " returned_on = ?, updated_at = ? WHERE id = ?",
            (day, now_iso(), move_id),
        )
        store.audit(
            conn,
            actor,
            "return-decant",
            "renovation_project",
            str(project["code"]),
            f"{specimen['code']} returned to {home['code']}",
        )
    return get_decant_move(store, move_id)


def waive_decant(store: Store, actor: str, move_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        move = get_decant_move(store, move_id)
        project = _raw_project(store, str(move["project_code"]))
        _require_live(project, "waive decant moves")
        if move["status"] not in ("planned", "moved"):
            raise ConflictError(
                f"decant move {move_id} is {move['status']}",
                code="invalid_move_transition",
            )
        if move["status"] == "planned":
            specimen = get_specimen(store, str(move["specimen_code"]))
            if (
                specimen["status"] == "resident"
                and specimen["tank_code"] == project["tank_code"]
            ):
                raise ConflictError(
                    f"specimen {specimen['code']} is still in"
                    f" {project['tank_code']}; decant it before"
                    " waiving its return",
                    code="specimen_still_in_tank",
                )
        conn.execute(
            "UPDATE decant_moves SET status = 'waived',"
            " waive_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), move_id),
        )
        store.audit(
            conn,
            actor,
            "waive-decant",
            "renovation_project",
            str(project["code"]),
            f"{move['specimen_code']}: {reason}",
        )
    return get_decant_move(store, move_id)


def cancel_decant_plan(
    store: Store, actor: str, move_id: int, *, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        move = get_decant_move(store, move_id)
        project = _raw_project(store, str(move["project_code"]))
        if move["status"] != "planned":
            raise ConflictError(
                f"decant move {move_id} is {move['status']}; only a"
                " planned move can be cancelled",
                code="invalid_move_transition",
            )
        conn.execute("DELETE FROM decant_moves WHERE id = ?", (move_id,))
        store.audit(
            conn,
            actor,
            "cancel-decant-plan",
            "renovation_project",
            str(project["code"]),
            f"{move['specimen_code']}" + (f": {reason}" if reason else ""),
        )
    return {**move, "status": "cancelled"}


def decant_coverage(store: Store, project_code: str) -> Row:
    """Which residents still lack a decant plan."""
    project = _raw_project(store, project_code)
    residents = _residents(store, str(project["tank_code"]))
    planned = {
        str(m["specimen_code"])
        for m in list_decant_moves(store, str(project["code"]))
        if m["status"] in ("planned", "moved", "returned")
    }
    uncovered = [r for r in residents if str(r["code"]) not in planned]
    return {
        "project_code": project["code"],
        "tank_code": project["tank_code"],
        "resident_specimens": len(residents),
        "resident_animals": sum(int(r["quantity"]) for r in residents),
        "covered": len(residents) - len(uncovered),
        "uncovered": [str(r["code"]) for r in uncovered],
        "complete": not uncovered,
    }


# -- costs --------------------------------------------------------------------


def list_costs(
    store: Store, project_code: str, *, entry_kind: str | None = None
) -> list[Row]:
    project = _raw_project(store, project_code)
    sql = "SELECT * FROM renovation_costs WHERE project_code = ?"
    params: list[object] = [project["code"]]
    if entry_kind:
        sql += " AND entry_kind = ?"
        params.append(validate_choice(entry_kind, COST_KINDS, "entry_kind"))
    sql += " ORDER BY incurred_on, id"
    return store.all(sql, tuple(params))


def record_cost(
    store: Store,
    actor: str,
    project_code: str,
    *,
    entry_kind: str,
    description: str,
    amount: str,
    category: str = "other",
    phase_id: int | None = None,
    commitment_id: int | None = None,
    incurred_on: str | None = None,
    supplier: str = "",
    reference: str = "",
    override_reason: str = "",
    notes: str = "",
) -> Row:
    entry_kind = validate_choice(entry_kind, COST_KINDS, "entry_kind")
    category = validate_choice(category, COST_CATEGORIES, "category")
    description = validate_text(description, "description")
    amount_cents = money_cents(amount, "amount")
    if amount_cents < 1:
        raise ValidationError("amount must be positive", code="invalid_money")
    incurred = _date_or_today(incurred_on, "incurred_on")
    supplier = optional_text(supplier, "supplier", max_len=120)
    reference = optional_text(reference, "reference", max_len=120)
    override_reason = optional_text(override_reason, "override_reason", max_len=300)
    notes = optional_text(notes, "notes")
    if commitment_id is not None and entry_kind != "spent":
        raise ValidationError(
            "only a spent entry can settle a commitment",
            code="invalid_commitment_link",
        )
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        _require_live(project, "record costs")
        phase = None
        if phase_id is not None:
            phase = get_phase(store, phase_id)
            if phase["project_code"] != project["code"]:
                raise ConflictError(
                    f"phase {phase_id} belongs to project"
                    f" {phase['project_code']}, not {project['code']}",
                    code="phase_project_mismatch",
                )
        budget = int(project["budget_cents"])
        committed, spent = _cost_totals(store, str(project["code"]))
        if entry_kind == "committed" and budget and committed + amount_cents > budget:
            raise ConflictError(
                f"commitments would reach {committed + amount_cents} cents"
                f" over the {budget} cent budget",
                code="commitment_over_budget",
            )
        if commitment_id is not None:
            commitment = store.one(
                "SELECT * FROM renovation_costs WHERE id = ?",
                (commitment_id,),
            )
            if commitment is None:
                raise NotFoundError(
                    f"renovation cost {commitment_id} does not exist",
                    code="cost_not_found",
                )
            if (
                commitment["project_code"] != project["code"]
                or commitment["entry_kind"] != "committed"
            ):
                raise ConflictError(
                    f"cost {commitment_id} is not a commitment of"
                    f" project {project['code']}",
                    code="invalid_commitment_link",
                )
            settled = int(
                require_row(
                    store.one(
                        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
                        " FROM renovation_costs WHERE commitment_id = ?",
                        (commitment_id,),
                    )
                )["total"]
            )
            if settled + amount_cents > int(commitment["amount_cents"]):
                raise ConflictError(
                    f"spending against commitment {commitment_id}"
                    f" would reach {settled + amount_cents} cents over its"
                    f" {commitment['amount_cents']} cents",
                    code="spend_over_commitment",
                )
        if (
            entry_kind == "spent"
            and budget
            and spent + amount_cents > budget
            and not override_reason
        ):
            raise ConflictError(
                f"spending would reach {spent + amount_cents} cents over"
                f" the {budget} cent budget; pass an override reason"
                " to authorise the overrun",
                code="spend_over_budget",
            )
        cursor = conn.execute(
            "INSERT INTO renovation_costs (project_code, phase_id,"
            " commitment_id, entry_kind, category, description,"
            " amount_cents, incurred_on, supplier, reference,"
            " override_reason, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                phase["id"] if phase else None,
                commitment_id,
                entry_kind,
                category,
                description,
                amount_cents,
                incurred,
                supplier,
                reference,
                override_reason,
                notes,
                now_iso(),
            ),
        )
        cost_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            f"cost-{entry_kind}",
            "renovation_project",
            str(project["code"]),
            f"{category} {amount_cents} cents: {description}",
        )
    return require_row(
        store.one("SELECT * FROM renovation_costs WHERE id = ?", (cost_id,))
    )


# -- stage transitions --------------------------------------------------------


def _transition(
    store: Store,
    actor: str,
    project_code: str,
    *,
    from_status: str,
    to_status: str,
    on: str | None,
    stamp_column: str | None = None,
    detail: str = "",
) -> Row:
    day = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        if project["status"] != from_status:
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                f" it can only move to {to_status} from {from_status}",
                code="invalid_project_transition",
            )
        _guard_transition(store, conn, actor, project, to_status, day)
        if stamp_column:
            conn.execute(
                # Column name comes from the fixed callers below.
                f"UPDATE renovation_projects SET status = ?,"  # noqa: S608
                f" {stamp_column} = ?, updated_at = ? WHERE code = ?",
                (to_status, day, now_iso(), project["code"]),
            )
        else:
            conn.execute(
                "UPDATE renovation_projects SET status = ?,"
                " updated_at = ? WHERE code = ?",
                (to_status, now_iso(), project["code"]),
            )
        store.audit(
            conn,
            actor,
            f"project-{to_status}",
            "renovation_project",
            str(project["code"]),
            detail or f"{from_status} -> {to_status}",
        )
    return get_project(store, project_code)


def _guard_transition(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    project: Row,
    to_status: str,
    day: str,
) -> None:
    code = str(project["code"])
    tank_code = str(project["tank_code"])
    if to_status == "decanting":
        coverage = decant_coverage(store, code)
        if not coverage["complete"]:
            raise ConflictError(
                "no decant plan for resident specimen(s)"
                f" {', '.join(coverage['uncovered'])} in {tank_code}",
                code="decant_plan_incomplete",
            )
    elif to_status == "works":
        remaining = _residents(store, tank_code)
        if remaining:
            names = ", ".join(str(r["code"]) for r in remaining)
            raise ConflictError(
                f"works cannot start while animals remain in" f" {tank_code}: {names}",
                code="tank_not_empty",
            )
        open_moves = store.all(
            "SELECT specimen_code FROM decant_moves"
            " WHERE project_code = ? AND status = 'planned'",
            (code,),
        )
        if open_moves:
            names = ", ".join(str(m["specimen_code"]) for m in open_moves)
            raise ConflictError(
                f"decant moves still planned, not executed: {names}",
                code="decant_incomplete",
            )
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "active":
            conn.execute(
                "UPDATE tanks SET status = 'maintenance',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), tank_code),
            )
            store.audit(
                conn,
                actor,
                "status",
                "tank",
                tank_code,
                f"maintenance for renovation {code}",
            )
    elif to_status == "recommissioning":
        open_works = store.all(
            "SELECT seq, title FROM renovation_phases"
            " WHERE project_code = ? AND kind = 'works'"
            " AND status IN ('pending', 'in-progress') ORDER BY seq",
            (code,),
        )
        if open_works:
            names = ", ".join(f"{p['seq']} {p['title']}" for p in open_works)
            raise ConflictError(
                f"works phases still open: {names}",
                code="works_phases_open",
            )
        remaining = _residents(store, tank_code)
        if remaining:
            raise ConflictError(
                f"animals are back in {tank_code} before"
                " recommissioning has proven the water",
                code="tank_not_empty",
            )
    elif to_status == "restocking":
        latest = store.one(
            "SELECT * FROM recommissioning_checks"
            " WHERE project_code = ? ORDER BY checked_on DESC, id DESC"
            " LIMIT 1",
            (code,),
        )
        if latest is None or latest["outcome"] != "pass":
            raise ConflictError(
                "restocking needs a passing recommissioning check" " first",
                code="recommissioning_not_passed",
            )
        age = _days_between(str(latest["checked_on"]), day)
        if age < 0 or age > CHECK_FRESH_DAYS:
            raise ConflictError(
                f"the passing recommissioning check is from"
                f" {latest['checked_on']}; restock within"
                f" {CHECK_FRESH_DAYS} days or re-check the water",
                code="recommissioning_check_stale",
            )
        tank = tanks_mod.get_tank(store, tank_code)
        if tank["status"] == "maintenance":
            conn.execute(
                "UPDATE tanks SET status = 'active', updated_at = ?" " WHERE code = ?",
                (now_iso(), tank_code),
            )
            store.audit(
                conn,
                actor,
                "status",
                "tank",
                tank_code,
                f"active again after renovation {code}",
            )


def start_decanting(
    store: Store, actor: str, project_code: str, *, on: str | None = None
) -> Row:
    return _transition(
        store,
        actor,
        project_code,
        from_status="planned",
        to_status="decanting",
        on=on,
        stamp_column="decanting_started_on",
    )


def start_works(
    store: Store, actor: str, project_code: str, *, on: str | None = None
) -> Row:
    return _transition(
        store,
        actor,
        project_code,
        from_status="decanting",
        to_status="works",
        on=on,
        stamp_column="works_started_on",
    )


def start_recommissioning(
    store: Store, actor: str, project_code: str, *, on: str | None = None
) -> Row:
    return _transition(
        store,
        actor,
        project_code,
        from_status="works",
        to_status="recommissioning",
        on=on,
        stamp_column="recommissioning_started_on",
    )


def start_restocking(
    store: Store, actor: str, project_code: str, *, on: str | None = None
) -> Row:
    return _transition(
        store,
        actor,
        project_code,
        from_status="recommissioning",
        to_status="restocking",
        on=on,
        stamp_column="restocking_started_on",
    )


# -- recommissioning gate -----------------------------------------------------


def _returning_species(store: Store, project: Row) -> list[Row]:
    rows = store.all(
        "SELECT DISTINCT sp.species_code FROM decant_moves dm"
        " JOIN specimens sp ON sp.code = dm.specimen_code"
        " WHERE dm.project_code = ? AND dm.status = 'moved'",
        (project["code"],),
    )
    return [species_mod.get_species(store, str(r["species_code"])) for r in rows]


def evaluate_water_gate(
    store: Store, project: Row, *, on: str
) -> tuple[Row | None, list[str]]:
    """Judge the latest water test against the returning animals.

    Returns ``(test, failures)``; an empty failure list is a pass.
    The test must post-date the start of recommissioning (a test from
    before the works proves nothing about the renovated system) and
    be no older than :data:`CHECK_FRESH_DAYS`.
    """
    tank_code = str(project["tank_code"])
    since = project["recommissioning_started_on"] or project["planned_start_on"]
    test = store.one(
        "SELECT * FROM water_tests WHERE tank_code = ?"
        " AND tested_at >= ? ORDER BY tested_at DESC, id DESC LIMIT 1",
        (tank_code, since),
    )
    if test is None:
        return None, [
            f"no water test for {tank_code} since recommissioning" f" began on {since}"
        ]
    failures: list[str] = []
    age = _days_between(str(test["tested_at"]), on)
    if age < 0:
        failures.append(
            f"latest water test is dated {test['tested_at']}, after"
            f" the check date {on}"
        )
    elif age > CHECK_FRESH_DAYS:
        failures.append(
            f"latest water test is {age} days old" f" ({test['tested_at']}); test again"
        )
    for column, (label, low, high) in _GATE_BANDS.items():
        value = test[column]
        if value is None:
            failures.append(f"{label} was not measured")
        elif low is not None and float(value) < low:
            failures.append(f"{label} {float(value):g} is below {low:g}")
        elif high is not None and float(value) > high:
            failures.append(f"{label} {float(value):g} exceeds {high:g}")
    returning = _returning_species(store, project)
    measured = {
        "temperature_c": ("temperature", "temp_min_c", "temp_max_c", "C"),
        "ph": ("pH", "ph_min", "ph_max", ""),
        "salinity_ppt": (
            "salinity",
            "salinity_min_ppt",
            "salinity_max_ppt",
            "ppt",
        ),
    }
    for column, (label, low_key, high_key, unit) in measured.items():
        value = test[column]
        if value is None:
            if returning:
                failures.append(
                    f"{label} was not measured; returning species"
                    " ranges cannot be checked"
                )
            continue
        for species in returning:
            if not float(species[low_key]) <= float(value) <= float(species[high_key]):
                failures.append(
                    f"{label} {float(value):g}{unit} is outside"
                    f" {species['code']}'s range"
                    f" {float(species[low_key]):g}-"
                    f"{float(species[high_key]):g}{unit}"
                )
    critical = store.all(
        "SELECT parameter, message FROM water_alerts"
        " WHERE tank_code = ? AND severity = 'critical'"
        " AND status IN ('open', 'acknowledged') ORDER BY id",
        (tank_code,),
    )
    for alert in critical:
        failures.append(f"critical water alert open: {alert['message']}")
    return test, failures


def run_recommissioning_check(
    store: Store,
    actor: str,
    project_code: str,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    day = _date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        if project["status"] != "recommissioning":
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " recommissioning checks run during recommissioning",
                code="wrong_project_stage",
            )
        test, failures = evaluate_water_gate(store, project, on=day)
        outcome = "pass" if not failures else "fail"
        cursor = conn.execute(
            "INSERT INTO recommissioning_checks (project_code,"
            " water_test_id, checked_on, checked_by, outcome,"
            " failures, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                test["id"] if test else None,
                day,
                actor,
                outcome,
                "; ".join(failures),
                notes,
                now_iso(),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            f"recommissioning-{outcome}",
            "renovation_project",
            str(project["code"]),
            "; ".join(failures) if failures else "water gate passed",
        )
    row = require_row(
        store.one("SELECT * FROM recommissioning_checks WHERE id = ?", (check_id,))
    )
    row["failure_list"] = failures
    row["water_test"] = test
    return row


def list_checks(store: Store, project_code: str) -> list[Row]:
    project = _raw_project(store, project_code)
    return store.all(
        "SELECT * FROM recommissioning_checks WHERE project_code = ?"
        " ORDER BY checked_on, id",
        (project["code"],),
    )


# -- completion, cancellation, report -----------------------------------------


def complete_project(
    store: Store,
    actor: str,
    project_code: str,
    *,
    on: str | None = None,
    waiver_reason: str = "",
) -> Row:
    day = _date_or_today(on, "on")
    waiver_reason = optional_text(waiver_reason, "waiver_reason", max_len=300)
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        if project["status"] != "restocking":
            raise ConflictError(
                f"project {project['code']} is {project['status']};"
                " only a restocking project can complete",
                code="invalid_project_transition",
            )
        open_phases = store.all(
            "SELECT seq, title FROM renovation_phases"
            " WHERE project_code = ?"
            " AND status IN ('pending', 'in-progress') ORDER BY seq",
            (project["code"],),
        )
        unreturned = store.all(
            "SELECT id, specimen_code, status FROM decant_moves"
            " WHERE project_code = ? AND status IN ('planned', 'moved')"
            " ORDER BY id",
            (project["code"],),
        )
        problems = []
        if open_phases:
            problems.append(
                "open phases: "
                + ", ".join(f"{p['seq']} {p['title']}" for p in open_phases)
            )
        if unreturned:
            problems.append(
                "unreturned specimens: "
                + ", ".join(str(m["specimen_code"]) for m in unreturned)
            )
        if problems and not waiver_reason:
            raise ConflictError(
                "cannot complete with "
                + "; ".join(problems)
                + "; finish them or pass a waiver reason",
                code="completion_blocked",
            )
        if waiver_reason:
            conn.execute(
                "UPDATE renovation_phases SET status = 'skipped',"
                " skip_reason = ?, completed_on = ?, updated_at = ?"
                " WHERE project_code = ?"
                " AND status IN ('pending', 'in-progress')",
                (waiver_reason, day, now_iso(), project["code"]),
            )
            conn.execute(
                "UPDATE decant_moves SET status = 'waived',"
                " waive_reason = ?, updated_at = ?"
                " WHERE project_code = ?"
                " AND status IN ('planned', 'moved')",
                (waiver_reason, now_iso(), project["code"]),
            )
        conn.execute(
            "UPDATE renovation_projects SET status = 'complete',"
            " completed_on = ?, waiver_reason = ?, updated_at = ?"
            " WHERE code = ?",
            (day, waiver_reason, now_iso(), project["code"]),
        )
        store.audit(
            conn,
            actor,
            "project-complete",
            "renovation_project",
            str(project["code"]),
            waiver_reason or "all phases done, all animals returned",
        )
    return get_project(store, project_code)


def cancel_project(
    store: Store,
    actor: str,
    project_code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    day = _date_or_today(on, "on")
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        project = _raw_project(store, project_code)
        _require_live(project, "be cancelled")
        conn.execute(
            "UPDATE renovation_phases SET status = 'cancelled',"
            " completed_on = ?, updated_at = ? WHERE project_code = ?"
            " AND status IN ('pending', 'in-progress')",
            (day, now_iso(), project["code"]),
        )
        conn.execute(
            "UPDATE decant_moves SET status = 'cancelled',"
            " waive_reason = ?, updated_at = ? WHERE project_code = ?"
            " AND status = 'planned'",
            (reason, now_iso(), project["code"]),
        )
        # The tank stays in maintenance if works had begun: a
        # cancelled renovation may have left it drained or
        # half-built, so restoring it is a deliberate tank-status
        # decision, not a side effect of cancelling.
        conn.execute(
            "UPDATE renovation_projects SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?, updated_at = ?"
            " WHERE code = ?",
            (day, reason, now_iso(), project["code"]),
        )
        outstanding = int(
            require_row(
                store.one(
                    "SELECT COUNT(*) AS n FROM decant_moves"
                    " WHERE project_code = ? AND status = 'moved'",
                    (project["code"],),
                )
            )["n"]
        )
        store.audit(
            conn,
            actor,
            "project-cancelled",
            "renovation_project",
            str(project["code"]),
            f"{reason}; {outstanding} specimen(s) still in holding",
        )
    result = get_project(store, project_code)
    result["still_in_holding"] = outstanding
    return result


def renovation_report(store: Store, *, as_of: str | None = None) -> Row:
    reference = _date_or_today(as_of, "as_of")
    projects = list_projects(store, as_of=reference)
    live = [p for p in projects if p["status"] in LIVE_STATUSES]
    return {
        "as_of": reference,
        "projects_by_status": {
            status: sum(1 for p in projects if p["status"] == status)
            for status in PROJECT_STATUSES
            if any(p["status"] == status for p in projects)
        },
        "live_projects": [
            {
                "code": p["code"],
                "tank_code": p["tank_code"],
                "status": p["status"],
                "planned_end_on": p["planned_end_on"],
                "days_to_planned_end": p.get("days_to_planned_end"),
                "budget_cents": p["budget_cents"],
                "committed_cents": p["committed_cents"],
                "spent_cents": p["spent_cents"],
                "over_budget": p["over_budget"],
                "decant_outstanding": p["decant_outstanding"],
                "residents_remaining": p["residents_remaining"],
                "overdue_phase_count": p["overdue_phase_count"],
            }
            for p in live
        ],
        "total_budget_cents": sum(int(p["budget_cents"]) for p in live),
        "total_committed_cents": sum(int(p["committed_cents"]) for p in live),
        "total_spent_cents": sum(int(p["spent_cents"]) for p in live),
        "overdue_phases": overdue_phases(store, as_of=reference),
        "animals_in_holding": sum(int(p["decant_moved"]) for p in live),
        "completed_projects": sum(1 for p in projects if p["status"] == "complete"),
        "cancelled_projects": sum(1 for p in projects if p["status"] == "cancelled"),
    }
