"""Partnerships: agreements, obligations, contributions, reviews.

An aquarium works through other institutions -- universities for
research, conservation NGOs in the field, schools networks,
sister aquariums for animal exchanges, companies for sponsorship.
This module governs those agreements so they do not live in
someone's inbox:

* A partnership walks ``draft -> active -> expired`` with
  ``suspended`` and ``terminated`` exits. Activation needs a
  senior keeper or manager as signatory, a named contact on each
  side, and a term. An exclusive partnership blocks another
  active exclusive partnership of the same kind overlapping it,
  so exclusivity is never promised twice.
* Obligations are the deliverables each side owes: owner (us,
  them or joint), due date inside the term, completion only with
  evidence. Overdue obligations surface in the due list and
  block renewal until settled or waived by a senior.
* Contributions record what the partner pledged -- cash or
  in-kind valued in cents -- against what actually arrived.
  Receipts accumulate and may not overrun the pledge; a partner
  behind on a due contribution is visible in the due list.
* Reviews fall due on a derived annual schedule (each anniversary
  of activation, plus a final review at term end) and score the
  partnership 1-5. A review below 3 needs a recorded action plan
  before the partnership may renew.
* Renewal creates the successor agreement starting the day after
  the current term ends and naming its predecessor; the old
  agreement expires into it. Termination respects the notice
  period in the agreement unless a senior waives it with a
  reason. Suspension needs a reason and blocks new obligations
  and contribution receipts until reinstated.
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

PARTNER_KINDS = (
    "university",
    "conservation-ngo",
    "school-network",
    "sister-aquarium",
    "company",
    "government",
    "community",
    "other",
)
AGREEMENT_KINDS = (
    "research",
    "conservation",
    "education",
    "animal-exchange",
    "sponsorship",
    "services",
    "general",
)
PARTNERSHIP_STATUSES = (
    "draft",
    "active",
    "suspended",
    "expired",
    "terminated",
)
OBLIGATION_OWNERS = ("us", "them", "joint")
OBLIGATION_STATUSES = ("pending", "complete", "waived")
CONTRIBUTION_KINDS = ("cash", "in-kind")
REVIEW_STATUSES = ("pending", "complete")
MAX_TERM_DAYS = 10 * 366
EXPIRING_SOON_DAYS = 90
POOR_REVIEW_SCORE = 3


def review_due_dates(starts_on: str, ends_on: str) -> list[str]:
    """Annual reviews on each anniversary, plus one at term end."""
    dates: list[str] = []
    step = 12
    while True:
        due = add_months(starts_on, step)
        if due >= ends_on:
            break
        dates.append(due)
        step += 12
    dates.append(ends_on)
    return dates


def _partnership_row(store: Store, code: str) -> Row:
    code = validate_code(code, "partnership code")
    row = store.one("SELECT * FROM partnerships WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"partnership {code} does not exist",
            code="partnership_not_found",
        )
    return row


def _enrich(store: Store, partnership: Row, as_of: str) -> Row:
    code = partnership["code"]
    totals = store.one(
        "SELECT"
        " (SELECT COALESCE(SUM(pledged_cents), 0)"
        "   FROM partnership_contributions"
        "   WHERE partnership_code = ?) AS pledged,"
        " (SELECT COALESCE(SUM(received_cents), 0)"
        "   FROM partnership_contributions"
        "   WHERE partnership_code = ?) AS received,"
        " (SELECT COUNT(*) FROM partnership_obligations"
        "   WHERE partnership_code = ? AND status = 'pending')"
        "   AS obligations_pending,"
        " (SELECT COUNT(*) FROM partnership_obligations"
        "   WHERE partnership_code = ? AND status = 'pending'"
        "   AND due_on < ?) AS obligations_overdue,"
        " (SELECT COUNT(*) FROM partnership_reviews"
        "   WHERE partnership_code = ? AND status = 'pending')"
        "   AS reviews_pending,"
        " (SELECT COUNT(*) FROM partnership_reviews"
        "   WHERE partnership_code = ? AND status = 'pending'"
        "   AND due_on < ?) AS reviews_overdue",
        (code, code, code, code, as_of, code, code, as_of),
    )
    partnership.update({k: int(v) for k, v in (totals or {}).items()})
    partnership["pledged_cents"] = partnership.pop("pledged")
    partnership["received_cents"] = partnership.pop("received")
    partnership["contribution_shortfall_cents"] = int(
        partnership["pledged_cents"]
    ) - int(partnership["received_cents"])
    partnership["days_to_end"] = (
        days_between(as_of, str(partnership["ends_on"]))
        if partnership["ends_on"]
        else None
    )
    latest = store.one(
        "SELECT * FROM partnership_reviews"
        " WHERE partnership_code = ? AND status = 'complete'"
        " ORDER BY reviewed_on DESC, seq DESC LIMIT 1",
        (code,),
    )
    partnership["latest_review_score"] = int(latest["score"]) if latest else None
    return partnership


def create_partnership(
    store: Store,
    actor: str,
    *,
    code: str,
    partner_name: str,
    partner_kind: str,
    agreement_kind: str,
    title: str,
    our_contact_code: str | None = None,
    their_contact: str = "",
    exclusive: bool = False,
    notice_days: int = 90,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "partnership code")
    partner_name = validate_text(partner_name, "partner_name", max_len=160)
    partner_kind = validate_choice(partner_kind, PARTNER_KINDS, "partner_kind")
    agreement_kind = validate_choice(agreement_kind, AGREEMENT_KINDS, "agreement_kind")
    title = validate_text(title, "title", max_len=200)
    their_contact = optional_text(their_contact, "their_contact", max_len=160)
    notice_days = validate_int(notice_days, "notice_days", minimum=0, maximum=730)
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if our_contact_code:
        keepers.require_active_keeper(
            store, our_contact_code, "be a partnership contact"
        )
    if store.one("SELECT code FROM partnerships WHERE code = ?", (code,)):
        raise ConflictError(f"partnership {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO partnerships (code, partner_name,"
            " partner_kind, agreement_kind, title, our_contact_code,"
            " their_contact, exclusive, notice_days,"
            " status_changed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                partner_name,
                partner_kind,
                agreement_kind,
                title,
                our_contact_code.upper() if our_contact_code else None,
                their_contact,
                int(exclusive),
                notice_days,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "partnership.create",
            "partnership",
            code,
            f"draft {agreement_kind} agreement with {partner_name}"
            f" ({partner_kind})" + ("; exclusive" if exclusive else ""),
        )
    return get_partnership(store, code, as_of=day)


def get_partnership(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    partnership = _enrich(store, _partnership_row(store, code), day)
    partnership["obligations"] = store.all(
        "SELECT * FROM partnership_obligations"
        " WHERE partnership_code = ? ORDER BY due_on, code",
        (partnership["code"],),
    )
    partnership["contributions"] = store.all(
        "SELECT * FROM partnership_contributions"
        " WHERE partnership_code = ? ORDER BY due_on, code",
        (partnership["code"],),
    )
    partnership["reviews"] = store.all(
        "SELECT * FROM partnership_reviews" " WHERE partnership_code = ? ORDER BY seq",
        (partnership["code"],),
    )
    return partnership


def list_partnerships(
    store: Store,
    *,
    agreement_kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if agreement_kind:
        clauses.append("agreement_kind = ?")
        params.append(
            validate_choice(agreement_kind, AGREEMENT_KINDS, "agreement_kind")
        )
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, PARTNERSHIP_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM partnerships{where}"  # noqa: S608
        " ORDER BY partner_name, code LIMIT ?",
        (*params, limit),
    )
    return [_enrich(store, row, day) for row in rows]


def _check_exclusivity(store: Store, partnership: Row, starts: str, ends: str) -> None:
    if not partnership["exclusive"]:
        return
    clash = store.one(
        "SELECT code, partner_name FROM partnerships"
        " WHERE agreement_kind = ? AND exclusive = 1"
        " AND status IN ('active', 'suspended') AND code != ?"
        " AND starts_on <= ? AND ends_on >= ?",
        (partnership["agreement_kind"], partnership["code"], ends, starts),
    )
    if clash:
        raise ConflictError(
            f"exclusive {partnership['agreement_kind']} partnership"
            f" {clash['code']} with {clash['partner_name']} already"
            f" covers part of {starts}..{ends}",
            code="exclusivity_clash",
        )


def activate_partnership(
    store: Store,
    actor: str,
    code: str,
    *,
    starts_on: str,
    ends_on: str,
    signed_by: str,
    our_contact_code: str | None = None,
    their_contact: str = "",
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError(
            f"ends_on {ends} must be after starts_on {starts}",
            code="date_order",
        )
    if days_between(starts, ends) > MAX_TERM_DAYS:
        raise ValidationError(
            "a partnership term may span at most ten years",
            code="date_range",
        )
    day = date_or_today(on, "on")
    if partnership["status"] != "draft":
        raise ConflictError(
            f"partnership {partnership['code']} is"
            f" {partnership['status']}; only a draft can activate",
            code="invalid_transition",
        )
    signatory = keepers.require_active_keeper(store, signed_by, "sign a partnership")
    if signatory["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {signatory['code']} is a {signatory['role']};"
            " only a senior keeper or manager may sign a"
            " partnership",
            code="senior_required",
        )
    our_contact = our_contact_code or partnership["our_contact_code"]
    if not our_contact:
        raise ConflictError(
            f"partnership {partnership['code']} has no contact on" " our side",
            code="contact_required",
        )
    keepers.require_active_keeper(store, str(our_contact), "be a partnership contact")
    their = optional_text(their_contact, "their_contact", max_len=160) or str(
        partnership["their_contact"]
    )
    if not their:
        raise ConflictError(
            f"partnership {partnership['code']} has no named"
            " contact on the partner side",
            code="contact_required",
        )
    _check_exclusivity(store, partnership, starts, ends)
    reviews = review_due_dates(starts, ends)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnerships SET status = 'active',"
            " starts_on = ?, ends_on = ?, signed_by = ?,"
            " our_contact_code = ?, their_contact = ?,"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (
                starts,
                ends,
                signatory["code"],
                str(our_contact).upper(),
                their,
                day,
                now_iso(),
                partnership["code"],
            ),
        )
        for seq, due_on in enumerate(reviews, start=1):
            conn.execute(
                "INSERT INTO partnership_reviews"
                " (partnership_code, seq, due_on, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?)",
                (partnership["code"], seq, due_on, now_iso(), now_iso()),
            )
        store.audit(
            conn,
            actor,
            "partnership.active",
            "partnership",
            str(partnership["code"]),
            f"signed by {signatory['code']}, {starts}..{ends};"
            f" {len(reviews)} review(s) scheduled",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def _require_live(partnership: Row, what: str) -> None:
    if partnership["status"] != "active":
        raise ConflictError(
            f"partnership {partnership['code']} is"
            f" {partnership['status']}; {what} needs an active"
            " partnership",
            code="invalid_transition",
        )


def add_obligation(
    store: Store,
    actor: str,
    code: str,
    *,
    obligation_code: str,
    title: str,
    owner: str,
    due_on: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    obligation_code = validate_code(obligation_code, "obligation code")
    title = validate_text(title, "title", max_len=200)
    owner = validate_choice(owner, OBLIGATION_OWNERS, "owner")
    due = parse_date(due_on, "due_on")
    day = date_or_today(on, "on")
    _require_live(partnership, "adding obligations")
    if not (str(partnership["starts_on"]) <= due <= str(partnership["ends_on"])):
        raise ValidationError(
            f"obligation due_on {due} is outside the term"
            f" {partnership['starts_on']}..{partnership['ends_on']}",
            code="date_range",
        )
    if store.one(
        "SELECT code FROM partnership_obligations"
        " WHERE partnership_code = ? AND code = ?",
        (partnership["code"], obligation_code),
    ):
        raise ConflictError(
            f"obligation {obligation_code} already exists on"
            f" partnership {partnership['code']}",
            code="already_exists",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO partnership_obligations"
            " (partnership_code, code, title, owner, due_on,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                partnership["code"],
                obligation_code,
                title,
                owner,
                due,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "partnership.obligation_add",
            "partnership",
            str(partnership["code"]),
            f"obligation {obligation_code} ({owner}) due {due}:" f" {title}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def _obligation_row(store: Store, partnership_code: str, obligation_code: str) -> Row:
    obligation_code = validate_code(obligation_code, "obligation code")
    row = store.one(
        "SELECT * FROM partnership_obligations"
        " WHERE partnership_code = ? AND code = ?",
        (partnership_code, obligation_code),
    )
    if row is None:
        raise NotFoundError(
            f"obligation {obligation_code} does not exist on"
            f" partnership {partnership_code}",
            code="obligation_not_found",
        )
    return row


def complete_obligation(
    store: Store,
    actor: str,
    code: str,
    obligation_code: str,
    *,
    evidence: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    obligation = _obligation_row(store, str(partnership["code"]), obligation_code)
    evidence = validate_text(evidence, "evidence", max_len=300)
    day = date_or_today(on, "on")
    if obligation["status"] != "pending":
        raise ConflictError(
            f"obligation {obligation['code']} is already" f" {obligation['status']}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnership_obligations SET status = 'complete',"
            " completed_on = ?, evidence = ?, updated_at = ?"
            " WHERE partnership_code = ? AND code = ?",
            (day, evidence, now_iso(), partnership["code"], obligation["code"]),
        )
        store.audit(
            conn,
            actor,
            "partnership.obligation_complete",
            "partnership",
            str(partnership["code"]),
            f"obligation {obligation['code']} complete on {day}:" f" {evidence}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def waive_obligation(
    store: Store,
    actor: str,
    code: str,
    obligation_code: str,
    *,
    reason: str,
    waived_by: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    obligation = _obligation_row(store, str(partnership["code"]), obligation_code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    approver = keepers.require_active_keeper(store, waived_by, "waive an obligation")
    if approver["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {approver['code']} is a {approver['role']};"
            " only a senior keeper or manager may waive an"
            " obligation",
            code="senior_required",
        )
    if obligation["status"] != "pending":
        raise ConflictError(
            f"obligation {obligation['code']} is already" f" {obligation['status']}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnership_obligations SET status = 'waived',"
            " completed_on = ?, evidence = ?, updated_at = ?"
            " WHERE partnership_code = ? AND code = ?",
            (
                day,
                f"waived by {approver['code']}: {reason}",
                now_iso(),
                partnership["code"],
                obligation["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "partnership.obligation_waive",
            "partnership",
            str(partnership["code"]),
            f"obligation {obligation['code']} waived by"
            f" {approver['code']}: {reason}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def add_contribution(
    store: Store,
    actor: str,
    code: str,
    *,
    contribution_code: str,
    kind: str,
    pledged: str,
    due_on: str,
    description: str = "",
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    contribution_code = validate_code(contribution_code, "contribution code")
    kind = validate_choice(kind, CONTRIBUTION_KINDS, "kind")
    pledged_cents = money_cents(pledged, "pledged")
    if pledged_cents <= 0:
        raise ValidationError("pledged must be positive", code="money_range")
    due = parse_date(due_on, "due_on")
    description = optional_text(description, "description", max_len=300)
    day = date_or_today(on, "on")
    _require_live(partnership, "adding contributions")
    if not (str(partnership["starts_on"]) <= due <= str(partnership["ends_on"])):
        raise ValidationError(
            f"contribution due_on {due} is outside the term"
            f" {partnership['starts_on']}..{partnership['ends_on']}",
            code="date_range",
        )
    if store.one(
        "SELECT code FROM partnership_contributions"
        " WHERE partnership_code = ? AND code = ?",
        (partnership["code"], contribution_code),
    ):
        raise ConflictError(
            f"contribution {contribution_code} already exists on"
            f" partnership {partnership['code']}",
            code="already_exists",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO partnership_contributions"
            " (partnership_code, code, kind, pledged_cents, due_on,"
            " description, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                partnership["code"],
                contribution_code,
                kind,
                pledged_cents,
                due,
                description,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "partnership.contribution_add",
            "partnership",
            str(partnership["code"]),
            f"{kind} contribution {contribution_code} pledged"
            f" {pledged_cents} cents due {due}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def receive_contribution(
    store: Store,
    actor: str,
    code: str,
    contribution_code: str,
    *,
    amount: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    contribution_code = validate_code(contribution_code, "contribution code")
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("amount must be positive", code="money_range")
    day = date_or_today(on, "on")
    _require_live(partnership, "receiving contributions")
    contribution = store.one(
        "SELECT * FROM partnership_contributions"
        " WHERE partnership_code = ? AND code = ?",
        (partnership["code"], contribution_code),
    )
    if contribution is None:
        raise NotFoundError(
            f"contribution {contribution_code} does not exist on"
            f" partnership {partnership['code']}",
            code="contribution_not_found",
        )
    if int(contribution["received_cents"]) + amount_cents > int(
        contribution["pledged_cents"]
    ):
        raise ConflictError(
            f"receiving {amount_cents} would overrun contribution"
            f" {contribution_code}"
            f" ({contribution['received_cents']} of"
            f" {contribution['pledged_cents']} cents received)",
            code="contribution_overrun",
        )
    with store.mutate(actor) as conn:
        received = int(contribution["received_cents"]) + amount_cents
        conn.execute(
            "UPDATE partnership_contributions"
            " SET received_cents = ?, received_on = ?,"
            " updated_at = ?"
            " WHERE partnership_code = ? AND code = ?",
            (
                received,
                day
                if received == int(contribution["pledged_cents"])
                else contribution["received_on"],
                now_iso(),
                partnership["code"],
                contribution_code,
            ),
        )
        store.audit(
            conn,
            actor,
            "partnership.contribution_receive",
            "partnership",
            str(partnership["code"]),
            f"received {amount_cents} cents of contribution"
            f" {contribution_code} on {day}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def complete_review(
    store: Store,
    actor: str,
    code: str,
    *,
    seq: int,
    score: int,
    summary: str,
    action_plan: str = "",
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    seq = validate_int(seq, "seq", minimum=1, maximum=50)
    score = validate_int(score, "score", minimum=1, maximum=5)
    summary = validate_text(summary, "summary", max_len=500)
    action_plan = optional_text(action_plan, "action_plan", max_len=500)
    day = date_or_today(on, "on")
    review = store.one(
        "SELECT * FROM partnership_reviews" " WHERE partnership_code = ? AND seq = ?",
        (partnership["code"], seq),
    )
    if review is None:
        raise NotFoundError(
            f"partnership {partnership['code']} has no review {seq}",
            code="review_not_found",
        )
    if review["status"] != "pending":
        raise ConflictError(
            f"review {seq} is already {review['status']}",
            code="invalid_transition",
        )
    earlier = store.one(
        "SELECT seq FROM partnership_reviews"
        " WHERE partnership_code = ? AND seq < ?"
        " AND status = 'pending' ORDER BY seq",
        (partnership["code"], seq),
    )
    if earlier:
        raise ConflictError(
            f"review {earlier['seq']} is still pending; reviews" " complete in order",
            code="review_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnership_reviews SET status = 'complete',"
            " reviewed_on = ?, score = ?, summary = ?,"
            " action_plan = ?, updated_at = ?"
            " WHERE partnership_code = ? AND seq = ?",
            (day, score, summary, action_plan, now_iso(), partnership["code"], seq),
        )
        store.audit(
            conn,
            actor,
            "partnership.review",
            "partnership",
            str(partnership["code"]),
            f"review {seq} scored {score}/5 on {day}: {summary}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def suspend_partnership(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    _require_live(partnership, "suspension")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnerships SET status = 'suspended',"
            " status_reason = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (reason, day, now_iso(), partnership["code"]),
        )
        store.audit(
            conn,
            actor,
            "partnership.suspended",
            "partnership",
            str(partnership["code"]),
            f"suspended on {day}: {reason}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def reinstate_partnership(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    partnership = _partnership_row(store, code)
    day = date_or_today(on, "on")
    if partnership["status"] != "suspended":
        raise ConflictError(
            f"partnership {partnership['code']} is"
            f" {partnership['status']}; only a suspended partnership"
            " can be reinstated",
            code="invalid_transition",
        )
    if day > str(partnership["ends_on"]):
        raise ConflictError(
            f"partnership term ended {partnership['ends_on']}; it"
            " can no longer be reinstated",
            code="after_term",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnerships SET status = 'active',"
            " status_reason = '', status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, now_iso(), partnership["code"]),
        )
        store.audit(
            conn,
            actor,
            "partnership.reinstated",
            "partnership",
            str(partnership["code"]),
            f"reinstated on {day}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def terminate_partnership(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    notice_given_on: str | None = None,
    notice_waived_by: str | None = None,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if partnership["status"] not in ("active", "suspended", "draft"):
        raise ConflictError(
            f"partnership {partnership['code']} is already" f" {partnership['status']}",
            code="invalid_transition",
        )
    notice_days = int(partnership["notice_days"])
    if partnership["status"] != "draft" and notice_days:
        if notice_waived_by:
            approver = keepers.require_active_keeper(
                store, notice_waived_by, "waive partnership notice"
            )
            if approver["role"] not in keepers.SENIOR_ROLES:
                raise ConflictError(
                    f"keeper {approver['code']} is a"
                    f" {approver['role']}; only a senior keeper or"
                    " manager may waive the notice period",
                    code="senior_required",
                )
        elif notice_given_on:
            given = parse_date(notice_given_on, "notice_given_on")
            earliest = add_days(given, notice_days)
            if day < earliest:
                raise ConflictError(
                    f"notice given {given} with {notice_days} days'"
                    f" notice means termination cannot take effect"
                    f" before {earliest}",
                    code="notice_period",
                )
        else:
            raise ConflictError(
                f"partnership {partnership['code']} requires"
                f" {notice_days} days' notice; record when notice"
                " was given or a senior waiver",
                code="notice_required",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnerships SET status = 'terminated',"
            " status_reason = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (reason, day, now_iso(), partnership["code"]),
        )
        store.audit(
            conn,
            actor,
            "partnership.terminated",
            "partnership",
            str(partnership["code"]),
            f"terminated on {day}: {reason}",
        )
    return get_partnership(store, str(partnership["code"]), as_of=day)


def renew_partnership(
    store: Store,
    actor: str,
    code: str,
    *,
    new_code: str,
    ends_on: str,
    signed_by: str,
    on: str | None = None,
) -> Row:
    partnership = _partnership_row(store, code)
    new_code = validate_code(new_code, "partnership code")
    ends = parse_date(ends_on, "ends_on")
    day = date_or_today(on, "on")
    if partnership["status"] not in ("active", "expired"):
        raise ConflictError(
            f"partnership {partnership['code']} is"
            f" {partnership['status']}; only an active or expired"
            " partnership can renew",
            code="invalid_transition",
        )
    starts = add_days(str(partnership["ends_on"]), 1)
    if ends <= starts:
        raise ValidationError(
            f"renewal ends_on {ends} must be after its start"
            f" {starts} (the day after the current term ends)",
            code="date_order",
        )
    enriched = _enrich(store, dict(partnership), day)
    if enriched["obligations_overdue"]:
        raise ConflictError(
            f"partnership {partnership['code']} has"
            f" {enriched['obligations_overdue']} overdue"
            " obligation(s); settle or waive them before renewing",
            code="obligations_overdue",
        )
    latest = store.one(
        "SELECT * FROM partnership_reviews"
        " WHERE partnership_code = ? AND status = 'complete'"
        " ORDER BY reviewed_on DESC, seq DESC LIMIT 1",
        (partnership["code"],),
    )
    if (
        latest
        and int(latest["score"]) < POOR_REVIEW_SCORE
        and not latest["action_plan"]
    ):
        raise ConflictError(
            f"latest review scored {latest['score']}/5 with no"
            " action plan; record one before renewing",
            code="action_plan_required",
        )
    if store.one("SELECT code FROM partnerships WHERE code = ?", (new_code,)):
        raise ConflictError(
            f"partnership {new_code} already exists",
            code="already_exists",
        )
    signatory = keepers.require_active_keeper(
        store, signed_by, "sign a partnership renewal"
    )
    if signatory["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {signatory['code']} is a {signatory['role']};"
            " only a senior keeper or manager may sign a renewal",
            code="senior_required",
        )
    successor = dict(partnership)
    successor["code"] = new_code
    _check_exclusivity(store, successor, starts, ends)
    reviews = review_due_dates(starts, ends)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE partnerships SET status = 'expired',"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (day, now_iso(), partnership["code"]),
        )
        conn.execute(
            "INSERT INTO partnerships (code, partner_name,"
            " partner_kind, agreement_kind, title, our_contact_code,"
            " their_contact, exclusive, notice_days, status,"
            " starts_on, ends_on, signed_by, renews_code,"
            " status_changed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                new_code,
                partnership["partner_name"],
                partnership["partner_kind"],
                partnership["agreement_kind"],
                partnership["title"],
                partnership["our_contact_code"],
                partnership["their_contact"],
                partnership["exclusive"],
                partnership["notice_days"],
                starts,
                ends,
                signatory["code"],
                partnership["code"],
                day,
                partnership["notes"],
                now_iso(),
                now_iso(),
            ),
        )
        for seq, due_on in enumerate(reviews, start=1):
            conn.execute(
                "INSERT INTO partnership_reviews"
                " (partnership_code, seq, due_on, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?)",
                (new_code, seq, due_on, now_iso(), now_iso()),
            )
        store.audit(
            conn,
            actor,
            "partnership.renewed",
            "partnership",
            str(partnership["code"]),
            f"renewed as {new_code} {starts}..{ends}, signed by"
            f" {signatory['code']}",
        )
    return get_partnership(store, new_code, as_of=day)


def due_partnerships(store: Store, *, as_of: str | None = None) -> list[Row]:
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

    for obligation in store.all(
        "SELECT o.*, p.partner_name FROM partnership_obligations o"
        " JOIN partnerships p ON p.code = o.partnership_code"
        " WHERE p.status = 'active' AND o.status = 'pending'"
        " AND o.due_on < ? ORDER BY o.due_on",
        (day,),
    ):
        add(
            obligation["partnership_code"],
            "obligation",
            "obligation-overdue",
            str(obligation["due_on"]),
            f"obligation {obligation['code']} ({obligation['owner']})"
            f" with {obligation['partner_name']}:"
            f" {obligation['title']}",
        )
    for contribution in store.all(
        "SELECT c.*, p.partner_name FROM partnership_contributions c"
        " JOIN partnerships p ON p.code = c.partnership_code"
        " WHERE p.status = 'active'"
        " AND c.received_cents < c.pledged_cents AND c.due_on < ?"
        " ORDER BY c.due_on",
        (day,),
    ):
        owed = int(contribution["pledged_cents"]) - int(contribution["received_cents"])
        add(
            contribution["partnership_code"],
            "contribution",
            "contribution-overdue",
            str(contribution["due_on"]),
            f"{contribution['partner_name']} owes {owed} cents"
            f" of {contribution['kind']} contribution"
            f" {contribution['code']}",
        )
    for review in store.all(
        "SELECT r.*, p.partner_name FROM partnership_reviews r"
        " JOIN partnerships p ON p.code = r.partnership_code"
        " WHERE p.status = 'active' AND r.status = 'pending'"
        " AND r.due_on < ? ORDER BY r.due_on",
        (day,),
    ):
        add(
            review["partnership_code"],
            "review",
            "review-overdue",
            str(review["due_on"]),
            f"review {review['seq']} of {review['partner_name']}"
            f" was due {review['due_on']}",
        )
    for partnership in list_partnerships(store, status="active", as_of=day):
        if (
            partnership["days_to_end"] is not None
            and 0 <= int(partnership["days_to_end"]) <= EXPIRING_SOON_DAYS
        ):
            add(
                partnership["code"],
                "partnership",
                "expiring-soon",
                str(partnership["ends_on"]),
                f"{partnership['agreement_kind']} agreement with"
                f" {partnership['partner_name']} ends"
                f" {partnership['ends_on']}; renew or let it lapse",
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"])))
    return rows


def partnership_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    partnerships = list_partnerships(store, as_of=day, limit=1000)
    by_kind: list[Row] = []
    for kind in AGREEMENT_KINDS:
        subset = [p for p in partnerships if p["agreement_kind"] == kind]
        if not subset:
            continue
        pledged = sum(int(p["pledged_cents"]) for p in subset)
        received = sum(int(p["received_cents"]) for p in subset)
        scores = [
            int(p["latest_review_score"])
            for p in subset
            if p["latest_review_score"] is not None
        ]
        by_kind.append(
            {
                "agreement_kind": kind,
                "partnerships": len(subset),
                "active": sum(1 for p in subset if p["status"] == "active"),
                "pledged_cents": pledged,
                "received_cents": received,
                "received_percent": percent(received, pledged),
                "obligations_overdue": sum(
                    int(p["obligations_overdue"]) for p in subset
                ),
                "average_review_score": (
                    round(sum(scores) / len(scores), 1) if scores else None
                ),
            }
        )
    return {
        "as_of": day,
        "partnerships": len(partnerships),
        "active": sum(1 for p in partnerships if p["status"] == "active"),
        "suspended": sum(1 for p in partnerships if p["status"] == "suspended"),
        "exclusive_active": sum(
            1 for p in partnerships if p["status"] == "active" and p["exclusive"]
        ),
        "pledged_cents": sum(int(p["pledged_cents"]) for p in partnerships),
        "received_cents": sum(int(p["received_cents"]) for p in partnerships),
        "obligations_overdue": sum(int(p["obligations_overdue"]) for p in partnerships),
        "by_kind": by_kind,
    }
