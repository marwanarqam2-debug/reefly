"""Insurance: policies, premium installments and claims.

The aquarium carries cover for the losses it cannot absorb itself:
public and employer liability, property, livestock, equipment,
business interruption and cyber. A policy fixes a coverage limit, a
per-claim deductible and an annual premium split into installments;
a claim walks reported -> under-review -> approved/denied ->
settled, with withdrawal before approval.

Rules that make it more than a register:

* One active policy per kind at a time. Two active policies of the
  same kind may not overlap, so cover is never double-bought or
  silently layered; a renewal starts the day after the old policy
  ends and names the policy it renews. Kinds the aquarium must
  always carry (public liability, employer liability, property)
  surface in the due list whenever no active policy covers today.
* The premium schedule is derived, not typed in: installments split
  the premium evenly (the last one absorbs the rounding) and fall
  due monthly, quarterly, half-yearly or once, starting on the
  policy start date. Payments accumulate against an installment and
  may not overpay it; overdue installments surface in the due list,
  and one more than 60 days overdue puts the policy itself at risk
  of insurer lapse.
* A claim must have occurred inside its policy period and be
  reported within 90 days; a late report needs a recorded reason
  from a senior keeper or manager. The loss kind must fit the
  policy kind (a visitor injury does not belong on a cyber
  policy), and a claim linked to a safety incident must match that
  incident's date and kind.
* Approval is arithmetic, not negotiation: the approved amount is
  the claimed amount capped by the limit still unused by earlier
  approved claims on the policy, minus the deductible, floored at
  zero. Approving a claim that arithmetic zeroes is refused -- it
  must be denied with a reason instead. The approver is a senior
  keeper or manager other than the claim handler. Settlement
  payments accumulate to the approved amount and settle the claim
  exactly when they reach it.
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

POLICY_KINDS = (
    "public-liability",
    "employer-liability",
    "property",
    "livestock",
    "equipment",
    "business-interruption",
    "cyber",
)
REQUIRED_KINDS = ("public-liability", "employer-liability", "property")
POLICY_STATUSES = ("active", "cancelled")
INSTALLMENT_COUNTS = (1, 2, 4, 12)
LOSS_KINDS = (
    "visitor-injury",
    "staff-injury",
    "property-damage",
    "animal-loss",
    "equipment-damage",
    "business-interruption",
    "third-party",
    "data-breach",
)
CLAIM_STATUSES = (
    "reported",
    "under-review",
    "approved",
    "denied",
    "settled",
    "withdrawn",
)
# Which loss kinds each policy kind answers for.
COVERED_LOSSES: dict[str, tuple[str, ...]] = {
    "public-liability": ("visitor-injury", "third-party", "property-damage"),
    "employer-liability": ("staff-injury",),
    "property": ("property-damage", "equipment-damage"),
    "livestock": ("animal-loss",),
    "equipment": ("equipment-damage",),
    "business-interruption": ("business-interruption",),
    "cyber": ("data-breach",),
}
# Which loss kinds a safety incident of each kind can ground.
INCIDENT_LOSSES: dict[str, tuple[str, ...]] = {
    "visitor-injury": ("visitor-injury", "third-party"),
    "staff-injury": ("staff-injury",),
    "animal-injury": ("animal-loss",),
    "animal-escape": ("animal-loss", "third-party"),
    "water-leak": ("property-damage", "equipment-damage", "animal-loss"),
    "equipment-failure": ("equipment-damage", "business-interruption"),
    "power-outage": ("business-interruption", "animal-loss", "equipment-damage"),
    "chemical-spill": ("property-damage", "animal-loss", "third-party"),
    "security": ("property-damage", "data-breach", "third-party"),
    "weather": ("property-damage", "business-interruption", "animal-loss"),
    "near-miss": (),
    "other": LOSS_KINDS,
}
REPORT_WINDOW_DAYS = 90
RENEWAL_WARNING_DAYS = 60
LAPSE_RISK_DAYS = 60
CLAIM_STALE_DAYS = {"reported": 14, "under-review": 45, "approved": 30}
MAX_POLICY_DAYS = 5 * 366


def installment_schedule(
    premium_cents: int, count: int, starts_on: str
) -> list[tuple[int, str, int]]:
    """(seq, due_on, amount_cents) rows splitting the premium evenly."""
    months = 12 // count
    base = premium_cents // count
    rows = []
    for seq in range(1, count + 1):
        amount = base if seq < count else premium_cents - base * (count - 1)
        rows.append((seq, add_months(starts_on, months * (seq - 1)), amount))
    return rows


def approved_amount_cents(
    claimed_cents: int, limit_cents: int, used_cents: int, deductible_cents: int
) -> int:
    """Claimed, capped by the unused limit, minus the deductible."""
    return max(0, min(claimed_cents, limit_cents - used_cents) - deductible_cents)


def _policy_row(store: Store, code: str) -> Row:
    code = validate_code(code, "policy code")
    row = store.one("SELECT * FROM insurance_policies WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"insurance policy {code} does not exist", code="policy_not_found"
        )
    return row


def _claim_row(store: Store, code: str) -> Row:
    code = validate_code(code, "claim code")
    row = store.one("SELECT * FROM insurance_claims WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"insurance claim {code} does not exist", code="claim_not_found"
        )
    return row


def _used_limit_cents(store: Store, policy_code: str, exclude: str = "") -> int:
    row = store.one(
        "SELECT COALESCE(SUM(approved_cents), 0) AS used"
        " FROM insurance_claims"
        " WHERE policy_code = ? AND status IN ('approved', 'settled')"
        " AND code != ?",
        (policy_code, exclude),
    )
    return int(row["used"]) if row else 0


def _enrich_policy(store: Store, policy: Row, as_of: str) -> Row:
    installments = store.all(
        "SELECT * FROM premium_installments WHERE policy_code = ? ORDER BY seq",
        (policy["code"],),
    )
    for row in installments:
        row["outstanding_cents"] = int(row["amount_cents"]) - int(row["paid_cents"])
        row["overdue"] = bool(row["outstanding_cents"] > 0 and row["due_on"] < as_of)
    policy["installments"] = installments
    policy["premium_paid_cents"] = sum(int(r["paid_cents"]) for r in installments)
    policy["premium_outstanding_cents"] = int(policy["premium_cents"]) - int(
        policy["premium_paid_cents"]
    )
    policy["overdue_installments"] = sum(1 for r in installments if r["overdue"])
    policy["covers_on"] = bool(
        policy["status"] == "active"
        and policy["starts_on"] <= as_of <= policy["ends_on"]
    )
    policy["days_to_expiry"] = days_between(as_of, str(policy["ends_on"]))
    used = _used_limit_cents(store, str(policy["code"]))
    policy["limit_used_cents"] = used
    policy["limit_remaining_cents"] = int(policy["coverage_limit_cents"]) - used
    claims = store.one(
        "SELECT COUNT(*) AS n FROM insurance_claims WHERE policy_code = ?",
        (policy["code"],),
    )
    policy["claim_count"] = int(claims["n"]) if claims else 0
    return policy


def create_policy(
    store: Store,
    actor: str,
    *,
    code: str,
    insurer: str,
    kind: str,
    policy_number: str,
    coverage_limit: str,
    deductible: str = "0",
    premium: str,
    installments: int = 1,
    starts_on: str,
    ends_on: str,
    broker: str = "",
    renews_code: str | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "policy code")
    insurer = validate_text(insurer, "insurer", max_len=160)
    kind = validate_choice(kind, POLICY_KINDS, "kind")
    policy_number = validate_text(policy_number, "policy_number", max_len=80)
    limit_cents = money_cents(coverage_limit, "coverage_limit")
    deductible_cents = money_cents(deductible, "deductible")
    premium_cents = money_cents(premium, "premium")
    if limit_cents <= 0:
        raise ValidationError("coverage_limit must be positive", code="money_range")
    if deductible_cents >= limit_cents:
        raise ValidationError(
            "deductible must be below the coverage limit", code="money_range"
        )
    if premium_cents <= 0:
        raise ValidationError("premium must be positive", code="money_range")
    installments = validate_int(installments, "installments", minimum=1, maximum=12)
    if installments not in INSTALLMENT_COUNTS:
        raise ValidationError(
            f"installments must be one of {INSTALLMENT_COUNTS}",
            code="invalid_installments",
        )
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="date_order"
        )
    if days_between(starts, ends) > MAX_POLICY_DAYS:
        raise ValidationError("a policy may span at most five years", code="date_range")
    broker = optional_text(broker, "broker", max_len=120)
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if store.one("SELECT code FROM insurance_policies WHERE code = ?", (code,)):
        raise ConflictError(
            f"insurance policy {code} already exists", code="already_exists"
        )
    renews = None
    if renews_code:
        renews = _policy_row(store, renews_code)
        if renews["kind"] != kind:
            raise ConflictError(
                f"renewal kind {kind} does not match {renews['code']}"
                f" kind {renews['kind']}",
                code="renewal_kind_mismatch",
            )
        if starts != add_days(str(renews["ends_on"]), 1):
            raise ConflictError(
                f"a renewal starts the day after {renews['code']} ends"
                f" ({renews['ends_on']}), not {starts}",
                code="renewal_start",
            )
    overlap = store.one(
        "SELECT code FROM insurance_policies"
        " WHERE kind = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on >= ?",
        (kind, ends, starts),
    )
    if overlap:
        raise ConflictError(
            f"active {kind} policy {overlap['code']} already covers"
            f" part of {starts}..{ends}",
            code="policy_overlap",
        )
    schedule = installment_schedule(premium_cents, installments, starts)
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO insurance_policies (code, insurer, kind,"
            " policy_number, coverage_limit_cents, deductible_cents,"
            " premium_cents, installment_count, starts_on, ends_on,"
            " broker, renews_code, status_changed_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                insurer,
                kind,
                policy_number,
                limit_cents,
                deductible_cents,
                premium_cents,
                installments,
                starts,
                ends,
                broker,
                renews["code"] if renews else None,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        for seq, due_on, amount in schedule:
            conn.execute(
                "INSERT INTO premium_installments (policy_code, seq,"
                " due_on, amount_cents, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (code, seq, due_on, amount, now_iso(), now_iso()),
            )
        store.audit(
            conn,
            actor,
            "insurance.policy_create",
            "insurance_policy",
            code,
            f"{kind} with {insurer} {starts}..{ends}, limit"
            f" {limit_cents} cents, premium {premium_cents} cents in"
            f" {installments} installment(s)",
        )
    return get_policy(store, code, as_of=day)


def get_policy(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_policy(store, _policy_row(store, code), day)


def list_policies(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if kind:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, POLICY_KINDS, "kind"))
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, POLICY_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM insurance_policies{where}"  # noqa: S608
        " ORDER BY kind, starts_on, code LIMIT ?",
        (*params, limit),
    )
    return [_enrich_policy(store, row, day) for row in rows]


def cancel_policy(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    policy = _policy_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if policy["status"] == "cancelled":
        raise ConflictError(
            f"policy {policy['code']} is already cancelled",
            code="invalid_transition",
        )
    open_claims = store.one(
        "SELECT COUNT(*) AS n FROM insurance_claims"
        " WHERE policy_code = ?"
        " AND status IN ('reported', 'under-review', 'approved')",
        (policy["code"],),
    )
    if open_claims and int(open_claims["n"]) > 0:
        raise ConflictError(
            f"policy {policy['code']} has {open_claims['n']} open"
            " claim(s); settle or close them before cancelling",
            code="open_claims",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE insurance_policies SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?,"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (day, reason, day, now_iso(), policy["code"]),
        )
        store.audit(
            conn,
            actor,
            "insurance.policy_cancel",
            "insurance_policy",
            str(policy["code"]),
            f"cancelled on {day}: {reason}",
        )
    return get_policy(store, str(policy["code"]), as_of=day)


def record_premium_payment(
    store: Store,
    actor: str,
    code: str,
    *,
    seq: int,
    amount: str,
    on: str | None = None,
) -> Row:
    policy = _policy_row(store, code)
    seq = validate_int(seq, "seq", minimum=1, maximum=12)
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    day = date_or_today(on, "on")
    row = store.one(
        "SELECT * FROM premium_installments WHERE policy_code = ? AND seq = ?",
        (policy["code"], seq),
    )
    if row is None:
        raise NotFoundError(
            f"policy {policy['code']} has no installment {seq}",
            code="installment_not_found",
        )
    outstanding = int(row["amount_cents"]) - int(row["paid_cents"])
    if amount_cents > outstanding:
        raise ConflictError(
            f"payment {amount_cents} exceeds the {outstanding} cents"
            f" outstanding on installment {seq}",
            code="overpayment",
        )
    paid = int(row["paid_cents"]) + amount_cents
    paid_on = day if paid == int(row["amount_cents"]) else row["paid_on"]
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE premium_installments SET paid_cents = ?,"
            " paid_on = ?, updated_at = ? WHERE id = ?",
            (paid, paid_on, now_iso(), row["id"]),
        )
        store.audit(
            conn,
            actor,
            "insurance.premium_payment",
            "insurance_policy",
            str(policy["code"]),
            f"installment {seq}: paid {amount_cents} cents"
            f" ({paid}/{row['amount_cents']})",
        )
    return get_policy(store, str(policy["code"]), as_of=day)


def _enrich_claim(store: Store, claim: Row, as_of: str) -> Row:
    policy = _policy_row(store, str(claim["policy_code"]))
    claim["policy_kind"] = policy["kind"]
    claim["insurer"] = policy["insurer"]
    claim["deductible_cents"] = policy["deductible_cents"]
    claim["coverage_limit_cents"] = policy["coverage_limit_cents"]
    if claim["approved_cents"] is not None:
        claim["outstanding_cents"] = int(claim["approved_cents"]) - int(
            claim["paid_cents"]
        )
    else:
        used = _used_limit_cents(
            store, str(claim["policy_code"]), exclude=str(claim["code"])
        )
        claim["indicative_approved_cents"] = approved_amount_cents(
            int(claim["claimed_cents"]),
            int(policy["coverage_limit_cents"]),
            used,
            int(policy["deductible_cents"]),
        )
        claim["outstanding_cents"] = 0
    claim["days_open"] = days_between(
        str(claim["reported_on"]),
        str(claim["settled_on"] or as_of),
    )
    stale_after = CLAIM_STALE_DAYS.get(str(claim["status"]))
    claim["stale"] = bool(
        stale_after is not None
        and days_between(str(claim["status_changed_on"]), as_of) > stale_after
    )
    return claim


def create_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    policy_code: str,
    loss_kind: str,
    occurred_on: str,
    description: str,
    claimed: str,
    incident_id: int | None = None,
    handler_code: str | None = None,
    adjuster: str = "",
    late_report_reason: str = "",
    late_approved_by: str | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "claim code")
    policy = _policy_row(store, policy_code)
    loss_kind = validate_choice(loss_kind, LOSS_KINDS, "loss_kind")
    if loss_kind not in COVERED_LOSSES[str(policy["kind"])]:
        raise ConflictError(
            f"a {policy['kind']} policy does not answer for" f" {loss_kind} losses",
            code="loss_not_covered",
        )
    occurred = parse_date(occurred_on, "occurred_on")
    reported = date_or_today(on, "on")
    if occurred > reported:
        raise ValidationError(
            f"occurred_on {occurred} is after the report date {reported}",
            code="date_order",
        )
    if not policy["starts_on"] <= occurred <= policy["ends_on"]:
        raise ConflictError(
            f"loss on {occurred} is outside policy {policy['code']}"
            f" period {policy['starts_on']}..{policy['ends_on']}",
            code="outside_policy_period",
        )
    description = validate_text(description, "description", max_len=500)
    claimed_cents = money_cents(claimed, "claimed")
    if claimed_cents <= 0:
        raise ValidationError("claimed must be positive", code="money_range")
    incident = None
    if incident_id is not None:
        incident_id = validate_int(incident_id, "incident_id", minimum=1)
        incident = store.one("SELECT * FROM incidents WHERE id = ?", (incident_id,))
        if incident is None:
            raise NotFoundError(
                f"incident {incident_id} does not exist",
                code="incident_not_found",
            )
        if incident["occurred_on"] != occurred:
            raise ConflictError(
                f"incident {incident_id} occurred on"
                f" {incident['occurred_on']}, not {occurred}",
                code="incident_date_mismatch",
            )
        if loss_kind not in INCIDENT_LOSSES[str(incident["kind"])]:
            raise ConflictError(
                f"a {incident['kind']} incident does not ground a"
                f" {loss_kind} claim",
                code="incident_loss_mismatch",
            )
        duplicate = store.one(
            "SELECT code FROM insurance_claims WHERE incident_id = ?"
            " AND status NOT IN ('denied', 'withdrawn')",
            (incident_id,),
        )
        if duplicate:
            raise ConflictError(
                f"incident {incident_id} already grounds claim" f" {duplicate['code']}",
                code="incident_already_claimed",
            )
    handler = None
    if handler_code:
        handler = keepers.require_active_keeper(
            store, handler_code, "handle an insurance claim"
        )
    adjuster = optional_text(adjuster, "adjuster", max_len=120)
    late_reason = optional_text(late_report_reason, "late_report_reason", max_len=300)
    if days_between(occurred, reported) > REPORT_WINDOW_DAYS:
        if not late_reason or not late_approved_by:
            raise ConflictError(
                f"reported {days_between(occurred, reported)} days"
                f" after the loss, past the {REPORT_WINDOW_DAYS}-day"
                " window; a late report needs a reason approved by a"
                " senior keeper or manager",
                code="late_report",
            )
        approver = keepers.require_active_keeper(
            store, late_approved_by, "approve a late claim report"
        )
        if approver["role"] not in keepers.SENIOR_ROLES:
            raise ConflictError(
                f"{approver['code']} is a {approver['role']}; a late"
                " report needs a senior keeper or manager",
                code="late_report_role",
            )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM insurance_claims WHERE code = ?", (code,)):
        raise ConflictError(
            f"insurance claim {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO insurance_claims (code, policy_code,"
            " incident_id, loss_kind, occurred_on, reported_on,"
            " description, claimed_cents, handler_code, adjuster,"
            " late_report_reason, status_changed_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                policy["code"],
                incident["id"] if incident else None,
                loss_kind,
                occurred,
                reported,
                description,
                claimed_cents,
                handler["code"] if handler else None,
                adjuster,
                late_reason,
                reported,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "insurance.claim_create",
            "insurance_claim",
            code,
            f"{loss_kind} on {occurred} against {policy['code']},"
            f" claimed {claimed_cents} cents",
        )
    return get_claim(store, code, as_of=reported)


def get_claim(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_claim(store, _claim_row(store, code), day)


def list_claims(
    store: Store,
    *,
    policy_code: str | None = None,
    status: str | None = None,
    loss_kind: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if policy_code:
        clauses.append("policy_code = ?")
        params.append(_policy_row(store, policy_code)["code"])
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, CLAIM_STATUSES, "status"))
    if loss_kind:
        clauses.append("loss_kind = ?")
        params.append(validate_choice(loss_kind, LOSS_KINDS, "loss_kind"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM insurance_claims{where}"  # noqa: S608
        " ORDER BY reported_on, code LIMIT ?",
        (*params, limit),
    )
    return [_enrich_claim(store, row, day) for row in rows]


def _set_claim_status(
    store: Store,
    actor: str,
    claim: Row,
    status: str,
    day: str,
    detail: str,
    extra_sql: str = "",
    extra_params: tuple[object, ...] = (),
) -> Row:
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE insurance_claims SET status = ?,"  # noqa: S608
            f" status_changed_on = ?, updated_at = ?{extra_sql}"
            " WHERE code = ?",
            (status, day, now_iso(), *extra_params, claim["code"]),
        )
        store.audit(
            conn,
            actor,
            f"insurance.claim_{status.replace('-', '_')}",
            "insurance_claim",
            str(claim["code"]),
            detail,
        )
    return get_claim(store, str(claim["code"]), as_of=day)


def start_claim_review(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    claim = _claim_row(store, code)
    day = date_or_today(on, "on")
    if claim["status"] != "reported":
        raise ConflictError(
            f"claim {claim['code']} is {claim['status']}, not reported",
            code="invalid_transition",
        )
    return _set_claim_status(
        store, actor, claim, "under-review", day, f"review started on {day}"
    )


def approve_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    approved_by: str,
    on: str | None = None,
) -> Row:
    claim = _claim_row(store, code)
    day = date_or_today(on, "on")
    if claim["status"] not in ("reported", "under-review"):
        raise ConflictError(
            f"claim {claim['code']} is {claim['status']}; only a"
            " reported or under-review claim can be approved",
            code="invalid_transition",
        )
    approver = keepers.require_active_keeper(
        store, approved_by, "approve an insurance claim"
    )
    if approver["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"{approver['code']} is a {approver['role']}; claim"
            " approval needs a senior keeper or manager",
            code="approval_role",
        )
    if claim["handler_code"] and approver["code"] == claim["handler_code"]:
        raise ConflictError(
            "the claim handler cannot approve their own claim",
            code="approval_not_independent",
        )
    policy = _policy_row(store, str(claim["policy_code"]))
    used = _used_limit_cents(
        store, str(claim["policy_code"]), exclude=str(claim["code"])
    )
    approved = approved_amount_cents(
        int(claim["claimed_cents"]),
        int(policy["coverage_limit_cents"]),
        used,
        int(policy["deductible_cents"]),
    )
    if approved == 0:
        raise ConflictError(
            f"the deductible and remaining limit leave nothing to"
            f" approve on claim {claim['code']}; deny it with a"
            " reason instead",
            code="nothing_to_approve",
        )
    return _set_claim_status(
        store,
        actor,
        claim,
        "approved",
        day,
        f"approved {approved} of {claim['claimed_cents']} cents"
        f" (deductible {policy['deductible_cents']}, limit used"
        f" {used}) by {approver['code']}",
        extra_sql=", approved_cents = ?, approved_by = ?",
        extra_params=(approved, approver["code"]),
    )


def deny_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    claim = _claim_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if claim["status"] not in ("reported", "under-review"):
        raise ConflictError(
            f"claim {claim['code']} is {claim['status']}; only a"
            " reported or under-review claim can be denied",
            code="invalid_transition",
        )
    return _set_claim_status(
        store,
        actor,
        claim,
        "denied",
        day,
        f"denied on {day}: {reason}",
        extra_sql=", denial_reason = ?",
        extra_params=(reason,),
    )


def withdraw_claim(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    claim = _claim_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if claim["status"] not in ("reported", "under-review"):
        raise ConflictError(
            f"claim {claim['code']} is {claim['status']}; only a"
            " reported or under-review claim can be withdrawn",
            code="invalid_transition",
        )
    return _set_claim_status(
        store,
        actor,
        claim,
        "withdrawn",
        day,
        f"withdrawn on {day}: {reason}",
        extra_sql=", withdraw_reason = ?",
        extra_params=(reason,),
    )


def record_claim_payment(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: str,
    on: str | None = None,
) -> Row:
    claim = _claim_row(store, code)
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    day = date_or_today(on, "on")
    if claim["status"] != "approved":
        raise ConflictError(
            f"claim {claim['code']} is {claim['status']}; only an"
            " approved claim can be paid",
            code="invalid_transition",
        )
    approved = int(claim["approved_cents"] or 0)
    outstanding = approved - int(claim["paid_cents"])
    if amount_cents > outstanding:
        raise ConflictError(
            f"payment {amount_cents} exceeds the {outstanding} cents"
            f" outstanding on claim {claim['code']}",
            code="overpayment",
        )
    paid = int(claim["paid_cents"]) + amount_cents
    settled = paid == approved
    return _set_claim_status(
        store,
        actor,
        claim,
        "settled" if settled else "approved",
        day,
        f"paid {amount_cents} cents ({paid}/{approved})"
        + ("; settled" if settled else ""),
        extra_sql=", paid_cents = ?, settled_on = ?",
        extra_params=(paid, day if settled else None),
    )


def due_insurance(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Coverage gaps, expiring policies, overdue premiums, stale claims."""
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []
    for kind in REQUIRED_KINDS:
        covering = store.one(
            "SELECT code FROM insurance_policies WHERE kind = ?"
            " AND status = 'active' AND starts_on <= ? AND ends_on >= ?",
            (kind, day, day),
        )
        if covering is None:
            rows.append(
                {
                    "code": kind,
                    "kind": kind,
                    "reason": "coverage-gap",
                    "detail": f"no active {kind} policy covers {day}",
                    "due_on": day,
                    "overdue": True,
                }
            )
    for policy in list_policies(store, status="active", as_of=day, limit=1000):
        if 0 <= int(policy["days_to_expiry"]) <= RENEWAL_WARNING_DAYS:
            rows.append(
                {
                    "code": policy["code"],
                    "kind": policy["kind"],
                    "reason": "expiring",
                    "detail": f"expires {policy['ends_on']}"
                    f" ({policy['days_to_expiry']} days)",
                    "due_on": policy["ends_on"],
                    "overdue": False,
                }
            )
        for row in policy["installments"]:
            if not row["overdue"]:
                continue
            late = days_between(str(row["due_on"]), day)
            rows.append(
                {
                    "code": policy["code"],
                    "kind": policy["kind"],
                    "reason": "premium-overdue",
                    "detail": f"installment {row['seq']} due"
                    f" {row['due_on']} is {late} days late,"
                    f" {row['outstanding_cents']} cents outstanding"
                    + (
                        "; insurer may lapse the policy"
                        if late > LAPSE_RISK_DAYS
                        else ""
                    ),
                    "due_on": row["due_on"],
                    "overdue": True,
                }
            )
    for claim in list_claims(store, as_of=day, limit=1000):
        if claim["stale"]:
            rows.append(
                {
                    "code": claim["code"],
                    "kind": claim["policy_kind"],
                    "reason": "claim-stale",
                    "detail": f"claim {claim['status']} since"
                    f" {claim['status_changed_on']}",
                    "due_on": add_days(
                        str(claim["status_changed_on"]),
                        CLAIM_STALE_DAYS[str(claim["status"])],
                    ),
                    "overdue": True,
                }
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"]), str(r["reason"])))
    return rows


def insurance_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_kind: list[Row] = []
    for kind in POLICY_KINDS:
        policies = store.all("SELECT * FROM insurance_policies WHERE kind = ?", (kind,))
        claims = store.all(
            "SELECT c.* FROM insurance_claims c"
            " JOIN insurance_policies p ON p.code = c.policy_code"
            " WHERE p.kind = ?",
            (kind,),
        )
        premium = sum(int(p["premium_cents"]) for p in policies)
        paid = sum(int(c["paid_cents"]) for c in claims)
        by_kind.append(
            {
                "kind": kind,
                "policies": len(policies),
                "active_policies": sum(1 for p in policies if p["status"] == "active"),
                "coverage_limit_cents": sum(
                    int(p["coverage_limit_cents"])
                    for p in policies
                    if p["status"] == "active" and p["starts_on"] <= day <= p["ends_on"]
                ),
                "premium_cents": premium,
                "claims": len(claims),
                "open_claims": sum(
                    1
                    for c in claims
                    if c["status"] in ("reported", "under-review", "approved")
                ),
                "claimed_cents": sum(int(c["claimed_cents"]) for c in claims),
                "approved_cents": sum(int(c["approved_cents"] or 0) for c in claims),
                "paid_cents": paid,
                "loss_ratio_percent": percent(paid, premium) if premium else 0.0,
            }
        )
    return {
        "as_of": day,
        "by_kind": by_kind,
        "policies": sum(int(r["policies"]) for r in by_kind),
        "claims": sum(int(r["claims"]) for r in by_kind),
        "open_claims": sum(int(r["open_claims"]) for r in by_kind),
        "premium_cents": sum(int(r["premium_cents"]) for r in by_kind),
        "paid_cents": sum(int(r["paid_cents"]) for r in by_kind),
        "coverage_gaps": [
            row["kind"]
            for row in due_insurance(store, as_of=day)
            if row["reason"] == "coverage-gap"
        ],
    }
