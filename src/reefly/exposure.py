"""Outbreak exposure tracing: who shared water with the sick tank?

Biosecurity tracks an outbreak in one tank and restricts transfers
at both ends, but by the time a threat is confirmed the animals that
left that tank last week are already elsewhere. This module answers
the contact-tracing question from the records Reefly already keeps:

* Residency intervals are reconstructed per specimen from its
  acquisition date and transfer history (the first transfer's
  origin, or its current tank, is where it started).
* A trace over an outbreak looks back ``window_days`` from detection
  (default: the threat's fallow period, the best incubation proxy on
  file) and finds every specimen whose residency in the outbreak
  tank overlapped that window -- direct contacts -- plus the
  second-order contacts that shared a destination tank with an
  exposed animal after it arrived there.
* Each contact is risk-rated (recency, whether it now lives
  elsewhere where it can spread the threat, outbreak severity) and
  given a recommendation -- quarantine, test, watch or no-action --
  with a watch-until date one fallow period past its last exposure.
* Contacts move watching -> quarantined -> cleared/confirmed (or
  dismissed with a reason). Clearing before the watch period ends
  is refused. Confirming a contact that now lives in another tank
  opens a linked outbreak there, so the trace hands straight back
  to biosecurity instead of ending as a report nobody acts on.
"""

from __future__ import annotations

import sqlite3

from reefly import biosecurity
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
)

EXPOSURE_KINDS = ("direct-resident", "transferred-out", "indirect")
RISKS = ("high", "medium", "low")
RECOMMENDATIONS = ("quarantine", "test", "watch", "no-action")
CONTACT_STATUSES = ("watching", "quarantined", "cleared", "confirmed", "dismissed")
CONTACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "watching": ("quarantined", "cleared", "confirmed", "dismissed"),
    "quarantined": ("cleared", "confirmed", "dismissed"),
    "cleared": (),
    "confirmed": (),
    "dismissed": (),
}
LIVE_SPECIMEN_STATUSES = ("resident", "quarantine")


def _intervals(store: Store) -> dict[str, list[tuple[str, str, str | None]]]:
    """specimen code -> [(tank, from_date, to_date|None)] residency.

    The initial tank is the first transfer's origin when transfers
    exist, else the specimen's current tank; each transfer closes
    one interval on its date and opens the next.
    """
    specimens = store.all("SELECT code, tank_code, acquired_on, status FROM specimens")
    transfers = store.all(
        "SELECT specimen_code, from_tank_code, to_tank_code, at"
        " FROM transfers ORDER BY specimen_code, at, id"
    )
    by_specimen: dict[str, list[Row]] = {}
    for row in transfers:
        by_specimen.setdefault(str(row["specimen_code"]), []).append(row)
    result: dict[str, list[tuple[str, str, str | None]]] = {}
    for specimen in specimens:
        code = str(specimen["code"])
        moves = by_specimen.get(code, [])
        start = str(specimen["acquired_on"])
        if moves:
            current: str | None = (
                str(moves[0]["from_tank_code"]) if moves[0]["from_tank_code"] else None
            )
        else:
            current = str(specimen["tank_code"]) if specimen["tank_code"] else None
        intervals: list[tuple[str, str, str | None]] = []
        for move in moves:
            moved_on = str(move["at"])[:10]
            if current is not None:
                intervals.append((current, start, moved_on))
            current = str(move["to_tank_code"]) if move["to_tank_code"] else None
            start = moved_on
        if current is not None:
            intervals.append((current, start, None))
        result[code] = intervals
    return result


def _overlap(
    start_a: str, end_a: str | None, start_b: str, end_b: str
) -> tuple[str, str] | None:
    """Intersection of [start_a, end_a) with [start_b, end_b]."""
    first = max(start_a, start_b)
    last = end_b if end_a is None else min(end_a, end_b)
    if first > last:
        return None
    return first, last


def _trace_row(store: Store, code: str) -> Row:
    code = validate_code(code, "trace code")
    row = store.one("SELECT * FROM exposure_traces WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"exposure trace {code} does not exist", code="trace_not_found"
        )
    return row


def trace_outbreak(
    store: Store,
    actor: str,
    *,
    code: str,
    outbreak_code: str,
    window_days: int | None = None,
    traced_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "trace code")
    traced = date_or_today(traced_on, "traced_on")
    if traced > today_iso():
        raise ValidationError(
            "a trace cannot be dated in the future", code="traced_in_future"
        )
    notes = optional_text(notes, "notes")
    if window_days is not None:
        window_days = validate_int(window_days, "window_days", minimum=1, maximum=365)
    with store.mutate(actor) as conn:
        outbreak = biosecurity.get_outbreak(store, outbreak_code)
        if outbreak["status"] in ("eradicated", "dismissed"):
            raise ConflictError(
                f"outbreak {outbreak['code']} is {outbreak['status']};"
                " tracing a closed outbreak would only re-list animals"
                " already cleared by eradication",
                code="outbreak_closed",
            )
        if conn.execute(
            "SELECT 1 FROM exposure_traces WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"exposure trace {code} already exists", code="duplicate"
            )
        threat = biosecurity.get_threat(store, str(outbreak["threat_code"]))
        window = (
            window_days
            if window_days is not None
            else max(1, int(threat["fallow_days"]))
        )
        detected = str(outbreak["detected_on"])
        if traced < detected:
            raise ValidationError(
                "traced_on is before the outbreak was detected",
                code="traced_before_detection",
            )
        window_start = add_days(detected, -window)
        tank_code = str(outbreak["tank_code"])
        fallow = int(threat["fallow_days"])
        severity = str(outbreak["severity"])

        specimens = {
            str(row["code"]): row
            for row in store.all(
                "SELECT sp.code, sp.species_code, sp.tank_code, sp.status,"
                " sp.quantity, s.common_name FROM specimens sp"
                " JOIN species s ON s.code = sp.species_code"
            )
        }
        intervals = _intervals(store)

        # Direct contacts: residency in the outbreak tank overlapping
        # [window_start, traced].
        direct: dict[str, tuple[str, str]] = {}
        for specimen_code, stays in intervals.items():
            for tank, start, end in stays:
                if tank != tank_code:
                    continue
                hit = _overlap(start, end, window_start, traced)
                if hit is None:
                    continue
                previous = direct.get(specimen_code)
                direct[specimen_code] = (
                    min(previous[0], hit[0]) if previous else hit[0],
                    max(previous[1], hit[1]) if previous else hit[1],
                )

        contacts: dict[str, Row] = {}
        for specimen_code, (first, last) in direct.items():
            specimen = specimens[specimen_code]
            still_there = (
                specimen["tank_code"] == tank_code
                and specimen["status"] in LIVE_SPECIMEN_STATUSES
            )
            kind = "direct-resident" if still_there else "transferred-out"
            live = specimen["status"] in LIVE_SPECIMEN_STATUSES
            if not live:
                risk, recommendation = "low", "no-action"
            elif still_there:
                risk = "high" if severity in ("high", "critical") else "medium"
                recommendation = "test"
            else:
                # Left the sick tank alive: the spread risk.
                risk = "high"
                recommendation = "quarantine"
            contacts[specimen_code] = {
                "specimen_code": specimen_code,
                "exposure_kind": kind,
                "risk": risk,
                "recommendation": recommendation,
                "first_exposed_on": first,
                "last_exposed_on": last,
                "watch_until": add_days(last, fallow),
                "current_tank_code": specimen["tank_code"],
            }

        # Second order: shared a tank with a live direct contact
        # after that contact's exposure began, up to the trace date.
        for specimen_code, stays in intervals.items():
            if specimen_code in contacts:
                continue
            specimen = specimens[specimen_code]
            if specimen["status"] not in LIVE_SPECIMEN_STATUSES:
                continue
            best: tuple[str, str] | None = None
            for other_code, contact in list(contacts.items()):
                if contact["exposure_kind"] == "indirect":
                    continue
                for tank, start, _end in intervals.get(other_code, []):
                    if tank == tank_code:
                        continue
                    exposed_from = max(start, str(contact["first_exposed_on"]))
                    for my_tank, my_start, my_end in stays:
                        if my_tank != tank:
                            continue
                        hit = _overlap(my_start, my_end, exposed_from, traced)
                        if hit and (best is None or hit[0] < best[0]):
                            best = hit
            if best is not None:
                contacts[specimen_code] = {
                    "specimen_code": specimen_code,
                    "exposure_kind": "indirect",
                    "risk": "medium" if severity in ("high", "critical") else "low",
                    "recommendation": "watch",
                    "first_exposed_on": best[0],
                    "last_exposed_on": best[1],
                    "watch_until": add_days(best[1], fallow),
                    "current_tank_code": specimen["tank_code"],
                }

        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO exposure_traces (code, outbreak_code, window_days,"
            " window_start_on, traced_on, status, created_by, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
            (
                code,
                outbreak["code"],
                window,
                window_start,
                traced,
                actor,
                notes,
                stamp,
                stamp,
            ),
        )
        trace_id = int(cursor.lastrowid or 0)
        for contact in sorted(contacts.values(), key=lambda c: str(c["specimen_code"])):
            conn.execute(
                "INSERT INTO exposure_contacts (trace_id, specimen_code,"
                " exposure_kind, risk, recommendation, first_exposed_on,"
                " last_exposed_on, watch_until, current_tank_code, status,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'watching', ?, ?)",
                (
                    trace_id,
                    contact["specimen_code"],
                    contact["exposure_kind"],
                    contact["risk"],
                    contact["recommendation"],
                    contact["first_exposed_on"],
                    contact["last_exposed_on"],
                    contact["watch_until"],
                    contact["current_tank_code"],
                    stamp,
                    stamp,
                ),
            )
        store.audit(
            conn,
            actor,
            "exposure_trace",
            "exposure_trace",
            code,
            f"outbreak {outbreak['code']} window {window}d:"
            f" {len(contacts)} contacts",
        )
    return get_trace(store, code)


def list_contacts(
    store: Store,
    trace_code: str,
    *,
    status: str | None = None,
    risk: str | None = None,
) -> list[Row]:
    trace = _trace_row(store, trace_code)
    clauses = ["c.trace_id = ?"]
    params: list[object] = [trace["id"]]
    if status is not None:
        clauses.append("c.status = ?")
        params.append(validate_choice(status, CONTACT_STATUSES, "status"))
    if risk is not None:
        clauses.append("c.risk = ?")
        params.append(validate_choice(risk, RISKS, "risk"))
    # Clause fragments are fixed strings; values are bound parameters.
    return store.all(
        "SELECT c.*, sp.species_code, sp.status AS specimen_status,"  # noqa: S608
        " sp.tank_code AS live_tank_code, s.common_name"
        " FROM exposure_contacts c"
        " JOIN specimens sp ON sp.code = c.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE "
        + " AND ".join(clauses)
        + " ORDER BY CASE c.risk WHEN 'high' THEN 0 WHEN 'medium'"
        " THEN 1 ELSE 2 END, c.specimen_code",
        tuple(params),
    )


def get_trace(store: Store, code: str) -> Row:
    trace = _trace_row(store, code)
    contacts = list_contacts(store, code)
    trace["contacts"] = contacts
    trace["contact_count"] = len(contacts)
    for field in ("risk", "recommendation", "status", "exposure_kind"):
        counts: dict[str, int] = {}
        for contact in contacts:
            key = str(contact[field])
            counts[key] = counts.get(key, 0) + 1
        trace[f"by_{field}"] = counts
    trace["tanks_affected"] = sorted(
        {str(c["current_tank_code"]) for c in contacts if c["current_tank_code"]}
    )
    return trace


def list_traces(
    store: Store,
    *,
    outbreak_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if outbreak_code is not None:
        clauses.append("outbreak_code = ?")
        params.append(str(biosecurity.get_outbreak(store, outbreak_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "closed"), "status"))
    sql = (
        "SELECT t.*, COUNT(c.id) AS contact_count,"
        " COALESCE(SUM(c.risk = 'high'), 0) AS high_risk_contacts,"
        " COALESCE(SUM(c.status IN ('watching', 'quarantined')), 0)"
        "   AS open_contacts"
        " FROM exposure_traces t"
        " LEFT JOIN exposure_contacts c ON c.trace_id = t.id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY t.id ORDER BY t.traced_on DESC, t.code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["contact_count"] = int(row["contact_count"])
        row["high_risk_contacts"] = int(row["high_risk_contacts"])
        row["open_contacts"] = int(row["open_contacts"])
    return rows


def set_contact_status(
    store: Store,
    actor: str,
    trace_code: str,
    specimen_code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
    outbreak_code: str | None = None,
) -> Row:
    """Move one contact through its state machine.

    Clearing is refused before the watch period ends. Confirming a
    contact that lives outside the outbreak tank opens a linked
    outbreak in its current tank (named by ``outbreak_code`` or
    derived), unless one for the same threat is already live there.
    """
    status = validate_choice(status, CONTACT_STATUSES, "status")
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    if status == "dismissed" and not reason:
        raise ValidationError(
            "dismissing a contact needs a reason", code="reason_required"
        )
    linked_outbreak: str | None = None
    with store.mutate(actor) as conn:
        trace = _trace_row(store, trace_code)
        if trace["status"] == "closed":
            raise ConflictError(f"trace {trace_code} is closed", code="trace_closed")
        specimen_code = validate_code(specimen_code, "specimen code")
        contact = store.one(
            "SELECT * FROM exposure_contacts WHERE trace_id = ?"
            " AND specimen_code = ?",
            (trace["id"], specimen_code),
        )
        if contact is None:
            raise NotFoundError(
                f"specimen {specimen_code} is not a contact in trace" f" {trace_code}",
                code="contact_not_found",
            )
        current = str(contact["status"])
        if status not in CONTACT_TRANSITIONS[current]:
            raise ConflictError(
                f"contact {specimen_code} is {current} and cannot" f" become {status}",
                code="invalid_transition",
            )
        if status == "cleared" and day < str(contact["watch_until"]):
            raise ConflictError(
                f"contact {specimen_code} is watched until"
                f" {contact['watch_until']}; clearing on {day} would"
                " end the watch inside the fallow window",
                code="watch_not_elapsed",
            )
        if status == "confirmed":
            linked_outbreak = _confirm_contact(
                store,
                conn,
                actor,
                trace,
                contact,
                outbreak_code=outbreak_code,
                on=day,
            )
        conn.execute(
            "UPDATE exposure_contacts SET status = ?, outcome_on = ?,"
            " outcome_reason = ?, linked_outbreak_code = ?,"
            " updated_at = ? WHERE id = ?",
            (status, day, reason, linked_outbreak, now_iso(), contact["id"]),
        )
        store.audit(
            conn,
            actor,
            "exposure_contact",
            "exposure_trace",
            str(trace["code"]),
            f"{specimen_code} {current} -> {status}"
            + (f": {reason}" if reason else "")
            + (f"; opened outbreak {linked_outbreak}" if linked_outbreak else ""),
        )
        # A trace with no open contacts closes itself.
        remaining = conn.execute(
            "SELECT COUNT(*) FROM exposure_contacts WHERE trace_id = ?"
            " AND status IN ('watching', 'quarantined')",
            (trace["id"],),
        ).fetchone()[0]
        if not remaining:
            conn.execute(
                "UPDATE exposure_traces SET status = 'closed',"
                " closed_on = ?, updated_at = ? WHERE id = ?",
                (day, now_iso(), trace["id"]),
            )
    row = require_row(
        store.one(
            "SELECT * FROM exposure_contacts WHERE trace_id ="
            " (SELECT id FROM exposure_traces WHERE code = ?)"
            " AND specimen_code = ?",
            (trace_code, specimen_code),
        ),
        "contact",
    )
    row["trace_code"] = trace_code
    row["trace_status"] = _trace_row(store, trace_code)["status"]
    return row


def _confirm_contact(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    trace: Row,
    contact: Row,
    *,
    outbreak_code: str | None,
    on: str,
) -> str | None:
    outbreak = biosecurity.get_outbreak(store, str(trace["outbreak_code"]))
    specimen = store.one(
        "SELECT tank_code, status FROM specimens WHERE code = ?",
        (contact["specimen_code"],),
    )
    if specimen is None or not specimen["tank_code"]:
        return None
    tank_code = str(specimen["tank_code"])
    if tank_code == outbreak["tank_code"]:
        return None  # already the outbreak tank
    existing = store.one(
        "SELECT code FROM outbreaks WHERE tank_code = ?"
        " AND threat_code = ?"
        " AND status IN ('suspected', 'confirmed', 'contained')"
        " ORDER BY code LIMIT 1",
        (tank_code, outbreak["threat_code"]),
    )
    if existing is not None:
        return str(existing["code"])
    code = outbreak_code or f"{trace['code']}-{contact['specimen_code']}"
    code = validate_code(code[:32].rstrip("-"), "outbreak code")
    if conn.execute("SELECT 1 FROM outbreaks WHERE code = ?", (code,)).fetchone():
        raise ConflictError(f"outbreak {code} already exists", code="duplicate")
    stamp = now_iso()
    conn.execute(
        "INSERT INTO outbreaks (code, threat_code, tank_code, status,"
        " severity, detected_on, source, notes, created_at, updated_at)"
        " VALUES (?, ?, ?, 'suspected', ?, ?, ?, ?, ?, ?)",
        (
            code,
            outbreak["threat_code"],
            tank_code,
            outbreak["severity"],
            on,
            f"exposure trace {trace['code']}",
            f"confirmed contact {contact['specimen_code']} traced from"
            f" outbreak {outbreak['code']}",
            stamp,
            stamp,
        ),
    )
    store.audit(
        conn,
        actor,
        "create",
        "outbreak",
        code,
        f"{outbreak['threat_code']} suspected in {tank_code}"
        f" via trace {trace['code']}",
    )
    return code


def due_contacts(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Open contacts past watch-until (clearable) or high-risk waiting."""
    day = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT c.*, t.code AS trace_code, t.outbreak_code"
        " FROM exposure_contacts c"
        " JOIN exposure_traces t ON t.id = c.trace_id"
        " WHERE t.status = 'open'"
        " AND c.status IN ('watching', 'quarantined')"
        " ORDER BY c.watch_until, c.specimen_code"
    )
    due: list[Row] = []
    for row in rows:
        reasons: list[str] = []
        if str(row["watch_until"]) <= day:
            reasons.append("watch period elapsed; clear or confirm")
        if row["risk"] == "high" and row["status"] == "watching":
            reasons.append("high-risk contact not yet quarantined/tested")
        if reasons:
            row["due_reasons"] = reasons
            row["days_watched"] = days_between(str(row["last_exposed_on"]), day)
            due.append(row)
    return due


def exposure_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    traces = list_traces(store)
    due = due_contacts(store, as_of=day)
    return {
        "as_of": day,
        "traces": len(traces),
        "open_traces": sum(1 for t in traces if t["status"] == "open"),
        "contacts": sum(int(t["contact_count"]) for t in traces),
        "high_risk_contacts": sum(int(t["high_risk_contacts"]) for t in traces),
        "open_contacts": sum(int(t["open_contacts"]) for t in traces),
        "due_contacts": len(due),
        "recent_traces": traces[:10],
    }
