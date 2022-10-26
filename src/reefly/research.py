"""Research and conservation: projects, ethics, samples and outputs.

A modern aquarium is also a research institution, and animal-based
research is governed work, not a notebook entry:

* Projects move through a state machine -- proposed, ethics-review,
  approved, active, suspended, completed, cancelled. A project that
  involves animals cannot be approved or activated without a current
  ethics approval on file, and an approval that expires mid-project
  blocks further sampling until it is renewed.
* Approvals record the reviewing body, reference, scope (observation,
  non-invasive sampling, invasive sampling) and expiry. Sampling a
  specimen checks the project is active, the animal is alive and on
  site, the sample kind is within the approval scope, and -- for
  invasive samples -- that a vet or named supervisor is recorded.
  Threatened species (vulnerable and above) get an extra guard:
  invasive sampling needs an approval that explicitly covers them.
* Milestones track planned work with due dates and completion;
  expenses draw against the project budget in integer cents and
  cannot overdraw it; outputs (publications, reports, datasets,
  presentations) close the loop. The research report aggregates
  active projects, expiring approvals, overdue milestones, sample
  counts by kind and budget burn.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import collection as collection_mod
from reefly import specimens as specimens_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

PROJECT_KINDS = ("conservation", "husbandry", "veterinary", "ecology", "education")
PROJECT_STATUSES = (
    "proposed",
    "ethics-review",
    "approved",
    "active",
    "suspended",
    "completed",
    "cancelled",
)
# Legal state-machine transitions; anything else is a conflict.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("ethics-review", "approved", "cancelled"),
    "ethics-review": ("approved", "proposed", "cancelled"),
    "approved": ("active", "cancelled"),
    "active": ("suspended", "completed", "cancelled"),
    "suspended": ("active", "completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
APPROVAL_SCOPES = ("observation", "non-invasive", "invasive")
SAMPLE_KINDS = (
    "observation",
    "photo-id",
    "water",
    "faecal",
    "mucus-swab",
    "fin-clip",
    "blood",
    "tissue",
    "tagging",
)
# Sample kinds that break skin or restrain the animal.
INVASIVE_SAMPLES = ("fin-clip", "blood", "tissue", "tagging")
OBSERVATION_SAMPLES = ("observation", "photo-id", "water")
MILESTONE_STATUSES = ("pending", "done", "dropped")
OUTPUT_KINDS = ("publication", "report", "dataset", "presentation", "thesis")
THREATENED = ("vulnerable", "endangered", "critically-endangered", "extinct-in-wild")
EXPIRING_APPROVAL_DAYS = 60


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def sample_scope(kind: str) -> str:
    """Approval scope a sample kind requires."""
    if kind in INVASIVE_SAMPLES:
        return "invasive"
    if kind in OBSERVATION_SAMPLES:
        return "observation"
    return "non-invasive"


def scope_covers(approval_scope: str, needed: str) -> bool:
    return APPROVAL_SCOPES.index(approval_scope) >= APPROVAL_SCOPES.index(needed)


# -- projects ---------------------------------------------------------------------


def _project_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    row["spent_cents"] = store.scalar(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM research_expenses"
        " WHERE project_code = ?",
        (row["code"],),
    )
    row["remaining_cents"] = row["budget_cents"] - row["spent_cents"]
    row["sample_count"] = store.scalar(
        "SELECT COUNT(*) FROM research_samples WHERE project_code = ?",
        (row["code"],),
    )
    row["milestones_pending"] = store.scalar(
        "SELECT COUNT(*) FROM research_milestones"
        " WHERE project_code = ? AND status = 'pending'",
        (row["code"],),
    )
    row["approval"] = current_approval(store, row["code"])
    return row


def get_project(store: Store, code: str) -> Row:
    code = validate_code(code, "project code")
    row = store.one("SELECT * FROM research_projects WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"research project {code} does not exist", code="project_not_found"
        )
    return _project_extras(store, row)


def create_project(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    kind: str = "conservation",
    lead: str = "",
    institution_code: str | None = None,
    involves_animals: bool = True,
    budget: str | None = None,
    starts_on: str | None = None,
    ends_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "project code")
    kind = validate_choice(kind, PROJECT_KINDS, "kind")
    institution = (
        collection_mod.get_institution(store, institution_code)
        if institution_code
        else None
    )
    if institution is not None and institution["status"] != "active":
        raise ConflictError(
            f"institution {institution['code']} is {institution['status']};"
            " projects cannot be opened with it",
            code="institution_not_active",
        )
    budget_cents = parse_money_cents(budget, "budget") if budget else 0
    if budget_cents < 0:
        raise ValidationError("budget must not be negative", code="invalid_money")
    starts = parse_date(starts_on, "starts_on") if starts_on else None
    ends = parse_date(ends_on, "ends_on") if ends_on else None
    if starts and ends and ends < starts:
        raise ValidationError("ends_on is before starts_on", code="invalid_range")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM research_projects WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"research project {code} already exists", code="project_exists"
            )
        conn.execute(
            "INSERT INTO research_projects (code, title, kind, lead,"
            " institution_code, involves_animals, budget_cents, starts_on,"
            " ends_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(title, "title", max_len=300),
                kind,
                optional_text(lead, "lead", max_len=100),
                institution["code"] if institution else None,
                1 if involves_animals else 0,
                budget_cents,
                starts,
                ends,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "research_project", code, kind)
    return get_project(store, code)


def list_projects(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM research_projects WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, PROJECT_STATUSES, "status"))
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, PROJECT_KINDS, "kind"))
    sql += " ORDER BY code"
    return [_project_extras(store, row) for row in store.all(sql, tuple(params))]


def set_project_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    project = get_project(store, code)
    status = validate_choice(status, PROJECT_STATUSES, "status")
    allowed = TRANSITIONS[project["status"]]
    if status not in allowed:
        raise ConflictError(
            f"project {project['code']} cannot move from"
            f" {project['status']} to {status}"
            + (f"; allowed: {', '.join(allowed)}" if allowed else "; it is final"),
            code="project_transition",
        )
    when = _date_or_today(on, "on")
    if status in ("approved", "active") and project["involves_animals"]:
        approval = current_approval(store, project["code"], as_of=when)
        if approval is None:
            raise ConflictError(
                f"project {project['code']} involves animals and has no"
                " current ethics approval; record one before"
                f" moving to {status}",
                code="ethics_approval_required",
            )
    if status == "suspended" and not reason.strip():
        raise ValidationError(
            "suspending a project needs a reason", code="reason_required"
        )
    if status == "completed" and project["milestones_pending"]:
        raise ConflictError(
            f"project {project['code']} still has"
            f" {project['milestones_pending']} pending milestone(s);"
            " complete or drop them first",
            code="milestones_pending",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE research_projects SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), project["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "research_project",
            project["code"],
            f"{project['status']}->{status} {reason}".strip(),
        )
    return get_project(store, project["code"])


# -- ethics approvals ---------------------------------------------------------------


def current_approval(
    store: Store, project_code: str, *, as_of: str | None = None
) -> Row | None:
    """Latest approval that is in force on ``as_of`` (default today)."""
    as_of = _date_or_today(as_of, "as_of")
    return store.one(
        "SELECT * FROM research_approvals WHERE project_code = ?"
        " AND approved_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on DESC, id DESC LIMIT 1",
        (project_code, as_of, as_of),
    )


def record_approval(
    store: Store,
    actor: str,
    project_code: str,
    *,
    body: str,
    reference: str,
    scope: str = "non-invasive",
    covers_threatened: bool = False,
    approved_on: str | None = None,
    expires_on: str | None = None,
    notes: str = "",
) -> Row:
    project = get_project(store, project_code)
    if project["status"] in ("completed", "cancelled"):
        raise ConflictError(
            f"project {project['code']} is {project['status']};"
            " approvals are no longer recorded",
            code="project_final",
        )
    scope = validate_choice(scope, APPROVAL_SCOPES, "scope")
    approved = _date_or_today(approved_on, "approved_on")
    expires = (
        parse_date(expires_on, "expires_on")
        if expires_on
        else (date.fromisoformat(approved) + timedelta(days=365)).isoformat()
    )
    if expires <= approved:
        raise ValidationError(
            "expires_on must be after approved_on", code="invalid_range"
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO research_approvals (project_code, body, reference,"
            " scope, covers_threatened, approved_on, expires_on, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                validate_text(body, "body", max_len=200),
                validate_text(reference, "reference", max_len=100),
                scope,
                1 if covers_threatened else 0,
                approved,
                expires,
                optional_text(notes, "notes"),
                now,
            ),
        )
        approval_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "approval",
            "research_project",
            project["code"],
            f"{reference} scope={scope} expires={expires}",
        )
    row = store.one("SELECT * FROM research_approvals WHERE id = ?", (approval_id,))
    assert row is not None  # noqa: S101 - just inserted
    return row


def list_approvals(store: Store, project_code: str) -> list[Row]:
    project = get_project(store, project_code)
    return store.all(
        "SELECT * FROM research_approvals WHERE project_code = ?"
        " ORDER BY approved_on, id",
        (project["code"],),
    )


def expiring_approvals(
    store: Store, *, as_of: str | None = None, within_days: int = EXPIRING_APPROVAL_DAYS
) -> list[Row]:
    """Approvals on live projects expiring soon (or already lapsed)."""
    as_of = _date_or_today(as_of, "as_of")
    within = validate_int(within_days, "within_days", minimum=0)
    horizon = (date.fromisoformat(as_of) + timedelta(days=within)).isoformat()
    rows = store.all(
        "SELECT a.*, p.status AS project_status FROM research_approvals a"
        " JOIN research_projects p ON p.code = a.project_code"
        " WHERE p.status IN ('approved', 'active', 'suspended')"
        " AND a.expires_on <= ?"
        " AND a.id = (SELECT id FROM research_approvals"
        "             WHERE project_code = a.project_code"
        "             ORDER BY expires_on DESC, id DESC LIMIT 1)"
        " ORDER BY a.expires_on",
        (horizon,),
    )
    for row in rows:
        row["days_left"] = (
            date.fromisoformat(row["expires_on"]) - date.fromisoformat(as_of)
        ).days
    return rows


# -- samples --------------------------------------------------------------------------


def record_sample(
    store: Store,
    actor: str,
    project_code: str,
    *,
    kind: str,
    specimen_code: str | None = None,
    quantity: float = 1.0,
    unit: str = "sample",
    supervisor: str = "",
    sampled_on: str | None = None,
    notes: str = "",
) -> Row:
    project = get_project(store, project_code)
    kind = validate_choice(kind, SAMPLE_KINDS, "kind")
    if project["status"] != "active":
        raise ConflictError(
            f"project {project['code']} is {project['status']};"
            " samples are only recorded while it is active",
            code="project_not_active",
        )
    sampled = _date_or_today(sampled_on, "sampled_on")
    specimen = None
    if specimen_code:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " it cannot be sampled",
                code="specimen_not_available",
            )
    elif kind not in ("observation", "water"):
        raise ValidationError(
            f"a {kind} sample needs a specimen", code="specimen_required"
        )
    quantity = validate_float(quantity, "quantity", minimum=0.01)
    if project["involves_animals"]:
        approval = current_approval(store, project["code"], as_of=sampled)
        if approval is None:
            raise ConflictError(
                f"project {project['code']} has no ethics approval in force"
                f" on {sampled}; sampling is blocked until it is renewed",
                code="ethics_approval_expired",
            )
        needed = sample_scope(kind)
        if not scope_covers(approval["scope"], needed):
            raise ConflictError(
                f"approval {approval['reference']} covers"
                f" {approval['scope']} work; a {kind} sample needs"
                f" {needed} scope",
                code="approval_scope",
            )
        if kind in INVASIVE_SAMPLES and not supervisor.strip():
            raise ValidationError(
                f"an invasive {kind} sample needs a named supervisor"
                " (vet or licensed researcher)",
                code="supervisor_required",
            )
        if (
            specimen is not None
            and kind in INVASIVE_SAMPLES
            and not approval["covers_threatened"]
        ):
            species = store.one(
                "SELECT conservation_status FROM species WHERE code = ?",
                (specimen["species_code"],),
            )
            if species and species["conservation_status"] in THREATENED:
                raise ConflictError(
                    f"specimen {specimen['code']} is"
                    f" {species['conservation_status']}; invasive sampling"
                    " needs an approval that explicitly covers threatened"
                    " species",
                    code="threatened_species_guard",
                )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO research_samples (project_code, specimen_code, kind,"
            " quantity, unit, supervisor, sampled_on, sampled_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                specimen["code"] if specimen else None,
                kind,
                quantity,
                validate_text(unit, "unit", max_len=30),
                optional_text(supervisor, "supervisor", max_len=100),
                sampled,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        sample_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "sample",
            "research_project",
            project["code"],
            f"{kind} {specimen['code'] if specimen else '-'}",
        )
    row = store.one("SELECT * FROM research_samples WHERE id = ?", (sample_id,))
    assert row is not None  # noqa: S101 - just inserted
    return row


def list_samples(
    store: Store,
    *,
    project_code: str | None = None,
    kind: str | None = None,
    limit: int = 100,
) -> list[Row]:
    sql = "SELECT * FROM research_samples WHERE 1 = 1"
    params: list[object] = []
    if project_code:
        sql += " AND project_code = ?"
        params.append(get_project(store, project_code)["code"])
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, SAMPLE_KINDS, "kind"))
    sql += " ORDER BY sampled_on DESC, id DESC LIMIT ?"
    params.append(validate_int(limit, "limit", minimum=1, maximum=1000))
    return store.all(sql, tuple(params))


# -- milestones, expenses, outputs -----------------------------------------------------


def add_milestone(
    store: Store,
    actor: str,
    project_code: str,
    *,
    title: str,
    due_on: str,
    notes: str = "",
) -> Row:
    project = get_project(store, project_code)
    if project["status"] in ("completed", "cancelled"):
        raise ConflictError(
            f"project {project['code']} is {project['status']}",
            code="project_final",
        )
    due = parse_date(due_on, "due_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO research_milestones (project_code, title, due_on,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                validate_text(title, "title", max_len=300),
                due,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        milestone_id = int(cur.lastrowid or 0)
        store.audit(
            conn, actor, "milestone", "research_project", project["code"], title
        )
    row = store.one("SELECT * FROM research_milestones WHERE id = ?", (milestone_id,))
    assert row is not None  # noqa: S101 - just inserted
    return row


def set_milestone_status(
    store: Store,
    actor: str,
    milestone_id: int,
    status: str,
    *,
    on: str | None = None,
) -> Row:
    row = store.one("SELECT * FROM research_milestones WHERE id = ?", (milestone_id,))
    if row is None:
        raise NotFoundError(
            f"milestone {milestone_id} does not exist", code="milestone_not_found"
        )
    status = validate_choice(status, MILESTONE_STATUSES, "status")
    if row["status"] != "pending":
        raise ConflictError(
            f"milestone {milestone_id} is already {row['status']}",
            code="milestone_final",
        )
    if status == "pending":
        raise ConflictError(
            f"milestone {milestone_id} is already pending", code="milestone_pending"
        )
    when = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE research_milestones SET status = ?, completed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (status, when if status == "done" else None, now_iso(), milestone_id),
        )
        store.audit(
            conn,
            actor,
            "milestone-status",
            "research_project",
            row["project_code"],
            f"{milestone_id} {status}",
        )
    updated = store.one(
        "SELECT * FROM research_milestones WHERE id = ?", (milestone_id,)
    )
    assert updated is not None  # noqa: S101 - just updated
    return updated


def list_milestones(
    store: Store, *, project_code: str | None = None, overdue_as_of: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM research_milestones WHERE 1 = 1"
    params: list[object] = []
    if project_code:
        sql += " AND project_code = ?"
        params.append(get_project(store, project_code)["code"])
    if overdue_as_of:
        sql += " AND status = 'pending' AND due_on < ?"
        params.append(parse_date(overdue_as_of, "as_of"))
    sql += " ORDER BY due_on, id"
    return store.all(sql, tuple(params))


def record_expense(
    store: Store,
    actor: str,
    project_code: str,
    *,
    amount: str,
    category: str,
    spent_on: str | None = None,
    notes: str = "",
) -> Row:
    project = get_project(store, project_code)
    if project["status"] in ("completed", "cancelled"):
        raise ConflictError(
            f"project {project['code']} is {project['status']};" " expenses are closed",
            code="project_final",
        )
    amount_cents = parse_money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be above zero", code="invalid_money")
    if project["budget_cents"] and amount_cents > project["remaining_cents"]:
        raise ConflictError(
            f"expense exceeds the remaining budget of"
            f" {project['remaining_cents']} cents on {project['code']}",
            code="budget_exceeded",
        )
    spent = _date_or_today(spent_on, "spent_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO research_expenses (project_code, amount_cents,"
            " category, spent_on, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                amount_cents,
                validate_text(category, "category", max_len=100),
                spent,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        expense_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "expense",
            "research_project",
            project["code"],
            f"{category} {amount_cents}",
        )
    row = store.one("SELECT * FROM research_expenses WHERE id = ?", (expense_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["remaining_cents"] = get_project(store, project["code"])["remaining_cents"]
    return row


def record_output(
    store: Store,
    actor: str,
    project_code: str,
    *,
    kind: str,
    title: str,
    reference: str = "",
    published_on: str | None = None,
    notes: str = "",
) -> Row:
    project = get_project(store, project_code)
    kind = validate_choice(kind, OUTPUT_KINDS, "kind")
    published = _date_or_today(published_on, "published_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO research_outputs (project_code, kind, title,"
            " reference, published_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project["code"],
                kind,
                validate_text(title, "title", max_len=300),
                optional_text(reference, "reference", max_len=200),
                published,
                optional_text(notes, "notes"),
                now,
            ),
        )
        output_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "output",
            "research_project",
            project["code"],
            f"{kind}: {title}",
        )
    row = store.one("SELECT * FROM research_outputs WHERE id = ?", (output_id,))
    assert row is not None  # noqa: S101 - just inserted
    return row


def list_outputs(store: Store, *, project_code: str | None = None) -> list[Row]:
    sql = "SELECT * FROM research_outputs WHERE 1 = 1"
    params: list[object] = []
    if project_code:
        sql += " AND project_code = ?"
        params.append(get_project(store, project_code)["code"])
    sql += " ORDER BY published_on DESC, id DESC"
    return store.all(sql, tuple(params))


# -- report ----------------------------------------------------------------------------


def research_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=730)
    start = (date.fromisoformat(as_of) - timedelta(days=days - 1)).isoformat()
    projects = list_projects(store)
    samples_by_kind = store.all(
        "SELECT kind, COUNT(*) AS n FROM research_samples"
        " WHERE sampled_on BETWEEN ? AND ? GROUP BY kind ORDER BY kind",
        (start, as_of),
    )
    outputs_by_kind = store.all(
        "SELECT kind, COUNT(*) AS n FROM research_outputs"
        " WHERE published_on BETWEEN ? AND ? GROUP BY kind ORDER BY kind",
        (start, as_of),
    )
    budget_total = sum(p["budget_cents"] for p in projects)
    spent_total = sum(p["spent_cents"] for p in projects)
    return {
        "as_of": as_of,
        "days": days,
        "from": start,
        "project_count": len(projects),
        "projects_by_status": {
            status: sum(1 for p in projects if p["status"] == status)
            for status in PROJECT_STATUSES
            if any(p["status"] == status for p in projects)
        },
        "active_projects": [p["code"] for p in projects if p["status"] == "active"],
        "samples_in_window": sum(r["n"] for r in samples_by_kind),
        "samples_by_kind": samples_by_kind,
        "outputs_in_window": sum(r["n"] for r in outputs_by_kind),
        "outputs_by_kind": outputs_by_kind,
        "overdue_milestones": list_milestones(store, overdue_as_of=as_of),
        "expiring_approvals": expiring_approvals(store, as_of=as_of),
        "budget_cents_total": budget_total,
        "spent_cents_total": spent_total,
        "budget_burn_percent": percent(spent_total, budget_total),
        "projects": projects,
    }
