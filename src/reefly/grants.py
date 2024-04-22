"""Grants: applications, awards, tranches, milestones and reporting.

Foundations and public bodies fund the aquarium's research,
conservation, education and capital work, and every award arrives
with conditions. This module treats a grant as governed money, not
a donation with a label:

* A grant walks ``applied -> awarded -> active -> closed`` with
  ``declined`` and ``withdrawn`` exits before award. The awarded
  amount may not exceed the amount requested, activation needs an
  active lead keeper, and the award period bounds every expense.
* The award is drawn in tranches. The tranche plan is derived --
  an even split of the award (the last tranche absorbs rounding)
  falling due at award, then every ``tranche_interval_months`` --
  and a tranche may be gated on a milestone: its money cannot be
  received until that milestone is complete. Receipts accumulate
  against a tranche and may not overrun it.
* Milestones carry a due date inside the award period and complete
  only with recorded evidence. An overdue milestone blocks further
  tranche receipts until it is completed, because funders stop
  paying when the work slips.
* Expenses draw against the award only while the grant is active,
  only inside the award period, and only in categories the grant's
  purpose allows (a research grant does not pay for catering).
  Total spending may not exceed money actually received plus the
  matching contribution the aquarium has put in -- you cannot spend
  a tranche the funder has not sent.
* Many awards require match funding: a percentage of the award the
  aquarium must contribute itself. Expenses record how much of
  each is match money; closing a grant requires the match met,
  every milestone complete, every funder report submitted, and any
  unspent received money returned or formally waived.
* Funder reports fall due on a derived schedule (every
  ``report_interval_months`` from activation, plus a final report
  at the period end) and surface overdue in the due list alongside
  unreceived tranches, overdue milestones and grants ending soon
  with money still unspent.
"""

from __future__ import annotations

from reefly import keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    add_months,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import money_cents

PURPOSES = ("research", "conservation", "education", "capital", "operations")
GRANT_STATUSES = (
    "applied",
    "awarded",
    "active",
    "closed",
    "declined",
    "withdrawn",
)
EXPENSE_CATEGORIES = (
    "staff",
    "equipment",
    "animals",
    "fieldwork",
    "lab",
    "construction",
    "education-materials",
    "travel",
    "overhead",
    "other",
)
# Which expense categories each grant purpose may pay for.
ELIGIBLE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "research": (
        "staff",
        "equipment",
        "animals",
        "fieldwork",
        "lab",
        "travel",
        "overhead",
        "other",
    ),
    "conservation": (
        "staff",
        "equipment",
        "animals",
        "fieldwork",
        "travel",
        "overhead",
        "other",
    ),
    "education": (
        "staff",
        "equipment",
        "education-materials",
        "travel",
        "overhead",
        "other",
    ),
    "capital": ("equipment", "construction", "overhead", "other"),
    "operations": EXPENSE_CATEGORIES,
}
MILESTONE_STATUSES = ("pending", "complete", "waived")
REPORT_STATUSES = ("pending", "submitted", "waived")
MAX_GRANT_DAYS = 10 * 366
ENDING_SOON_DAYS = 90
STALE_APPLICATION_DAYS = 180


def tranche_schedule(
    award_cents: int, count: int, starts_on: str, interval_months: int
) -> list[tuple[int, str, int]]:
    """(seq, due_on, amount_cents) rows splitting the award evenly."""
    base = award_cents // count
    rows = []
    for seq in range(1, count + 1):
        amount = base if seq < count else award_cents - base * (count - 1)
        rows.append((seq, add_months(starts_on, interval_months * (seq - 1)), amount))
    return rows


def match_required_cents(award_cents: int, match_percent: int) -> int:
    """Match the aquarium must contribute, rounded up to the cent."""
    return -(-award_cents * match_percent // 100)


def report_due_dates(starts_on: str, ends_on: str, interval_months: int) -> list[str]:
    """Periodic report dates plus a final report at the period end."""
    dates: list[str] = []
    step = interval_months
    while True:
        due = add_months(starts_on, step)
        if due >= ends_on:
            break
        dates.append(due)
        step += interval_months
    dates.append(ends_on)
    return dates


def _grant_row(store: Store, code: str) -> Row:
    code = validate_code(code, "grant code")
    row = store.one("SELECT * FROM grants WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"grant {code} does not exist", code="grant_not_found")
    return row


def _totals(store: Store, code: str) -> dict[str, int]:
    row = store.one(
        "SELECT"
        " (SELECT COALESCE(SUM(received_cents), 0) FROM grant_tranches"
        "   WHERE grant_code = ?) AS received,"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM grant_expenses"
        "   WHERE grant_code = ?) AS spent,"
        " (SELECT COALESCE(SUM(match_cents), 0) FROM grant_expenses"
        "   WHERE grant_code = ?) AS matched",
        (code, code, code),
    )
    return {k: int(v) for k, v in (row or {}).items()}


def _enrich_grant(store: Store, grant: Row, as_of: str) -> Row:
    totals = _totals(store, str(grant["code"]))
    award = int(grant["awarded_cents"] or 0)
    grant.update(totals)
    grant["received_cents"] = totals["received"]
    grant["spent_cents"] = totals["spent"]
    grant["match_contributed_cents"] = totals["matched"]
    grant["unspent_received_cents"] = totals["received"] - totals["spent"]
    grant["award_remaining_cents"] = award - totals["spent"]
    grant["match_required_cents"] = match_required_cents(
        award, int(grant["match_percent"])
    )
    grant["match_remaining_cents"] = max(
        0, grant["match_required_cents"] - totals["matched"]
    )
    grant["spent_percent"] = percent(totals["spent"], award)
    grant["days_to_end"] = (
        days_between(as_of, str(grant["ends_on"])) if grant["ends_on"] else None
    )
    counts = store.one(
        "SELECT"
        " (SELECT COUNT(*) FROM grant_milestones WHERE grant_code = ?"
        "   AND status = 'pending') AS milestones_pending,"
        " (SELECT COUNT(*) FROM grant_milestones WHERE grant_code = ?"
        "   AND status = 'pending' AND due_on < ?) AS milestones_overdue,"
        " (SELECT COUNT(*) FROM grant_reports WHERE grant_code = ?"
        "   AND status = 'pending') AS reports_pending,"
        " (SELECT COUNT(*) FROM grant_reports WHERE grant_code = ?"
        "   AND status = 'pending' AND due_on < ?) AS reports_overdue",
        (grant["code"], grant["code"], as_of, grant["code"], grant["code"], as_of),
    )
    grant.update({k: int(v) for k, v in (counts or {}).items()})
    return grant


def create_grant(
    store: Store,
    actor: str,
    *,
    code: str,
    funder: str,
    title: str,
    purpose: str,
    requested: str,
    lead_code: str | None = None,
    reference: str = "",
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "grant code")
    funder = validate_text(funder, "funder", max_len=160)
    title = validate_text(title, "title", max_len=200)
    purpose = validate_choice(purpose, PURPOSES, "purpose")
    requested_cents = money_cents(requested, "requested")
    if requested_cents <= 0:
        raise ValidationError("requested must be positive", code="money_range")
    reference = optional_text(reference, "reference", max_len=80)
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if lead_code:
        keepers.require_active_keeper(store, lead_code, "lead a grant")
    if store.one("SELECT code FROM grants WHERE code = ?", (code,)):
        raise ConflictError(f"grant {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO grants (code, funder, title, purpose,"
            " requested_cents, lead_code, reference, applied_on,"
            " status_changed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                funder,
                title,
                purpose,
                requested_cents,
                lead_code.upper() if lead_code else None,
                reference,
                day,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "grant.create",
            "grant",
            code,
            f"{purpose} application to {funder} for"
            f" {requested_cents} cents: {title}",
        )
    return get_grant(store, code, as_of=day)


def get_grant(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    grant = _enrich_grant(store, _grant_row(store, code), day)
    grant["tranches"] = store.all(
        "SELECT * FROM grant_tranches WHERE grant_code = ? ORDER BY seq",
        (grant["code"],),
    )
    grant["milestones"] = store.all(
        "SELECT * FROM grant_milestones WHERE grant_code = ?" " ORDER BY due_on, code",
        (grant["code"],),
    )
    grant["reports"] = store.all(
        "SELECT * FROM grant_reports WHERE grant_code = ? ORDER BY seq",
        (grant["code"],),
    )
    return grant


def list_grants(
    store: Store,
    *,
    purpose: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if purpose:
        clauses.append("purpose = ?")
        params.append(validate_choice(purpose, PURPOSES, "purpose"))
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, GRANT_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM grants{where}"  # noqa: S608
        " ORDER BY applied_on, code LIMIT ?",
        (*params, limit),
    )
    return [_enrich_grant(store, row, day) for row in rows]


def _transition(
    store: Store,
    actor: str,
    grant: Row,
    allowed: tuple[str, ...],
    new_status: str,
    day: str,
    detail: str,
    decline_reason: str,
) -> None:
    if grant["status"] not in allowed:
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']};"
            f" cannot become {new_status}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grants SET status = ?, status_changed_on = ?,"
            " decline_reason = ?, updated_at = ? WHERE code = ?",
            (new_status, day, decline_reason, now_iso(), grant["code"]),
        )
        store.audit(
            conn,
            actor,
            f"grant.{new_status}",
            "grant",
            str(grant["code"]),
            detail,
        )


def award_grant(
    store: Store,
    actor: str,
    code: str,
    *,
    awarded: str,
    starts_on: str,
    ends_on: str,
    tranches: int = 1,
    tranche_interval_months: int = 6,
    match_percent: int = 0,
    report_interval_months: int = 6,
    lead_code: str | None = None,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    awarded_cents = money_cents(awarded, "awarded")
    if awarded_cents <= 0:
        raise ValidationError("awarded must be positive", code="money_range")
    if awarded_cents > int(grant["requested_cents"]):
        raise ConflictError(
            f"awarded {awarded_cents} exceeds requested"
            f" {grant['requested_cents']} cents on grant {grant['code']}",
            code="award_exceeds_request",
        )
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError(
            f"ends_on {ends} must be after starts_on {starts}",
            code="date_order",
        )
    if days_between(starts, ends) > MAX_GRANT_DAYS:
        raise ValidationError(
            "a grant period may span at most ten years", code="date_range"
        )
    tranches = validate_int(tranches, "tranches", minimum=1, maximum=40)
    tranche_interval_months = validate_int(
        tranche_interval_months,
        "tranche_interval_months",
        minimum=1,
        maximum=24,
    )
    match_percent = validate_int(match_percent, "match_percent", minimum=0, maximum=200)
    report_interval_months = validate_int(
        report_interval_months,
        "report_interval_months",
        minimum=1,
        maximum=24,
    )
    schedule = tranche_schedule(
        awarded_cents, tranches, starts, tranche_interval_months
    )
    if schedule[-1][1] > ends:
        raise ValidationError(
            f"last tranche falls due {schedule[-1][1]}, after the"
            f" grant ends {ends}; use fewer tranches or a shorter"
            " interval",
            code="tranche_beyond_period",
        )
    day = date_or_today(on, "on")
    lead = lead_code or grant["lead_code"]
    if lead:
        keepers.require_active_keeper(store, str(lead), "lead a grant")
    if grant["status"] != "applied":
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; only an"
            " applied grant can be awarded",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grants SET status = 'awarded', awarded_cents = ?,"
            " starts_on = ?, ends_on = ?, match_percent = ?,"
            " report_interval_months = ?, lead_code = ?,"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (
                awarded_cents,
                starts,
                ends,
                match_percent,
                report_interval_months,
                str(lead).upper() if lead else None,
                day,
                now_iso(),
                grant["code"],
            ),
        )
        for seq, due_on, amount in schedule:
            conn.execute(
                "INSERT INTO grant_tranches (grant_code, seq, due_on,"
                " amount_cents, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (grant["code"], seq, due_on, amount, now_iso(), now_iso()),
            )
        store.audit(
            conn,
            actor,
            "grant.awarded",
            "grant",
            str(grant["code"]),
            f"awarded {awarded_cents} cents {starts}..{ends} in"
            f" {tranches} tranche(s), match {match_percent}%",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def decline_grant(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    _transition(
        store,
        actor,
        grant,
        ("applied",),
        "declined",
        day,
        f"declined: {reason}",
        reason,
    )
    return get_grant(store, str(grant["code"]), as_of=day)


def withdraw_grant(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    _transition(
        store,
        actor,
        grant,
        ("applied", "awarded"),
        "withdrawn",
        day,
        f"withdrawn: {reason}",
        reason,
    )
    return get_grant(store, str(grant["code"]), as_of=day)


def activate_grant(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    grant = _grant_row(store, code)
    day = date_or_today(on, "on")
    if grant["status"] != "awarded":
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; only an"
            " awarded grant can activate",
            code="invalid_transition",
        )
    if not grant["lead_code"]:
        raise ConflictError(
            f"grant {grant['code']} has no lead keeper; name one" " before activation",
            code="lead_required",
        )
    keepers.require_active_keeper(store, str(grant["lead_code"]), "lead a grant")
    if day < str(grant["starts_on"]):
        raise ConflictError(
            f"grant {grant['code']} period starts {grant['starts_on']};"
            f" cannot activate on {day}",
            code="before_period",
        )
    if day > str(grant["ends_on"]):
        raise ConflictError(
            f"grant {grant['code']} period ended {grant['ends_on']};"
            " it can no longer activate",
            code="after_period",
        )
    reports = report_due_dates(
        str(grant["starts_on"]),
        str(grant["ends_on"]),
        int(grant["report_interval_months"]),
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grants SET status = 'active', status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, now_iso(), grant["code"]),
        )
        for seq, due_on in enumerate(reports, start=1):
            conn.execute(
                "INSERT INTO grant_reports (grant_code, seq, due_on,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (grant["code"], seq, due_on, now_iso(), now_iso()),
            )
        store.audit(
            conn,
            actor,
            "grant.active",
            "grant",
            str(grant["code"]),
            f"activated on {day}; {len(reports)} funder report(s)" " scheduled",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def add_milestone(
    store: Store,
    actor: str,
    code: str,
    *,
    milestone_code: str,
    title: str,
    due_on: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    milestone_code = validate_code(milestone_code, "milestone code")
    title = validate_text(title, "title", max_len=200)
    due = parse_date(due_on, "due_on")
    day = date_or_today(on, "on")
    if grant["status"] not in ("awarded", "active"):
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; milestones"
            " belong to awarded or active grants",
            code="invalid_transition",
        )
    if not (str(grant["starts_on"]) <= due <= str(grant["ends_on"])):
        raise ValidationError(
            f"milestone due_on {due} is outside the grant period"
            f" {grant['starts_on']}..{grant['ends_on']}",
            code="date_range",
        )
    if store.one(
        "SELECT code FROM grant_milestones WHERE grant_code = ?" " AND code = ?",
        (grant["code"], milestone_code),
    ):
        raise ConflictError(
            f"milestone {milestone_code} already exists on grant" f" {grant['code']}",
            code="already_exists",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO grant_milestones (grant_code, code, title,"
            " due_on, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (grant["code"], milestone_code, title, due, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "grant.milestone_add",
            "grant",
            str(grant["code"]),
            f"milestone {milestone_code} due {due}: {title}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def _milestone_row(store: Store, grant_code: str, milestone_code: str) -> Row:
    milestone_code = validate_code(milestone_code, "milestone code")
    row = store.one(
        "SELECT * FROM grant_milestones WHERE grant_code = ? AND code = ?",
        (grant_code, milestone_code),
    )
    if row is None:
        raise NotFoundError(
            f"milestone {milestone_code} does not exist on grant" f" {grant_code}",
            code="milestone_not_found",
        )
    return row


def complete_milestone(
    store: Store,
    actor: str,
    code: str,
    milestone_code: str,
    *,
    evidence: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    milestone = _milestone_row(store, str(grant["code"]), milestone_code)
    evidence = validate_text(evidence, "evidence", max_len=300)
    day = date_or_today(on, "on")
    if milestone["status"] != "pending":
        raise ConflictError(
            f"milestone {milestone['code']} is already" f" {milestone['status']}",
            code="invalid_transition",
        )
    if day < str(grant["starts_on"]):
        raise ConflictError(
            f"milestone cannot complete on {day}, before the grant"
            f" period starts {grant['starts_on']}",
            code="before_period",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grant_milestones SET status = 'complete',"
            " completed_on = ?, evidence = ?, updated_at = ?"
            " WHERE grant_code = ? AND code = ?",
            (day, evidence, now_iso(), grant["code"], milestone["code"]),
        )
        store.audit(
            conn,
            actor,
            "grant.milestone_complete",
            "grant",
            str(grant["code"]),
            f"milestone {milestone['code']} complete on {day}:" f" {evidence}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def waive_milestone(
    store: Store,
    actor: str,
    code: str,
    milestone_code: str,
    *,
    reason: str,
    waived_by: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    milestone = _milestone_row(store, str(grant["code"]), milestone_code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    approver = keepers.require_active_keeper(store, waived_by, "waive a milestone")
    if approver["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {approver['code']} is a {approver['role']}; only"
            " a senior keeper or manager may waive a milestone",
            code="senior_required",
        )
    if milestone["status"] != "pending":
        raise ConflictError(
            f"milestone {milestone['code']} is already" f" {milestone['status']}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grant_milestones SET status = 'waived',"
            " completed_on = ?, evidence = ?, updated_at = ?"
            " WHERE grant_code = ? AND code = ?",
            (
                day,
                f"waived by {approver['code']}: {reason}",
                now_iso(),
                grant["code"],
                milestone["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "grant.milestone_waive",
            "grant",
            str(grant["code"]),
            f"milestone {milestone['code']} waived by" f" {approver['code']}: {reason}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def gate_tranche(
    store: Store,
    actor: str,
    code: str,
    *,
    seq: int,
    milestone_code: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    seq = validate_int(seq, "seq", minimum=1, maximum=40)
    milestone = _milestone_row(store, str(grant["code"]), milestone_code)
    day = date_or_today(on, "on")
    tranche = store.one(
        "SELECT * FROM grant_tranches WHERE grant_code = ? AND seq = ?",
        (grant["code"], seq),
    )
    if tranche is None:
        raise NotFoundError(
            f"grant {grant['code']} has no tranche {seq}",
            code="tranche_not_found",
        )
    if int(tranche["received_cents"]) > 0:
        raise ConflictError(
            f"tranche {seq} already has receipts; it cannot be" " gated now",
            code="tranche_started",
        )
    if milestone["due_on"] > tranche["due_on"]:
        raise ConflictError(
            f"milestone {milestone['code']} is due"
            f" {milestone['due_on']}, after tranche {seq} falls due"
            f" {tranche['due_on']}",
            code="gate_after_tranche",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grant_tranches SET milestone_code = ?,"
            " updated_at = ? WHERE grant_code = ? AND seq = ?",
            (milestone["code"], now_iso(), grant["code"], seq),
        )
        store.audit(
            conn,
            actor,
            "grant.tranche_gate",
            "grant",
            str(grant["code"]),
            f"tranche {seq} gated on milestone {milestone['code']}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def receive_tranche(
    store: Store,
    actor: str,
    code: str,
    *,
    seq: int,
    amount: str,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    seq = validate_int(seq, "seq", minimum=1, maximum=40)
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    day = date_or_today(on, "on")
    if grant["status"] != "active":
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; tranches"
            " are received only while active",
            code="invalid_transition",
        )
    tranche = store.one(
        "SELECT * FROM grant_tranches WHERE grant_code = ? AND seq = ?",
        (grant["code"], seq),
    )
    if tranche is None:
        raise NotFoundError(
            f"grant {grant['code']} has no tranche {seq}",
            code="tranche_not_found",
        )
    earlier = store.one(
        "SELECT seq FROM grant_tranches WHERE grant_code = ?"
        " AND seq < ? AND received_cents < amount_cents ORDER BY seq",
        (grant["code"], seq),
    )
    if earlier:
        raise ConflictError(
            f"tranche {earlier['seq']} is not fully received yet;"
            f" tranche {seq} cannot be drawn first",
            code="tranche_order",
        )
    if tranche["milestone_code"]:
        milestone = _milestone_row(
            store, str(grant["code"]), str(tranche["milestone_code"])
        )
        if milestone["status"] == "pending":
            raise ConflictError(
                f"tranche {seq} is gated on milestone"
                f" {milestone['code']}, which is not complete",
                code="milestone_gate",
            )
    overdue = store.one(
        "SELECT code, due_on FROM grant_milestones"
        " WHERE grant_code = ? AND status = 'pending' AND due_on < ?"
        " ORDER BY due_on",
        (grant["code"], day),
    )
    if overdue:
        raise ConflictError(
            f"milestone {overdue['code']} was due {overdue['due_on']}"
            " and is still pending; the funder will not release"
            " further tranches",
            code="milestone_overdue",
        )
    if int(tranche["received_cents"]) + amount_cents > int(tranche["amount_cents"]):
        raise ConflictError(
            f"receiving {amount_cents} would overrun tranche {seq}"
            f" ({tranche['received_cents']} of"
            f" {tranche['amount_cents']} cents already received)",
            code="tranche_overrun",
        )
    with store.mutate(actor) as conn:
        received = int(tranche["received_cents"]) + amount_cents
        conn.execute(
            "UPDATE grant_tranches SET received_cents = ?,"
            " received_on = ?, updated_at = ?"
            " WHERE grant_code = ? AND seq = ?",
            (
                received,
                day
                if received == int(tranche["amount_cents"])
                else tranche["received_on"],
                now_iso(),
                grant["code"],
                seq,
            ),
        )
        store.audit(
            conn,
            actor,
            "grant.tranche_receive",
            "grant",
            str(grant["code"]),
            f"received {amount_cents} cents of tranche {seq} on {day}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def record_expense(
    store: Store,
    actor: str,
    code: str,
    *,
    category: str,
    amount: str,
    description: str,
    match_amount: str = "0",
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    category = validate_choice(category, EXPENSE_CATEGORIES, "category")
    amount_cents = money_cents(amount, "amount")
    match_cents = money_cents(match_amount, "match_amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    if match_cents > amount_cents:
        raise ValidationError(
            "match_amount cannot exceed the expense amount",
            code="money_range",
        )
    description = validate_text(description, "description", max_len=300)
    day = date_or_today(on, "on")
    if grant["status"] != "active":
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; expenses"
            " are recorded only while active",
            code="invalid_transition",
        )
    eligible = ELIGIBLE_CATEGORIES[str(grant["purpose"])]
    if category not in eligible:
        raise ConflictError(
            f"category {category} is not eligible under a"
            f" {grant['purpose']} grant (eligible:"
            f" {', '.join(eligible)})",
            code="ineligible_category",
        )
    if not (str(grant["starts_on"]) <= day <= str(grant["ends_on"])):
        raise ConflictError(
            f"expense date {day} is outside the grant period"
            f" {grant['starts_on']}..{grant['ends_on']}",
            code="outside_period",
        )
    totals = _totals(store, str(grant["code"]))
    award = int(grant["awarded_cents"] or 0)
    if totals["spent"] + amount_cents > award + match_required_cents(
        award, int(grant["match_percent"])
    ):
        raise ConflictError(
            f"spending {amount_cents} would exceed the award plus"
            f" required match ({totals['spent']} already spent)",
            code="award_overrun",
        )
    cash_available = totals["received"] + totals["matched"] + match_cents
    if totals["spent"] + amount_cents > cash_available:
        raise ConflictError(
            f"spending {amount_cents} exceeds money in hand"
            f" ({totals['received']} received +"
            f" {totals['matched'] + match_cents} match, "
            f"{totals['spent']} already spent); draw the next"
            " tranche first",
            code="insufficient_received",
        )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO grant_expenses (grant_code, category,"
            " amount_cents, match_cents, spent_on, description,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                grant["code"],
                category,
                amount_cents,
                match_cents,
                day,
                description,
                now_iso(),
                now_iso(),
            ),
        )
        expense_id = cursor.lastrowid
        store.audit(
            conn,
            actor,
            "grant.expense",
            "grant",
            str(grant["code"]),
            f"expense {expense_id}: {category} {amount_cents} cents"
            f" (match {match_cents}) on {day}: {description}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def list_expenses(
    store: Store,
    code: str,
    *,
    category: str | None = None,
    limit: int = 200,
) -> list[Row]:
    grant = _grant_row(store, code)
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses = ["grant_code = ?"]
    params: list[object] = [grant["code"]]
    if category:
        clauses.append("category = ?")
        params.append(validate_choice(category, EXPENSE_CATEGORIES, "category"))
    return store.all(
        "SELECT * FROM grant_expenses WHERE "  # noqa: S608
        + " AND ".join(clauses)
        + " ORDER BY spent_on, id LIMIT ?",
        (*params, limit),
    )


def submit_report(
    store: Store,
    actor: str,
    code: str,
    *,
    seq: int,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    seq = validate_int(seq, "seq", minimum=1, maximum=100)
    day = date_or_today(on, "on")
    report = store.one(
        "SELECT * FROM grant_reports WHERE grant_code = ? AND seq = ?",
        (grant["code"], seq),
    )
    if report is None:
        raise NotFoundError(
            f"grant {grant['code']} has no report {seq}",
            code="report_not_found",
        )
    if report["status"] != "pending":
        raise ConflictError(
            f"report {seq} is already {report['status']}",
            code="invalid_transition",
        )
    earlier = store.one(
        "SELECT seq FROM grant_reports WHERE grant_code = ?"
        " AND seq < ? AND status = 'pending' ORDER BY seq",
        (grant["code"], seq),
    )
    if earlier:
        raise ConflictError(
            f"report {earlier['seq']} is still pending; reports are"
            " submitted in order",
            code="report_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grant_reports SET status = 'submitted',"
            " submitted_on = ?, updated_at = ?"
            " WHERE grant_code = ? AND seq = ?",
            (day, now_iso(), grant["code"], seq),
        )
        store.audit(
            conn,
            actor,
            "grant.report_submit",
            "grant",
            str(grant["code"]),
            f"funder report {seq} submitted on {day}" f" (due {report['due_on']})",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def close_grant(
    store: Store,
    actor: str,
    code: str,
    *,
    returned: str = "0",
    return_waived_by: str | None = None,
    on: str | None = None,
) -> Row:
    grant = _grant_row(store, code)
    returned_cents = money_cents(returned, "returned")
    day = date_or_today(on, "on")
    if grant["status"] != "active":
        raise ConflictError(
            f"grant {grant['code']} is {grant['status']}; only an"
            " active grant can close",
            code="invalid_transition",
        )
    enriched = _enrich_grant(store, dict(grant), day)
    if enriched["milestones_pending"]:
        raise ConflictError(
            f"grant {grant['code']} has"
            f" {enriched['milestones_pending']} pending milestone(s);"
            " complete or waive them before closing",
            code="milestones_pending",
        )
    if enriched["reports_pending"]:
        raise ConflictError(
            f"grant {grant['code']} has"
            f" {enriched['reports_pending']} pending funder"
            " report(s); submit them before closing",
            code="reports_pending",
        )
    if enriched["match_remaining_cents"]:
        raise ConflictError(
            f"grant {grant['code']} still owes"
            f" {enriched['match_remaining_cents']} cents of match"
            " funding",
            code="match_unmet",
        )
    unspent = int(enriched["unspent_received_cents"])
    if returned_cents > max(unspent, 0):
        raise ValidationError(
            f"returned {returned_cents} exceeds unspent received" f" money {unspent}",
            code="money_range",
        )
    if unspent > returned_cents:
        if not return_waived_by:
            raise ConflictError(
                f"grant {grant['code']} holds {unspent} unspent"
                " received cents; return them or record a senior"
                " waiver",
                code="unspent_unreturned",
            )
        approver = keepers.require_active_keeper(
            store, return_waived_by, "waive a grant return"
        )
        if approver["role"] not in keepers.SENIOR_ROLES:
            raise ConflictError(
                f"keeper {approver['code']} is a {approver['role']};"
                " only a senior keeper or manager may waive"
                " returning unspent grant money",
                code="senior_required",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE grants SET status = 'closed', closed_on = ?,"
            " returned_cents = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, returned_cents, day, now_iso(), grant["code"]),
        )
        store.audit(
            conn,
            actor,
            "grant.closed",
            "grant",
            str(grant["code"]),
            f"closed on {day}: spent {enriched['spent_cents']} of"
            f" {grant['awarded_cents']} cents, returned"
            f" {returned_cents}",
        )
    return get_grant(store, str(grant["code"]), as_of=day)


def due_grants(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []

    def add(code: object, kind: str, reason: str, due_on: str, detail: str) -> None:
        rows.append(
            {
                "code": code,
                "kind": kind,
                "reason": reason,
                "due_on": due_on,
                "detail": detail,
            }
        )

    for grant in store.all(
        "SELECT * FROM grants WHERE status = 'applied'"
        " AND applied_on < ? ORDER BY applied_on",
        (add_days(day, -STALE_APPLICATION_DAYS),),
    ):
        add(
            grant["code"],
            "application",
            "stale-application",
            str(grant["applied_on"]),
            f"{grant['funder']} has not answered in"
            f" {days_between(str(grant['applied_on']), day)} days",
        )
    for tranche in store.all(
        "SELECT t.*, g.funder FROM grant_tranches t"
        " JOIN grants g ON g.code = t.grant_code"
        " WHERE g.status = 'active'"
        " AND t.received_cents < t.amount_cents AND t.due_on <= ?"
        " ORDER BY t.due_on",
        (day,),
    ):
        add(
            tranche["grant_code"],
            "tranche",
            "tranche-unreceived",
            str(tranche["due_on"]),
            f"tranche {tranche['seq']}:"
            f" {int(tranche['amount_cents']) - int(tranche['received_cents'])}"
            f" cents outstanding from {tranche['funder']}",
        )
    for milestone in store.all(
        "SELECT m.* FROM grant_milestones m"
        " JOIN grants g ON g.code = m.grant_code"
        " WHERE g.status IN ('awarded', 'active')"
        " AND m.status = 'pending' AND m.due_on < ?"
        " ORDER BY m.due_on",
        (day,),
    ):
        add(
            milestone["grant_code"],
            "milestone",
            "milestone-overdue",
            str(milestone["due_on"]),
            f"milestone {milestone['code']}: {milestone['title']}",
        )
    for report in store.all(
        "SELECT r.* FROM grant_reports r"
        " JOIN grants g ON g.code = r.grant_code"
        " WHERE g.status = 'active' AND r.status = 'pending'"
        " AND r.due_on < ? ORDER BY r.due_on",
        (day,),
    ):
        add(
            report["grant_code"],
            "report",
            "report-overdue",
            str(report["due_on"]),
            f"funder report {report['seq']} was due" f" {report['due_on']}",
        )
    for grant in list_grants(store, status="active", as_of=day):
        if (
            grant["days_to_end"] is not None
            and 0 <= int(grant["days_to_end"]) <= ENDING_SOON_DAYS
            and int(grant["award_remaining_cents"]) > 0
        ):
            add(
                grant["code"],
                "grant",
                "ending-with-unspent",
                str(grant["ends_on"]),
                f"{grant['award_remaining_cents']} cents of the"
                f" award unspent with {grant['days_to_end']} day(s)"
                " left",
            )
        if int(grant["match_remaining_cents"]) > 0 and (
            grant["days_to_end"] is not None
            and int(grant["days_to_end"]) <= ENDING_SOON_DAYS
        ):
            add(
                grant["code"],
                "grant",
                "match-shortfall",
                str(grant["ends_on"]),
                f"{grant['match_remaining_cents']} cents of match"
                " funding still owed",
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"])))
    return rows


def grant_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    grants = list_grants(store, as_of=day, limit=1000)
    by_purpose: list[Row] = []
    for purpose in PURPOSES:
        subset = [g for g in grants if g["purpose"] == purpose]
        if not subset:
            continue
        awarded = sum(int(g["awarded_cents"] or 0) for g in subset)
        spent = sum(int(g["spent_cents"]) for g in subset)
        by_purpose.append(
            {
                "purpose": purpose,
                "grants": len(subset),
                "active": sum(1 for g in subset if g["status"] == "active"),
                "requested_cents": sum(int(g["requested_cents"]) for g in subset),
                "awarded_cents": awarded,
                "received_cents": sum(int(g["received_cents"]) for g in subset),
                "spent_cents": spent,
                "spent_percent": percent(spent, awarded),
                "match_contributed_cents": sum(
                    int(g["match_contributed_cents"]) for g in subset
                ),
            }
        )
    decided = [
        g for g in grants if g["status"] in ("awarded", "active", "closed", "declined")
    ]
    funded = [g for g in decided if g["status"] != "declined"]
    return {
        "as_of": day,
        "grants": len(grants),
        "applied": sum(1 for g in grants if g["status"] == "applied"),
        "active": sum(1 for g in grants if g["status"] == "active"),
        "closed": sum(1 for g in grants if g["status"] == "closed"),
        "success_rate_percent": percent(len(funded), len(decided)),
        "awarded_cents": sum(int(g["awarded_cents"] or 0) for g in grants),
        "received_cents": sum(int(g["received_cents"]) for g in grants),
        "spent_cents": sum(int(g["spent_cents"]) for g in grants),
        "unspent_received_cents": sum(int(g["unspent_received_cents"]) for g in grants),
        "match_remaining_cents": sum(
            int(g["match_remaining_cents"]) for g in grants if g["status"] == "active"
        ),
        "by_purpose": by_purpose,
    }
