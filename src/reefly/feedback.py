"""Visitor feedback and service recovery: cases, SLA, compensation.

A feedback case captures one visitor report -- channel, category,
optional exhibit/event link, visit date, rating and contact -- and
walks it through triage to resolution and closure, with responses,
compensation and reopening along the way.

Rules that make it more than a register:

* Priority is derived, not chosen: safety and accessibility cases
  are urgent, ratings 1-2 are high, 3 is normal, 4-5 low. The SLA
  due date follows the priority (urgent 1 day, high 3, normal 7,
  low 14). Repeat issues -- the same exhibit and category reported
  twice or more in the previous 30 days -- escalate the new case
  one priority level.
* Assignment and responses need active keepers. Resolution needs
  at least one response and a resolution note; a safety case cannot
  close without a linked safety incident or a recorded reference.
* Compensation (refund or voucher) is capped, and above the
  approval threshold needs a senior approver who is not the
  assignee.
* Resolved or closed cases reopen inside a 30-day window, which
  resets the SLA clock and counts against the reopen rate.
* The due list surfaces SLA breaches, unassigned urgent cases,
  stale in-progress work and safety cases missing their link.
"""

from __future__ import annotations

import sqlite3

from reefly import events, exhibits, keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

CHANNELS = ("in-person", "email", "phone", "online", "social", "survey")
CATEGORIES = (
    "exhibit",
    "animals",
    "staff",
    "accessibility",
    "safety",
    "cleanliness",
    "value",
    "other",
)
PRIORITIES = ("low", "normal", "high", "urgent")
STATUSES = ("new", "triaged", "in-progress", "resolved", "closed")
OPEN_STATUSES = ("new", "triaged", "in-progress")
RESPONSE_KINDS = ("acknowledgement", "update", "apology", "resolution")
COMPENSATION_KINDS = ("refund", "voucher")
SLA_DAYS = {"urgent": 1, "high": 3, "normal": 7, "low": 14}
COMPENSATION_CAP_CENTS = 20_000
COMPENSATION_APPROVAL_CENTS = 5_000
REPEAT_WINDOW_DAYS = 30
REPEAT_THRESHOLD = 2
REOPEN_WINDOW_DAYS = 30
STALE_IN_PROGRESS_DAYS = 7
APPROVER_ROLES = ("senior-keeper", "manager")


def derive_priority(category: str, rating: int) -> str:
    if category in ("safety", "accessibility"):
        return "urgent"
    if rating <= 2:
        return "high"
    if rating == 3:
        return "normal"
    return "low"


def _escalate(priority: str) -> str:
    index = PRIORITIES.index(priority)
    return PRIORITIES[min(index + 1, len(PRIORITIES) - 1)]


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _case_row(store: Store, code: str) -> Row:
    code = validate_code(code, "case code")
    row = store.one("SELECT * FROM feedback_cases WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"feedback case {code} does not exist", code="case_not_found"
        )
    return row


def _enrich(store: Store, case: Row, as_of: str) -> Row:
    case["escalated"] = bool(case["escalated"])
    case["responses"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM feedback_responses WHERE case_code = ?",
            (case["code"],),
        )
        or 0
    )
    case["sla_breached"] = bool(
        case["status"] in OPEN_STATUSES and str(case["sla_due_on"]) < as_of
    )
    case["days_open"] = days_between(
        str(case["reported_on"]),
        str(case["resolved_on"] or as_of),
    )
    case["repeat_count"] = _repeat_count(
        store,
        exhibit_code=case["exhibit_code"],
        category=str(case["category"]),
        reported_on=str(case["reported_on"]),
        exclude=str(case["code"]),
    )
    return case


def _repeat_count(
    store: Store,
    *,
    exhibit_code: object,
    category: str,
    reported_on: str,
    exclude: str = "",
) -> int:
    if not exhibit_code:
        return 0
    start = add_days(reported_on, -REPEAT_WINDOW_DAYS)
    value = store.scalar(
        "SELECT COUNT(*) FROM feedback_cases"
        " WHERE exhibit_code = ? AND category = ? AND code != ?"
        " AND reported_on BETWEEN ? AND ?",
        (exhibit_code, category, exclude, start, reported_on),
    )
    return int(value or 0)


def _record_event(
    conn: sqlite3.Connection,
    case_code: str,
    from_status: str,
    to_status: str,
    keeper_code: str | None,
    reason: str,
    on: str,
) -> None:
    conn.execute(
        "INSERT INTO feedback_events (case_code, from_status, to_status,"
        " keeper_code, reason, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (case_code, from_status, to_status, keeper_code, reason, on, now_iso()),
    )


# -- cases


def create_case(
    store: Store,
    actor: str,
    *,
    code: str,
    channel: str,
    category: str,
    rating: int,
    summary: str,
    visit_on: str,
    reported_on: str | None = None,
    exhibit_code: str | None = None,
    event_code: str | None = None,
    contact_name: str = "",
    contact_email: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "case code")
    channel = validate_choice(channel, CHANNELS, "channel")
    category = validate_choice(category, CATEGORIES, "category")
    rating = validate_int(rating, "rating", minimum=1, maximum=5)
    summary = validate_text(summary, "summary", max_len=500)
    visit = date_or_today(visit_on, "visit_on")
    reported = date_or_today(reported_on, "reported_on")
    if reported < visit:
        raise ValidationError(
            f"reported {reported} is before the visit {visit}", code="date_order"
        )
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    event = None
    if event_code:
        event = events.get_event(store, event_code)
        if exhibit is not None and event["exhibit_code"] not in (
            None,
            exhibit["code"],
        ):
            raise ConflictError(
                f"event {event['code']} is in exhibit"
                f" {event['exhibit_code']}, not {exhibit['code']}",
                code="event_exhibit_mismatch",
            )
        if exhibit is None and event["exhibit_code"]:
            exhibit = exhibits.get_exhibit(store, str(event["exhibit_code"]))
    contact_name = optional_text(contact_name, "contact_name", max_len=120)
    contact_email = optional_text(contact_email, "contact_email", max_len=200)
    if contact_email and "@" not in contact_email:
        raise ValidationError("contact_email must contain @", code="invalid_email")
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM feedback_cases WHERE code = ?", (code,)):
        raise ConflictError(
            f"feedback case {code} already exists", code="already_exists"
        )
    priority = derive_priority(category, rating)
    repeats = _repeat_count(
        store,
        exhibit_code=exhibit["code"] if exhibit else None,
        category=category,
        reported_on=reported,
    )
    escalated = repeats >= REPEAT_THRESHOLD
    if escalated:
        priority = _escalate(priority)
    sla_due = add_days(reported, SLA_DAYS[priority])
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO feedback_cases (code, channel, category,"
            " exhibit_code, event_code, visit_on, reported_on, rating,"
            " summary, contact_name, contact_email, priority, sla_due_on,"
            " escalated, status_changed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                channel,
                category,
                exhibit["code"] if exhibit else None,
                event["code"] if event else None,
                visit,
                reported,
                rating,
                summary,
                contact_name,
                contact_email,
                priority,
                sla_due,
                1 if escalated else 0,
                reported,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        _record_event(conn, code, "", "new", None, "case reported", reported)
        store.audit(
            conn,
            actor,
            "feedback.create",
            "feedback_case",
            code,
            f"{category} rating {rating} priority {priority}"
            + (f" escalated after {repeats} repeats" if escalated else ""),
        )
    return get_case(store, code, as_of=reported)


def get_case(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich(store, _case_row(store, code), day)


def list_cases(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    priority: str | None = None,
    exhibit_code: str | None = None,
    assignee_code: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, CATEGORIES, "category"))
    if priority is not None:
        clauses.append("priority = ?")
        params.append(validate_choice(priority, PRIORITIES, "priority"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    if assignee_code is not None:
        clauses.append("assignee_code = ?")
        params.append(validate_code(assignee_code, "assignee code"))
    sql = "SELECT * FROM feedback_cases"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY reported_on DESC, code LIMIT ?"
    params.append(limit)
    return [_enrich(store, row, day) for row in store.all(sql, tuple(params))]


def assign_case(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    if case["status"] not in OPEN_STATUSES:
        raise ConflictError(
            f"case {case['code']} is {case['status']}; assignment is for" " open cases",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "own feedback cases")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE feedback_cases SET assignee_code = ?, updated_at = ?"
            " WHERE code = ?",
            (keeper["code"], now_iso(), case["code"]),
        )
        store.audit(
            conn,
            actor,
            "feedback.assign",
            "feedback_case",
            str(case["code"]),
            f"assigned to {keeper['code']} on {day}",
        )
    return get_case(store, str(case["code"]), as_of=day)


def transition_case(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    keeper_code: str | None = None,
    reason: str = "",
    resolution_note: str = "",
    on: str | None = None,
) -> Row:
    """Move a case: triage, start, resolve, close or reopen.

    ``status`` is the target. Triage needs an assignee (named here
    or already assigned); resolve needs a response and a resolution
    note; close needs safety cases linked; reopening a resolved or
    closed case is the ``in-progress`` target from those states and
    must land inside the reopen window.
    """
    case = _case_row(store, code)
    status = validate_choice(status, STATUSES, "status")
    day = date_or_today(on, "on")
    if day < str(case["reported_on"]):
        raise ValidationError(
            f"transition {day} is before the report {case['reported_on']}",
            code="date_order",
        )
    current = str(case["status"])
    allowed = {
        "new": ("triaged",),
        "triaged": ("in-progress",),
        "in-progress": ("resolved",),
        "resolved": ("closed", "in-progress"),
        "closed": ("in-progress",),
    }
    if status not in allowed[current]:
        raise ConflictError(
            f"case {case['code']} is {current}; it cannot go to {status}",
            code="invalid_transition",
        )
    keeper = None
    if keeper_code:
        keeper = _require_active_keeper(store, keeper_code, "work feedback cases")
    assignee = case["assignee_code"]
    updates: dict[str, object] = {"status": status, "status_changed_on": day}
    if status == "triaged":
        if keeper is not None:
            assignee = keeper["code"]
            updates["assignee_code"] = assignee
        if not assignee:
            raise ConflictError(
                f"case {case['code']} needs an assignee before triage",
                code="assignee_missing",
            )
    if status == "resolved":
        responses = int(
            store.scalar(
                "SELECT COUNT(*) FROM feedback_responses WHERE case_code = ?",
                (case["code"],),
            )
            or 0
        )
        if responses == 0:
            raise ConflictError(
                f"case {case['code']} has no response yet; answer the"
                " visitor before resolving",
                code="response_required",
            )
        note = optional_text(resolution_note, "resolution_note", max_len=500)
        if not note:
            raise ValidationError(
                "resolving needs a resolution note", code="reason_required"
            )
        updates["resolution_note"] = note
        updates["resolved_on"] = day
    if status == "closed":
        if case["category"] == "safety" and not (
            case["safety_incident_code"] or case["safety_reference"]
        ):
            raise ConflictError(
                f"safety case {case['code']} needs a linked incident or"
                " a safety reference before closure",
                code="safety_link_required",
            )
        updates["closed_on"] = day
    reopening = current in ("resolved", "closed") and status == "in-progress"
    if reopening:
        anchor = str(case["closed_on"] or case["resolved_on"])
        if days_between(anchor, day) > REOPEN_WINDOW_DAYS:
            raise ConflictError(
                f"case {case['code']} was {current} on {anchor}; the"
                f" {REOPEN_WINDOW_DAYS}-day reopen window has passed",
                code="reopen_window_passed",
            )
        reason = validate_text(reason, "reason", max_len=300)
        updates["reopened_count"] = int(case["reopened_count"]) + 1
        updates["last_reopened_on"] = day
        updates["resolved_on"] = None
        updates["closed_on"] = None
        updates["sla_due_on"] = add_days(day, SLA_DAYS[str(case["priority"])])
    reason = optional_text(reason, "reason", max_len=300)
    assignments = ", ".join(f"{column} = ?" for column in updates)
    with store.mutate(actor) as conn:
        conn.execute(
            f"UPDATE feedback_cases SET {assignments}, updated_at = ?"  # noqa: S608
            " WHERE code = ?",
            (*updates.values(), now_iso(), case["code"]),
        )
        _record_event(
            conn,
            str(case["code"]),
            current,
            status,
            str(keeper["code"]) if keeper else None,
            reason,
            day,
        )
        store.audit(
            conn,
            actor,
            f"feedback.{status}",
            "feedback_case",
            str(case["code"]),
            f"{current} -> {status}" + (f": {reason}" if reason else ""),
        )
    return get_case(store, str(case["code"]), as_of=day)


def respond_to_case(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    kind: str,
    body: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    if case["status"] == "closed":
        raise ConflictError(
            f"case {case['code']} is closed; reopen it before responding",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "respond to visitors")
    kind = validate_choice(kind, RESPONSE_KINDS, "kind")
    body = validate_text(body, "body", max_len=1000)
    day = date_or_today(on, "on")
    if day < str(case["reported_on"]):
        raise ValidationError(
            f"response {day} is before the report {case['reported_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO feedback_responses (case_code, keeper_code, kind,"
            " body, responded_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (case["code"], keeper["code"], kind, body, day, now_iso()),
        )
        response_id = int(require_row(cursor.lastrowid, "response id"))
        if case["first_response_on"] is None:
            conn.execute(
                "UPDATE feedback_cases SET first_response_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), case["code"]),
            )
        store.audit(
            conn,
            actor,
            "feedback.respond",
            "feedback_case",
            str(case["code"]),
            f"{kind} by {keeper['code']}",
        )
    return require_row(
        store.one("SELECT * FROM feedback_responses WHERE id = ?", (response_id,)),
        "response",
    )


def list_responses(store: Store, code: str) -> list[Row]:
    case = _case_row(store, code)
    return store.all(
        "SELECT * FROM feedback_responses WHERE case_code = ?"
        " ORDER BY responded_on, id",
        (case["code"],),
    )


def set_compensation(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    amount_cents: int,
    approved_by: str | None = None,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    if case["status"] not in ("triaged", "in-progress", "resolved"):
        raise ConflictError(
            f"case {case['code']} is {case['status']}; compensation is"
            " set on a triaged, in-progress or resolved case",
            code="invalid_transition",
        )
    kind = validate_choice(kind, COMPENSATION_KINDS, "kind")
    amount_cents = validate_int(amount_cents, "amount_cents", minimum=1)
    if amount_cents > COMPENSATION_CAP_CENTS:
        raise ValidationError(
            f"compensation {amount_cents} cents exceeds the"
            f" {COMPENSATION_CAP_CENTS}-cent cap",
            code="compensation_over_cap",
        )
    approver = None
    if amount_cents > COMPENSATION_APPROVAL_CENTS:
        if not approved_by:
            raise ConflictError(
                f"compensation over {COMPENSATION_APPROVAL_CENTS} cents"
                " needs an approver",
                code="approval_required",
            )
        approver = _require_active_keeper(store, approved_by, "approve compensation")
        if approver["code"] == case["assignee_code"]:
            raise ConflictError(
                "the approver must differ from the assignee",
                code="approver_not_independent",
            )
        if approver["role"] not in APPROVER_ROLES:
            raise ConflictError(
                f"keeper {approver['code']} is a {approver['role']};"
                " compensation approvers are senior-keeper or manager",
                code="approver_role_required",
            )
    elif approved_by:
        approver = _require_active_keeper(store, approved_by, "approve compensation")
        if approver["code"] == case["assignee_code"]:
            raise ConflictError(
                "the approver must differ from the assignee",
                code="approver_not_independent",
            )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE feedback_cases SET compensation_kind = ?,"
            " compensation_cents = ?, compensation_approved_by = ?,"
            " updated_at = ? WHERE code = ?",
            (
                kind,
                amount_cents,
                approver["code"] if approver else None,
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "feedback.compensation",
            "feedback_case",
            str(case["code"]),
            f"{kind} {amount_cents} cents on {day}"
            + (f" approved by {approver['code']}" if approver else ""),
        )
    return get_case(store, str(case["code"]), as_of=day)


def link_safety(
    store: Store,
    actor: str,
    code: str,
    *,
    incident_code: str | None = None,
    reference: str = "",
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    if case["status"] == "closed":
        raise ConflictError(f"case {case['code']} is closed", code="invalid_transition")
    reference = optional_text(reference, "reference", max_len=200)
    incident = None
    if incident_code:
        incident_code = validate_code(incident_code, "incident code")
        incident = store.one(
            "SELECT code, kind, status FROM incidents WHERE code = ?",
            (incident_code,),
        )
        if incident is None:
            raise NotFoundError(
                f"incident {incident_code} does not exist",
                code="incident_not_found",
            )
    if incident is None and not reference:
        raise ValidationError(
            "name a safety incident or a reference", code="safety_link_required"
        )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE feedback_cases SET safety_incident_code = ?,"
            " safety_reference = ?, updated_at = ? WHERE code = ?",
            (
                incident["code"] if incident else case["safety_incident_code"],
                reference or case["safety_reference"],
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "feedback.safety_link",
            "feedback_case",
            str(case["code"]),
            f"linked to {incident['code'] if incident else reference} on {day}",
        )
    return get_case(store, str(case["code"]), as_of=day)


# -- due list and report


def due_feedback(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for case in list_cases(store, as_of=day, limit=1000):
        if case["status"] in OPEN_STATUSES and case["sla_breached"]:
            due.append(
                {
                    "code": case["code"],
                    "kind": "sla-breached",
                    "category": case["category"],
                    "reason": f"{case['priority']} case due"
                    f" {case['sla_due_on']}, still {case['status']}",
                    "overdue": True,
                }
            )
        if (
            case["priority"] == "urgent"
            and case["status"] in OPEN_STATUSES
            and not case["assignee_code"]
        ):
            due.append(
                {
                    "code": case["code"],
                    "kind": "urgent-unassigned",
                    "category": case["category"],
                    "reason": "urgent case has no assignee",
                    "overdue": True,
                }
            )
        if case["status"] == "in-progress":
            stale = days_between(str(case["status_changed_on"]), day)
            latest = store.scalar(
                "SELECT MAX(responded_on) FROM feedback_responses"
                " WHERE case_code = ?",
                (case["code"],),
            )
            if latest:
                stale = min(stale, days_between(str(latest), day))
            if stale > STALE_IN_PROGRESS_DAYS:
                due.append(
                    {
                        "code": case["code"],
                        "kind": "in-progress-stale",
                        "category": case["category"],
                        "reason": f"in progress with no response for" f" {stale} days",
                        "overdue": False,
                    }
                )
        if (
            case["category"] == "safety"
            and case["status"] in OPEN_STATUSES + ("resolved",)
            and not (case["safety_incident_code"] or case["safety_reference"])
        ):
            due.append(
                {
                    "code": case["code"],
                    "kind": "safety-unlinked",
                    "category": case["category"],
                    "reason": "safety case has no linked incident or reference",
                    "overdue": False,
                }
            )
        if (
            case["status"] == "resolved"
            and days_between(str(case["resolved_on"]), day) > 14
        ):
            due.append(
                {
                    "code": case["code"],
                    "kind": "resolved-unclosed",
                    "category": case["category"],
                    "reason": f"resolved {case['resolved_on']}, still not closed",
                    "overdue": False,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def feedback_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS n, AVG(rating) AS mean_rating,"
            " SUM(CASE WHEN status IN ('new', 'triaged', 'in-progress')"
            "   THEN 1 ELSE 0 END) AS open_cases,"
            " SUM(CASE WHEN status IN ('resolved', 'closed')"
            "   THEN 1 ELSE 0 END) AS resolved_cases,"
            " SUM(CASE WHEN reopened_count > 0 THEN 1 ELSE 0 END)"
            "   AS reopened_cases,"
            " COALESCE(SUM(reopened_count), 0) AS reopens,"
            " COALESCE(SUM(compensation_cents), 0) AS compensation_cents,"
            " SUM(CASE WHEN priority = 'urgent' THEN 1 ELSE 0 END)"
            "   AS urgent,"
            " SUM(CASE WHEN escalated = 1 THEN 1 ELSE 0 END) AS escalated"
            " FROM feedback_cases WHERE reported_on BETWEEN ? AND ?",
            (start, day),
        ),
        "feedback totals",
    )
    sla = require_row(
        store.one(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN resolved_on <= sla_due_on THEN 1 ELSE 0 END)"
            "   AS met,"
            " AVG(julianday(resolved_on) - julianday(reported_on))"
            "   AS avg_resolution_days"
            " FROM feedback_cases"
            " WHERE reported_on BETWEEN ? AND ?"
            " AND status IN ('resolved', 'closed')"
            " AND resolved_on IS NOT NULL",
            (start, day),
        ),
        "sla totals",
    )
    by_category = store.all(
        "SELECT category, COUNT(*) AS cases, AVG(rating) AS mean_rating,"
        " COALESCE(SUM(compensation_cents), 0) AS compensation_cents"
        " FROM feedback_cases WHERE reported_on BETWEEN ? AND ?"
        " GROUP BY category ORDER BY cases DESC, category",
        (start, day),
    )
    by_exhibit = store.all(
        "SELECT COALESCE(exhibit_code, '(none)') AS exhibit_code,"
        " COUNT(*) AS cases, AVG(rating) AS mean_rating"
        " FROM feedback_cases WHERE reported_on BETWEEN ? AND ?"
        " GROUP BY exhibit_code ORDER BY cases DESC, exhibit_code",
        (start, day),
    )
    by_channel = store.all(
        "SELECT channel, COUNT(*) AS cases, AVG(rating) AS mean_rating"
        " FROM feedback_cases WHERE reported_on BETWEEN ? AND ?"
        " GROUP BY channel ORDER BY cases DESC, channel",
        (start, day),
    )
    compensation = store.all(
        "SELECT compensation_kind AS kind, COUNT(*) AS cases,"
        " SUM(compensation_cents) AS total_cents"
        " FROM feedback_cases"
        " WHERE reported_on BETWEEN ? AND ?"
        " AND compensation_kind IS NOT NULL"
        " GROUP BY compensation_kind ORDER BY compensation_kind",
        (start, day),
    )
    for rows in (by_category, by_exhibit, by_channel):
        for row in rows:
            mean = row["mean_rating"]
            row["mean_rating"] = round(float(mean), 2) if mean is not None else None
    cases = int(totals["n"] or 0)
    sla_n = int(sla["n"] or 0)
    mean_rating = totals["mean_rating"]
    avg_resolution = sla["avg_resolution_days"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "cases": cases,
        "open_cases": int(totals["open_cases"] or 0),
        "resolved_cases": int(totals["resolved_cases"] or 0),
        "urgent_cases": int(totals["urgent"] or 0),
        "escalated_cases": int(totals["escalated"] or 0),
        "mean_rating": (
            round(float(mean_rating), 2) if mean_rating is not None else None
        ),
        "sla_compliance_percent": percent(float(sla["met"] or 0), float(sla_n)),
        "avg_resolution_days": (
            round(float(avg_resolution), 2) if avg_resolution is not None else None
        ),
        "reopened_cases": int(totals["reopened_cases"] or 0),
        "reopens": int(totals["reopens"] or 0),
        "reopen_percent": percent(float(totals["reopened_cases"] or 0), float(cases)),
        "compensation_cents": int(totals["compensation_cents"]),
        "compensation_by_kind": compensation,
        "by_category": by_category,
        "by_exhibit": by_exhibit,
        "by_channel": by_channel,
        "due": len(due_feedback(store, as_of=day)),
    }
