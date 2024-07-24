"""Quarantine: intake observation, screening, clearance and release.

A case moves ``observing -> cleared -> released`` (or ``rejected``).
Clearance is a gate with several independent locks, all checked
inside the clearing transaction:

* the full observation period (intake + observation days + any
  extension days) has elapsed;
* no unresolved symptoms are on record;
* the required screening panel is complete with a negative latest
  result for every required test kind, performed on or before the
  clearance date. The base panel is a visual exam, a fecal exam and
  a skin scrape; threatened species also need a bacterial culture
  and a viral PCR, and any positive result ever recorded widens the
  panel with a gill biopsy on top of those two, so a positive can
  never be cleared away by re-running only the test that failed;
* no treatment course is active for the specimen and no medication
  withdrawal period is still running.

A positive screening extends the observation period by
``POSITIVE_EXTENSION_DAYS`` on the spot. A senior keeper, manager or
vet-tech may also extend observation manually, with a reason.
Release re-runs every placement rule against the destination exhibit
tank plus the treatment/withdrawal locks, so an animal can never
leave quarantine into a tank that cannot hold it or while medicated.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import species as species_mod
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import require_active_keeper
from reefly.store import Row, Store
from reefly.values import (
    median,
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_int,
    validate_text,
)

STATUSES = ("observing", "cleared", "released", "rejected")
SCREENING_KINDS = (
    "visual-exam",
    "skin-scrape",
    "gill-biopsy",
    "fecal-exam",
    "bacterial-culture",
    "viral-pcr",
    "blood-panel",
)
SCREENING_RESULTS = ("negative", "positive", "inconclusive")
BASE_PANEL = ("visual-exam", "fecal-exam", "skin-scrape")
THREATENED_PANEL_EXTRA = ("bacterial-culture", "viral-pcr")
POSITIVE_PANEL_EXTRA = ("bacterial-culture", "viral-pcr", "gill-biopsy")
THREATENED_STATUSES = (
    "vulnerable",
    "endangered",
    "critically-endangered",
    "extinct-in-wild",
)
# A positive screening restarts the clock by this many days.
POSITIVE_EXTENSION_DAYS = 14
# Who may extend an observation period by hand.
EXTENDER_ROLES = ("senior-keeper", "manager", "vet-tech")
MAX_EXTENSION_DAYS = 90


def _case_row(store: Store, case_id: int) -> Row:
    row = store.one(
        "SELECT q.*, sp.species_code, sp.quantity, s.common_name,"
        " s.conservation_status"
        " FROM quarantine_cases q"
        " JOIN specimens sp ON sp.code = q.specimen_code"
        " JOIN species s ON s.code = sp.species_code WHERE q.id = ?",
        (case_id,),
    )
    if row is None:
        raise NotFoundError(
            f"quarantine case {case_id} does not exist",
            code="quarantine_not_found",
        )
    return _decorate(store, row)


def open_case_for(store: Store, specimen_code: str) -> Row | None:
    return store.one(
        "SELECT * FROM quarantine_cases WHERE specimen_code = ?"
        " AND status IN ('observing', 'cleared') ORDER BY id DESC LIMIT 1",
        (specimen_code,),
    )


def earliest_clearance(case: Row) -> str:
    intake = date.fromisoformat(str(case["intake_on"]))
    total = int(case["observation_days"]) + int(case.get("extension_days") or 0)
    return (intake + timedelta(days=total)).isoformat()


def days_remaining(case: Row, *, on: str | None = None) -> int:
    if case["status"] != "observing":
        return 0
    reference = date.fromisoformat(on or today_iso())
    remaining = (date.fromisoformat(earliest_clearance(case)) - reference).days
    return max(0, remaining)


def list_screenings(store: Store, specimen_code: str) -> list[Row]:
    specimen = specimens_mod.get_specimen(store, specimen_code)
    return store.all(
        "SELECT * FROM quarantine_screenings WHERE specimen_code = ?"
        " ORDER BY performed_on, id",
        (specimen["code"],),
    )


def _case_screenings(store: Store, case_id: int) -> list[Row]:
    return store.all(
        "SELECT * FROM quarantine_screenings WHERE case_id = ?"
        " ORDER BY performed_on, id",
        (case_id,),
    )


def required_panel(store: Store, case: Row) -> tuple[str, ...]:
    """The screening kinds that must be negative before clearance."""
    panel = list(BASE_PANEL)
    conservation = case.get("conservation_status")
    if conservation is None:
        row = store.one(
            "SELECT s.conservation_status FROM specimens sp"
            " JOIN species s ON s.code = sp.species_code"
            " WHERE sp.code = ?",
            (case["specimen_code"],),
        )
        conservation = row["conservation_status"] if row else ""
    if conservation in THREATENED_STATUSES:
        panel.extend(THREATENED_PANEL_EXTRA)
    screenings = _case_screenings(store, int(case["id"]))
    if any(s["result"] == "positive" for s in screenings):
        panel.extend(POSITIVE_PANEL_EXTRA)
    # Preserve panel order, drop duplicates.
    return tuple(dict.fromkeys(panel))


def panel_status(
    store: Store, case: Row, *, on: str | None = None
) -> dict[str, Row | None]:
    """Latest screening per required kind (on/before ``on`` if given)."""
    latest: dict[str, Row | None] = {kind: None for kind in required_panel(store, case)}
    for screening in _case_screenings(store, int(case["id"])):
        kind = str(screening["test_kind"])
        if kind not in latest:
            continue
        if on is not None and str(screening["performed_on"]) > on:
            continue
        latest[kind] = screening
    return latest


def _treatment_blockers(
    store: Store, specimen_code: str, on: str
) -> list[tuple[str, str]]:
    blockers: list[tuple[str, str]] = []
    active = store.all(
        "SELECT id, medication_code FROM treatment_courses"
        " WHERE specimen_code = ? AND status = 'active' ORDER BY id",
        (specimen_code,),
    )
    for course in active:
        blockers.append(
            (
                "treatment_active",
                f"treatment course #{course['id']}"
                f" ({course['medication_code']}) is still active",
            )
        )
    withdrawal = store.one(
        "SELECT id, medication_code, withdrawal_until"
        " FROM treatment_courses WHERE specimen_code = ?"
        " AND withdrawal_until IS NOT NULL AND withdrawal_until >= ?"
        " ORDER BY withdrawal_until DESC LIMIT 1",
        (specimen_code, on),
    )
    if withdrawal is not None:
        blockers.append(
            (
                "withdrawal_active",
                f"medication withdrawal for course #{withdrawal['id']}"
                f" ({withdrawal['medication_code']}) runs until"
                f" {withdrawal['withdrawal_until']}",
            )
        )
    return blockers


def clearance_blockers(
    store: Store, case: Row, *, on: str | None = None
) -> list[tuple[str, str]]:
    """Every reason ``case`` cannot clear on ``on``, in gate order."""
    reference = on or today_iso()
    blockers: list[tuple[str, str]] = []
    earliest = earliest_clearance(case)
    if reference < earliest:
        blockers.append(
            (
                "observation_incomplete",
                f"observation period ends {earliest}; cannot clear on"
                f" {reference} ({days_remaining(case, on=reference)}"
                " day(s) left)",
            )
        )
    if str(case["symptoms"]).strip():
        blockers.append(
            (
                "symptoms_unresolved",
                f"specimen {case['specimen_code']} has unresolved"
                f" symptoms on record: {case['symptoms']}",
            )
        )
    for kind, latest in panel_status(store, case, on=reference).items():
        if latest is None:
            blockers.append(
                (
                    "screening_incomplete",
                    f"required screening {kind} has no result on or"
                    f" before {reference}",
                )
            )
        elif latest["result"] == "positive":
            blockers.append(
                (
                    "screening_positive",
                    f"latest {kind} screening on"
                    f" {latest['performed_on']} was positive; a negative"
                    " retest is required",
                )
            )
        elif latest["result"] == "inconclusive":
            blockers.append(
                (
                    "screening_inconclusive",
                    f"latest {kind} screening on"
                    f" {latest['performed_on']} was inconclusive; a"
                    " conclusive retest is required",
                )
            )
    blockers.extend(_treatment_blockers(store, str(case["specimen_code"]), reference))
    return blockers


def _decorate(store: Store, case: Row, *, on: str | None = None) -> Row:
    reference = on or today_iso()
    case["earliest_clearance_on"] = earliest_clearance(case)
    case["days_remaining"] = days_remaining(case, on=reference)
    panel = panel_status(store, case, on=reference)
    case["required_panel"] = list(panel)
    case["panel_negative"] = sum(
        1 for latest in panel.values() if latest and latest["result"] == "negative"
    )
    case["panel_total"] = len(panel)
    if case["status"] == "observing":
        blockers = clearance_blockers(store, case, on=reference)
        case["ready_to_clear"] = not blockers
        case["blockers"] = [message for _, message in blockers]
    else:
        case["ready_to_clear"] = False
        case["blockers"] = []
    return case


def list_cases(store: Store, *, status: str | None = None) -> list[Row]:
    sql = (
        "SELECT q.*, sp.species_code, s.common_name, s.conservation_status"
        " FROM quarantine_cases q"
        " JOIN specimens sp ON sp.code = q.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
    )
    params: tuple[str, ...] = ()
    if status is not None:
        status = validate_choice(status, STATUSES, "status")
        sql += " WHERE q.status = ?"
        params = (status,)
    sql += " ORDER BY q.id"
    return [_decorate(store, row) for row in store.all(sql, params)]


def _open_observing_case(store: Store, specimen_code: str) -> tuple[Row, Row]:
    specimen = specimens_mod.get_specimen(store, specimen_code)
    case = open_case_for(store, str(specimen["code"]))
    if case is None or case["status"] != "observing":
        raise ConflictError(
            f"specimen {specimen_code} has no observing quarantine case",
            code="no_open_case",
        )
    return specimen, case


def record_symptoms(store: Store, actor: str, specimen_code: str, symptoms: str) -> Row:
    symptoms = optional_text(symptoms, "symptoms")
    with store.mutate(actor) as conn:
        specimen, case = _open_observing_case(store, specimen_code)
        conn.execute(
            "UPDATE quarantine_cases SET symptoms = ?, updated_at = ? WHERE id = ?",
            (symptoms, now_iso(), case["id"]),
        )
        store.audit(
            conn,
            actor,
            "symptoms",
            "quarantine",
            str(specimen["code"]),
            symptoms or "symptoms cleared from record",
        )
        case_id = int(case["id"])
    return _case_row(store, case_id)


def record_screening(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    test_kind: str,
    result: str,
    performed_by: str,
    performed_on: str | None = None,
    lab_ref: str = "",
    notes: str = "",
) -> Row:
    """Record one screening result; a positive extends observation."""
    test_kind = validate_choice(test_kind, SCREENING_KINDS, "test_kind")
    result = validate_choice(result, SCREENING_RESULTS, "result")
    performed = (
        parse_date(performed_on, "performed_on") if performed_on else today_iso()
    )
    lab_ref = optional_text(lab_ref, "lab_ref", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen, case = _open_observing_case(store, specimen_code)
        keeper = require_active_keeper(store, performed_by, "perform a screening")
        if performed < str(case["intake_on"]):
            raise ValidationError(
                f"screening performed on {performed} predates intake"
                f" on {case['intake_on']}",
                code="screening_before_intake",
            )
        cursor = conn.execute(
            "INSERT INTO quarantine_screenings (case_id, specimen_code,"
            " test_kind, result, performed_on, performed_by, lab_ref,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                case["id"],
                specimen["code"],
                test_kind,
                result,
                performed,
                keeper["code"],
                lab_ref,
                notes,
                now_iso(),
            ),
        )
        screening_id = int(cursor.lastrowid or 0)
        detail = f"{test_kind} {result} on {performed} by {keeper['code']}"
        if result == "positive":
            conn.execute(
                "UPDATE quarantine_cases SET extension_days ="
                " extension_days + ?, extension_reason = ?,"
                " extended_by = ?, updated_at = ? WHERE id = ?",
                (
                    POSITIVE_EXTENSION_DAYS,
                    f"positive {test_kind} on {performed}",
                    keeper["code"],
                    now_iso(),
                    case["id"],
                ),
            )
            detail += f"; observation extended by {POSITIVE_EXTENSION_DAYS} day(s)"
        store.audit(
            conn, actor, "screening", "quarantine", str(specimen["code"]), detail
        )
        case_id = int(case["id"])
    row = (
        store.one("SELECT * FROM quarantine_screenings WHERE id = ?", (screening_id,))
        or {}
    )
    case = _case_row(store, case_id)
    row["earliest_clearance_on"] = case["earliest_clearance_on"]
    row["extension_days"] = case["extension_days"]
    row["required_panel"] = case["required_panel"]
    row["panel_negative"] = case["panel_negative"]
    row["panel_total"] = case["panel_total"]
    row["ready_to_clear"] = case["ready_to_clear"]
    return row


def extend_observation(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    keeper_code: str,
    days: int,
    reason: str,
) -> Row:
    """Manually extend observation; senior roles only, reason required."""
    days = validate_int(days, "days", minimum=1, maximum=MAX_EXTENSION_DAYS)
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        specimen, case = _open_observing_case(store, specimen_code)
        keeper = require_active_keeper(store, keeper_code, "extend observation")
        if keeper["role"] not in EXTENDER_ROLES:
            raise ConflictError(
                f"extending observation needs one of"
                f" {', '.join(EXTENDER_ROLES)}, not a {keeper['role']}",
                code="extension_senior_required",
            )
        conn.execute(
            "UPDATE quarantine_cases SET extension_days ="
            " extension_days + ?, extension_reason = ?, extended_by = ?,"
            " updated_at = ? WHERE id = ?",
            (days, reason, keeper["code"], now_iso(), case["id"]),
        )
        store.audit(
            conn,
            actor,
            "extend",
            "quarantine",
            str(specimen["code"]),
            f"observation extended by {days} day(s) by {keeper['code']}:" f" {reason}",
        )
        case_id = int(case["id"])
    return _case_row(store, case_id)


def clear_case(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    cleared_on: str | None = None,
    notes: str = "",
) -> Row:
    cleared = parse_date(cleared_on, "cleared_on") if cleared_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        if case["status"] != "observing":
            raise ConflictError(
                f"quarantine case for {specimen_code} is {case['status']}",
                code="invalid_transition",
            )
        blockers = clearance_blockers(store, case, on=cleared)
        if blockers:
            code, message = blockers[0]
            raise ConflictError(message, code=code)
        conn.execute(
            "UPDATE quarantine_cases SET status = 'cleared', cleared_on = ?,"
            " notes = ?, updated_at = ? WHERE id = ?",
            (cleared, notes, now_iso(), case["id"]),
        )
        store.audit(
            conn,
            actor,
            "clear",
            "quarantine",
            str(specimen["code"]),
            f"cleared on {cleared}",
        )
        case_id = int(case["id"])
    return _case_row(store, case_id)


def release_case(
    store: Store,
    actor: str,
    specimen_code: str,
    destination_tank_code: str,
    *,
    released_on: str | None = None,
) -> Row:
    released = parse_date(released_on, "released_on") if released_on else today_iso()
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        if case["status"] != "cleared":
            raise ConflictError(
                f"quarantine case for {specimen_code} is {case['status']};"
                " clear it before release",
                code="not_cleared",
            )
        blockers = _treatment_blockers(store, str(specimen["code"]), released)
        if blockers:
            code, message = blockers[0]
            raise ConflictError(message, code=code)
        destination = tanks_mod.get_tank(store, destination_tank_code)
        species = species_mod.get_species(store, str(specimen["species_code"]))
        specimens_mod.check_placement(
            store,
            species,
            destination,
            int(specimen["quantity"]),
            exclude_specimen=str(specimen["code"]),
        )
        conn.execute(
            "UPDATE quarantine_cases SET status = 'released',"
            " released_on = ?, destination_tank_code = ?, updated_at = ?"
            " WHERE id = ?",
            (released, destination["code"], now_iso(), case["id"]),
        )
        conn.execute(
            "UPDATE specimens SET status = 'resident', tank_code = ?,"
            " updated_at = ? WHERE code = ?",
            (destination["code"], now_iso(), specimen["code"]),
        )
        conn.execute(
            "INSERT INTO transfers (specimen_code, from_tank_code,"
            " to_tank_code, reason, actor, at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                case["tank_code"],
                destination["code"],
                "quarantine release",
                actor,
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "release",
            "quarantine",
            str(specimen["code"]),
            f"released to {destination['code']} on {released}",
        )
    return specimens_mod.get_specimen(store, specimen_code)


def reject_case(
    store: Store, actor: str, specimen_code: str, *, reason: str = ""
) -> Row:
    """Reject an intake: the animal leaves the collection (returned etc.)."""
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        conn.execute(
            "UPDATE quarantine_cases SET status = 'rejected', notes = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), case["id"]),
        )
        conn.execute(
            "UPDATE specimens SET status = 'transferred-out', tank_code = NULL,"
            " updated_at = ? WHERE code = ?",
            (now_iso(), specimen["code"]),
        )
        store.audit(conn, actor, "reject", "quarantine", str(specimen["code"]), reason)
        case_id = int(case["id"])
    return _case_row(store, case_id)


def due_cases(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Observing cases at/past their earliest clearance, with blockers."""
    reference = parse_date(as_of, "as_of") if as_of else today_iso()
    rows = [
        _decorate(store, row, on=reference)
        for row in store.all(
            "SELECT q.*, sp.species_code, s.common_name,"
            " s.conservation_status FROM quarantine_cases q"
            " JOIN specimens sp ON sp.code = q.specimen_code"
            " JOIN species s ON s.code = sp.species_code"
            " WHERE q.status = 'observing' ORDER BY q.id"
        )
    ]
    due = [row for row in rows if str(row["earliest_clearance_on"]) <= reference]
    due.sort(
        key=lambda row: (not row["ready_to_clear"], str(row["earliest_clearance_on"]))
    )
    return due


def quarantine_report(store: Store, *, as_of: str | None = None) -> Row:
    reference = parse_date(as_of, "as_of") if as_of else today_iso()
    cases = list_cases(store)
    by_status = {status: 0 for status in STATUSES}
    blocked_by: dict[str, int] = {}
    ready = 0
    cleared_days: list[int] = []
    extension_total = 0
    extended_cases = 0
    for case in cases:
        by_status[str(case["status"])] += 1
        extension = int(case.get("extension_days") or 0)
        extension_total += extension
        if extension:
            extended_cases += 1
        if case["status"] == "observing":
            blockers = clearance_blockers(store, case, on=reference)
            if not blockers:
                ready += 1
            for code, _ in blockers:
                blocked_by[code] = blocked_by.get(code, 0) + 1
        if case.get("cleared_on"):
            cleared_days.append(
                (
                    date.fromisoformat(str(case["cleared_on"]))
                    - date.fromisoformat(str(case["intake_on"]))
                ).days
            )
    screenings = store.all("SELECT test_kind, result FROM quarantine_screenings")
    by_kind: dict[str, dict[str, int]] = {}
    for screening in screenings:
        entry = by_kind.setdefault(
            str(screening["test_kind"]),
            {"negative": 0, "positive": 0, "inconclusive": 0},
        )
        entry[str(screening["result"])] += 1
    positive_rate: dict[str, float | None] = {}
    for kind, entry in sorted(by_kind.items()):
        total = sum(entry.values())
        positive_rate[kind] = (
            round(100.0 * entry["positive"] / total, 1) if total else None
        )
    return {
        "as_of": reference,
        "cases": len(cases),
        "by_status": by_status,
        "ready_to_clear": ready,
        "awaiting_release": by_status["cleared"],
        "blocked_by": blocked_by,
        "extended_cases": extended_cases,
        "extension_days_total": extension_total,
        "median_days_to_clear": median(cleared_days),
        "screenings": len(screenings),
        "screenings_by_kind": by_kind,
        "positive_rate_percent_by_kind": positive_rate,
    }
