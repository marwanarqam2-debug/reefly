"""Compliance: permits, inspections, findings and corrective actions.

The paperwork that keeps an aquarium legally open. Permits carry an
issuing authority, a reference number and an expiry; renewal extends
the expiry and reactivates an expired permit, and the expiring report
uses each permit's own renewal lead time. Inspections move scheduled
-> in-progress -> completed (or cancelled); completing one records a
score and a result, and a pass is refused while a critical finding is
still open. Findings are graded minor/major/critical with a default
correction deadline by severity, can be corrected with evidence,
extended with a reason (critical findings only a little), or -- minor
and major only -- accepted as a risk with a named reason. Every change
to a finding lands in its event log. The compliance status rolls up
expired/suspended permits, overdue findings, open critical findings,
open critical water alerts and inspections due soon into one answer.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

PERMIT_KINDS = (
    "animal-collection",
    "water-discharge",
    "food-service",
    "fire-safety",
    "building",
    "transport",
    "other",
)
PERMIT_STATUSES = ("active", "suspended", "expired", "revoked")
PERMIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "expired", "revoked"),
    "suspended": ("active", "expired", "revoked"),
    "expired": ("revoked",),
    "revoked": (),
}
INSPECTION_KINDS = ("internal", "external", "regulatory", "accreditation")
INSPECTION_STATUSES = ("scheduled", "in-progress", "completed", "cancelled")
INSPECTION_RESULTS = ("pass", "conditional", "fail")
FINDING_SEVERITIES = ("minor", "major", "critical")
FINDING_STATUSES = ("open", "corrected", "accepted-risk")
# Default days to correct a finding, by severity.
CORRECTION_DAYS = {"critical": 7, "major": 30, "minor": 90}
# Longest single extension allowed, by severity.
MAX_EXTENSION_DAYS = {"critical": 14, "major": 60, "minor": 180}


# -- permits --------------------------------------------------------------


def get_permit(store: Store, code: str) -> Row:
    code = validate_code(code, "permit code")
    row = store.one("SELECT * FROM permits WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"permit {code} does not exist", code="permit_not_found")
    return row


def permit_live_on(permit: Row, on: str) -> bool:
    return permit["status"] == "active" and str(permit["issued_on"]) <= on <= str(
        permit["expires_on"]
    )


def create_permit(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    authority: str,
    reference_number: str,
    issued_on: str,
    expires_on: str,
    exhibit_code: str | None = None,
    renewal_lead_days: int = 60,
    notes: str = "",
) -> Row:
    code = validate_code(code, "permit code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, PERMIT_KINDS, "kind")
    authority = validate_text(authority, "authority", max_len=160)
    reference_number = validate_text(reference_number, "reference_number", max_len=80)
    issued = parse_date(issued_on, "issued_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError(
            "permit expires_on must be after issued_on", code="invalid_window"
        )
    renewal_lead_days = validate_int(
        renewal_lead_days, "renewal_lead_days", minimum=0, maximum=730
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM permits WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"permit {code} already exists", code="duplicate")
        clash = conn.execute(
            "SELECT code FROM permits WHERE authority = ?" " AND reference_number = ?",
            (authority, reference_number),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"permit {clash['code']} already holds reference "
                f"{reference_number} from {authority}",
                code="duplicate_reference",
            )
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        stamp = now_iso()
        conn.execute(
            "INSERT INTO permits (code, name, kind, authority,"
            " reference_number, issued_on, expires_on, status, exhibit_code,"
            " renewal_lead_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                authority,
                reference_number,
                issued,
                expires,
                exhibit["code"] if exhibit else None,
                renewal_lead_days,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "permit",
            code,
            f"{kind} {reference_number} until {expires}",
        )
    return get_permit(store, code)


def list_permits(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM permits"
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PERMIT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, PERMIT_KINDS, "kind"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY expires_on, code"
    return store.all(sql, tuple(params))


def set_permit_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, PERMIT_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    if status in ("suspended", "revoked") and not reason:
        raise ValidationError(
            f"marking a permit {status} needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        permit = get_permit(store, code)
        current = str(permit["status"])
        if status not in PERMIT_TRANSITIONS[current]:
            raise ConflictError(
                f"permit cannot go from {current} to {status}; renew an "
                "expired permit instead of reactivating it directly",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE permits SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), permit["code"]),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "permit", str(permit["code"]), detail)
    return get_permit(store, code)


def renew_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    new_expires_on: str,
    reference_number: str | None = None,
) -> Row:
    new_expires = parse_date(new_expires_on, "new_expires_on")
    with store.mutate(actor) as conn:
        permit = get_permit(store, code)
        if permit["status"] == "revoked":
            raise ConflictError(
                f"permit {permit['code']} is revoked and cannot be renewed",
                code="invalid_transition",
            )
        if new_expires <= str(permit["expires_on"]):
            raise ValidationError(
                f"new expiry {new_expires} does not extend the current "
                f"expiry {permit['expires_on']}",
                code="invalid_window",
            )
        reference = (
            validate_text(reference_number, "reference_number", max_len=80)
            if reference_number
            else str(permit["reference_number"])
        )
        conn.execute(
            "UPDATE permits SET expires_on = ?, reference_number = ?,"
            " status = 'active', updated_at = ? WHERE code = ?",
            (new_expires, reference, now_iso(), permit["code"]),
        )
        store.audit(
            conn,
            actor,
            "renew",
            "permit",
            str(permit["code"]),
            f"until {new_expires} ref {reference}",
        )
    return get_permit(store, code)


def expiring_permits(store: Store, as_of: str | None = None) -> list[Row]:
    """Active permits inside their renewal lead time, plus lapsed ones."""
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    rows = store.all(
        "SELECT * FROM permits WHERE status IN ('active', 'suspended')"
        " ORDER BY expires_on, code"
    )
    result: list[Row] = []
    for row in rows:
        days_left = (
            date.fromisoformat(str(row["expires_on"])) - date.fromisoformat(day)
        ).days
        if days_left <= int(row["renewal_lead_days"]):
            row["days_left"] = days_left
            row["lapsed"] = days_left < 0
            result.append(row)
    return result


def expire_lapsed_permits(store: Store, actor: str, *, as_of: str | None = None) -> Row:
    """Mark active/suspended permits past expiry as expired."""
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    expired: list[str] = []
    with store.mutate(actor) as conn:
        rows = conn.execute(
            "SELECT code, expires_on FROM permits"
            " WHERE status IN ('active', 'suspended') AND expires_on < ?"
            " ORDER BY code",
            (day,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE permits SET status = 'expired', updated_at = ?"
                " WHERE code = ?",
                (now_iso(), row["code"]),
            )
            store.audit(
                conn,
                actor,
                "expire",
                "permit",
                str(row["code"]),
                f"expired {row['expires_on']}",
            )
            expired.append(str(row["code"]))
    return {"as_of": day, "expired_count": len(expired), "expired_codes": expired}


# -- inspections ----------------------------------------------------------


def get_inspection(store: Store, inspection_id: int) -> Row:
    row = store.one("SELECT * FROM inspections WHERE id = ?", (inspection_id,))
    if row is None:
        raise NotFoundError(
            f"inspection {inspection_id} does not exist",
            code="inspection_not_found",
        )
    counts = store.all(
        "SELECT severity, status, COUNT(*) AS n FROM inspection_findings"
        " WHERE inspection_id = ? GROUP BY severity, status",
        (inspection_id,),
    )
    row["findings_total"] = sum(int(c["n"]) for c in counts)
    row["findings_open"] = sum(int(c["n"]) for c in counts if c["status"] == "open")
    row["findings_open_critical"] = sum(
        int(c["n"])
        for c in counts
        if c["status"] == "open" and c["severity"] == "critical"
    )
    return row


def schedule_inspection(
    store: Store,
    actor: str,
    *,
    kind: str,
    inspector_name: str,
    scheduled_on: str,
    organisation: str = "",
    exhibit_code: str | None = None,
    permit_code: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, INSPECTION_KINDS, "kind")
    inspector_name = validate_text(inspector_name, "inspector_name", max_len=160)
    organisation = optional_text(organisation, "organisation", max_len=160)
    scheduled = parse_date(scheduled_on, "scheduled_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        permit = get_permit(store, permit_code) if permit_code else None
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO inspections (kind, inspector_name, organisation,"
            " scheduled_on, exhibit_code, permit_code, status, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?)",
            (
                kind,
                inspector_name,
                organisation,
                scheduled,
                exhibit["code"] if exhibit else None,
                permit["code"] if permit else None,
                notes,
                stamp,
                stamp,
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "schedule",
            "inspection",
            str(inspection_id),
            f"{kind} by {inspector_name} on {scheduled}",
        )
    return get_inspection(store, inspection_id)


def list_inspections(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    due_before: str | None = None,
) -> list[Row]:
    sql = "SELECT id FROM inspections"
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, INSPECTION_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, INSPECTION_KINDS, "kind"))
    if due_before is not None:
        clauses.append("status IN ('scheduled', 'in-progress') AND scheduled_on <= ?")
        params.append(parse_date(due_before, "due_before"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY scheduled_on, id"
    return [get_inspection(store, int(r["id"])) for r in store.all(sql, tuple(params))]


def start_inspection(store: Store, actor: str, inspection_id: int) -> Row:
    with store.mutate(actor) as conn:
        inspection = get_inspection(store, inspection_id)
        if inspection["status"] != "scheduled":
            raise ConflictError(
                f"inspection {inspection_id} is {inspection['status']}, "
                "not scheduled",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE inspections SET status = 'in-progress', updated_at = ?"
            " WHERE id = ?",
            (now_iso(), inspection_id),
        )
        store.audit(conn, actor, "start", "inspection", str(inspection_id), "")
    return get_inspection(store, inspection_id)


def cancel_inspection(
    store: Store, actor: str, inspection_id: int, *, reason: str
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        inspection = get_inspection(store, inspection_id)
        if inspection["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"inspection {inspection_id} is already " f"{inspection['status']}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE inspections SET status = 'cancelled', summary = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), inspection_id),
        )
        store.audit(conn, actor, "cancel", "inspection", str(inspection_id), reason)
    return get_inspection(store, inspection_id)


def complete_inspection(
    store: Store,
    actor: str,
    inspection_id: int,
    *,
    result: str,
    completed_on: str | None = None,
    score_percent: float | None = None,
    summary: str = "",
) -> Row:
    result = validate_choice(result, INSPECTION_RESULTS, "result")
    completed = (
        parse_date(completed_on, "completed_on") if completed_on else today_iso()
    )
    if score_percent is not None:
        score_percent = validate_float(
            score_percent, "score_percent", minimum=0, maximum=100
        )
    summary = optional_text(summary, "summary", max_len=1000)
    if result == "fail" and not summary:
        raise ValidationError(
            "a failed inspection needs a summary", code="summary_required"
        )
    with store.mutate(actor) as conn:
        inspection = get_inspection(store, inspection_id)
        if inspection["status"] not in ("scheduled", "in-progress"):
            raise ConflictError(
                f"inspection {inspection_id} is {inspection['status']} and "
                "cannot be completed",
                code="invalid_transition",
            )
        if completed < str(inspection["scheduled_on"]):
            raise ValidationError(
                "completed_on is before the scheduled date",
                code="invalid_window",
            )
        if result == "pass" and int(inspection["findings_open_critical"]):
            raise ConflictError(
                f"inspection {inspection_id} has "
                f"{inspection['findings_open_critical']} open critical "
                "finding(s); it cannot pass until they are corrected",
                code="open_critical_findings",
            )
        if (
            inspection["kind"] in ("external", "regulatory", "accreditation")
            and score_percent is None
        ):
            raise ValidationError(
                f"a {inspection['kind']} inspection needs a score_percent",
                code="score_required",
            )
        conn.execute(
            "UPDATE inspections SET status = 'completed', result = ?,"
            " score_percent = ?, completed_on = ?, summary = ?,"
            " updated_at = ? WHERE id = ?",
            (result, score_percent, completed, summary, now_iso(), inspection_id),
        )
        store.audit(
            conn,
            actor,
            "complete",
            "inspection",
            str(inspection_id),
            f"{result} score {score_percent}",
        )
    return get_inspection(store, inspection_id)


# -- findings -------------------------------------------------------------


def _finding_event(
    conn: sqlite3.Connection,
    finding_id: int,
    kind: str,
    actor: str,
    detail: str,
    on: str,
) -> None:
    conn.execute(
        "INSERT INTO finding_events (finding_id, kind, event_on, actor,"
        " detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (finding_id, kind, on, actor, detail, now_iso()),
    )


def get_finding(store: Store, finding_id: int) -> Row:
    row = store.one(
        "SELECT f.*, i.kind AS inspection_kind FROM inspection_findings f"
        " JOIN inspections i ON i.id = f.inspection_id WHERE f.id = ?",
        (finding_id,),
    )
    if row is None:
        raise NotFoundError(
            f"finding {finding_id} does not exist", code="finding_not_found"
        )
    row["events"] = store.all(
        "SELECT * FROM finding_events WHERE finding_id = ? ORDER BY id",
        (finding_id,),
    )
    return row


def add_finding(
    store: Store,
    actor: str,
    inspection_id: int,
    *,
    severity: str,
    area: str,
    description: str,
    tank_code: str | None = None,
    due_on: str | None = None,
    raised_on: str | None = None,
) -> Row:
    severity = validate_choice(severity, FINDING_SEVERITIES, "severity")
    area = validate_text(area, "area", max_len=120)
    description = validate_text(description, "description", max_len=1000)
    raised = parse_date(raised_on, "raised_on") if raised_on else today_iso()
    with store.mutate(actor) as conn:
        inspection = get_inspection(store, inspection_id)
        if inspection["status"] in ("scheduled", "cancelled"):
            raise ConflictError(
                f"findings cannot be added to a {inspection['status']} "
                "inspection; start it first",
                code="invalid_transition",
            )
        tank = get_tank(store, tank_code) if tank_code else None
        due = (
            parse_date(due_on, "due_on")
            if due_on
            else (
                date.fromisoformat(raised) + timedelta(days=CORRECTION_DAYS[severity])
            ).isoformat()
        )
        if due < raised:
            raise ValidationError(
                "finding due_on is before it was raised", code="invalid_window"
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO inspection_findings (inspection_id, severity, area,"
            " description, tank_code, status, raised_on, due_on, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
            (
                inspection_id,
                severity,
                area,
                description,
                tank["code"] if tank else None,
                raised,
                due,
                stamp,
                stamp,
            ),
        )
        finding_id = int(cursor.lastrowid or 0)
        _finding_event(conn, finding_id, "raised", actor, description, raised)
        store.audit(
            conn,
            actor,
            "finding",
            "inspection",
            str(inspection_id),
            f"{severity} in {area}, due {due}",
        )
        # A critical finding landing after a pass downgrades the result.
        if (
            inspection["status"] == "completed"
            and inspection["result"] == "pass"
            and severity == "critical"
        ):
            conn.execute(
                "UPDATE inspections SET result = 'conditional',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), inspection_id),
            )
            store.audit(
                conn,
                actor,
                "downgrade",
                "inspection",
                str(inspection_id),
                "pass -> conditional: critical finding raised after completion",
            )
    return get_finding(store, finding_id)


def list_findings(
    store: Store,
    *,
    status: str | None = None,
    severity: str | None = None,
    inspection_id: int | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT f.*, i.kind AS inspection_kind FROM inspection_findings f"
        " JOIN inspections i ON i.id = f.inspection_id"
    )
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("f.status = ?")
        params.append(validate_choice(status, FINDING_STATUSES, "status"))
    if severity is not None:
        clauses.append("f.severity = ?")
        params.append(validate_choice(severity, FINDING_SEVERITIES, "severity"))
    if inspection_id is not None:
        clauses.append("f.inspection_id = ?")
        params.append(inspection_id)
    if overdue_as_of is not None:
        clauses.append("f.status = 'open' AND f.due_on < ?")
        params.append(parse_date(overdue_as_of, "as_of"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += (
        " ORDER BY CASE f.severity WHEN 'critical' THEN 0"
        " WHEN 'major' THEN 1 ELSE 2 END, f.due_on, f.id"
    )
    rows = store.all(sql, tuple(params))
    day = overdue_as_of or today_iso()
    for row in rows:
        row["days_overdue"] = (
            max(
                0,
                (date.fromisoformat(day) - date.fromisoformat(str(row["due_on"]))).days,
            )
            if row["status"] == "open"
            else 0
        )
    return rows


def correct_finding(
    store: Store,
    actor: str,
    finding_id: int,
    *,
    evidence: str,
    corrected_by: str,
    corrected_on: str | None = None,
) -> Row:
    evidence = validate_text(evidence, "evidence", max_len=1000)
    corrected_by = validate_text(corrected_by, "corrected_by", max_len=120)
    corrected = (
        parse_date(corrected_on, "corrected_on") if corrected_on else today_iso()
    )
    with store.mutate(actor) as conn:
        finding = get_finding(store, finding_id)
        if finding["status"] != "open":
            raise ConflictError(
                f"finding {finding_id} is {finding['status']}, not open",
                code="invalid_transition",
            )
        if corrected < str(finding["raised_on"]):
            raise ValidationError(
                "corrected_on is before the finding was raised",
                code="invalid_window",
            )
        conn.execute(
            "UPDATE inspection_findings SET status = 'corrected',"
            " corrected_on = ?, corrected_by = ?, evidence = ?,"
            " updated_at = ? WHERE id = ?",
            (corrected, corrected_by, evidence, now_iso(), finding_id),
        )
        _finding_event(
            conn,
            finding_id,
            "correction",
            actor,
            f"by {corrected_by}: {evidence}",
            corrected,
        )
        store.audit(
            conn,
            actor,
            "correct",
            "finding",
            str(finding_id),
            f"corrected by {corrected_by}",
        )
    return get_finding(store, finding_id)


def extend_finding(
    store: Store,
    actor: str,
    finding_id: int,
    *,
    days: int,
    reason: str,
    on: str | None = None,
) -> Row:
    days = validate_int(days, "days", minimum=1, maximum=365)
    reason = validate_text(reason, "reason", max_len=300)
    event_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        finding = get_finding(store, finding_id)
        if finding["status"] != "open":
            raise ConflictError(
                f"finding {finding_id} is {finding['status']}, not open",
                code="invalid_transition",
            )
        limit = MAX_EXTENSION_DAYS[str(finding["severity"])]
        if days > limit:
            raise ConflictError(
                f"a {finding['severity']} finding can be extended by at "
                f"most {limit} days at a time, not {days}",
                code="extension_too_long",
            )
        new_due = (
            date.fromisoformat(str(finding["due_on"])) + timedelta(days=days)
        ).isoformat()
        conn.execute(
            "UPDATE inspection_findings SET due_on = ?, updated_at = ?" " WHERE id = ?",
            (new_due, now_iso(), finding_id),
        )
        _finding_event(
            conn,
            finding_id,
            "extension",
            actor,
            f"+{days}d to {new_due}: {reason}",
            event_on,
        )
        store.audit(
            conn,
            actor,
            "extend",
            "finding",
            str(finding_id),
            f"due {finding['due_on']} -> {new_due}: {reason}",
        )
    return get_finding(store, finding_id)


def accept_finding_risk(
    store: Store,
    actor: str,
    finding_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    event_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        finding = get_finding(store, finding_id)
        if finding["status"] != "open":
            raise ConflictError(
                f"finding {finding_id} is {finding['status']}, not open",
                code="invalid_transition",
            )
        if finding["severity"] == "critical":
            raise ConflictError(
                "a critical finding cannot be accepted as a risk; " "correct it",
                code="critical_risk_acceptance",
            )
        conn.execute(
            "UPDATE inspection_findings SET status = 'accepted-risk',"
            " evidence = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), finding_id),
        )
        _finding_event(conn, finding_id, "acceptance", actor, reason, event_on)
        store.audit(conn, actor, "accept-risk", "finding", str(finding_id), reason)
    return get_finding(store, finding_id)


def repeat_findings(store: Store, *, minimum: int = 2) -> list[Row]:
    """Areas/tanks that keep attracting findings across inspections."""
    minimum = validate_int(minimum, "minimum", minimum=2, maximum=100)
    return store.all(
        "SELECT area, tank_code, COUNT(*) AS finding_count,"
        " COUNT(DISTINCT inspection_id) AS inspection_count,"
        " SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_count,"
        " MAX(raised_on) AS last_raised_on"
        " FROM inspection_findings GROUP BY area, tank_code"
        " HAVING COUNT(*) >= ? ORDER BY finding_count DESC, area",
        (minimum,),
    )


# -- reporting ------------------------------------------------------------


def compliance_status(store: Store, as_of: str | None = None) -> Row:
    """One roll-up answer: is the aquarium compliant today, and if not why."""
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    problems: list[str] = []
    bad_permits = store.all(
        "SELECT code, status, expires_on FROM permits"
        " WHERE status IN ('suspended', 'expired', 'revoked')"
        "    OR (status = 'active' AND expires_on < ?) ORDER BY code",
        (day,),
    )
    for permit in bad_permits:
        problems.append(
            f"permit {permit['code']} is {permit['status']}"
            f" (expires {permit['expires_on']})"
        )
    open_critical = int(
        store.scalar(
            "SELECT COUNT(*) FROM inspection_findings"
            " WHERE status = 'open' AND severity = 'critical'"
        )
    )
    if open_critical:
        problems.append(f"{open_critical} open critical finding(s)")
    overdue = list_findings(store, overdue_as_of=day)
    if overdue:
        problems.append(f"{len(overdue)} overdue finding(s)")
    critical_alerts = int(
        store.scalar(
            "SELECT COUNT(*) FROM water_alerts"
            " WHERE status = 'open' AND severity = 'critical'"
        )
    )
    if critical_alerts:
        problems.append(f"{critical_alerts} open critical water alert(s)")
    soon = (date.fromisoformat(day) + timedelta(days=30)).isoformat()
    upcoming = list_inspections(store, due_before=soon)
    expiring = expiring_permits(store, day)
    return {
        "as_of": day,
        "compliant": not problems,
        "problems": problems,
        "permits_total": int(store.scalar("SELECT COUNT(*) FROM permits")),
        "permits_expiring_soon": len(expiring),
        "open_critical_findings": open_critical,
        "overdue_findings": len(overdue),
        "open_critical_water_alerts": critical_alerts,
        "inspections_due_within_30_days": len(upcoming),
    }


def compliance_report(store: Store, as_of: str | None = None) -> Row:
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    by_result = store.all(
        "SELECT COALESCE(result, 'pending') AS result, COUNT(*) AS n,"
        " AVG(score_percent) AS average_score FROM inspections"
        " WHERE status != 'cancelled' GROUP BY result ORDER BY result"
    )
    for row in by_result:
        if row["average_score"] is not None:
            row["average_score"] = round(float(row["average_score"]), 1)
    findings = store.all(
        "SELECT severity, status, COUNT(*) AS n FROM inspection_findings"
        " GROUP BY severity, status ORDER BY severity, status"
    )
    corrected = (
        store.one(
            "SELECT COUNT(*) AS corrected,"
            " AVG(julianday(corrected_on) - julianday(raised_on))"
            "   AS average_correction_days"
            " FROM inspection_findings WHERE status = 'corrected'"
        )
        or {}
    )
    if corrected.get("average_correction_days") is not None:
        corrected["average_correction_days"] = round(
            float(corrected["average_correction_days"]), 1
        )
    total_findings = sum(int(f["n"]) for f in findings)
    corrected_count = int(corrected.get("corrected") or 0)
    status = compliance_status(store, day)
    return {
        "as_of": day,
        "compliant": status["compliant"],
        "problems": status["problems"],
        "inspections_by_result": by_result,
        "findings_by_severity_status": findings,
        "findings_total": total_findings,
        "correction_rate_percent": percent(
            float(corrected_count), float(total_findings)
        ),
        "average_correction_days": corrected.get("average_correction_days"),
        "repeat_findings": repeat_findings(store),
        "expiring_permits": expiring_permits(store, day),
    }
