"""Rescue and rehabilitation: strandings, rehab and release.

Public aquariums run the region's marine-animal rescue programme:
stranded turtles, seals, dolphins, seabirds and sharks arrive
injured or starving, are rehabilitated in holding tanks, and --
the whole point -- go back to the sea. This module governs that
arc:

* A case walks ``reported -> admitted -> in-rehab ->
  release-ready -> released``, with ``transferred``,
  ``non-releasable``, ``died`` and ``euthanised`` as the other
  honest endings. Admission names a holding tank (which must be
  active and marine or brackish -- a stranded seal does not go in
  the freshwater gallery) and a lead keeper; one live rescue case
  per tank at a time, because rehab animals are isolated.
* Condition on arrival (critical/poor/fair/good) sets the
  assessment cadence: every 3 days while critical, weekly while
  poor, fortnightly otherwise. Assessments score body condition,
  mobility, feeding and behaviour 0-5 each, by an active keeper,
  and the latest score drives the case condition.
* Release-readiness is earned, not declared: the latest assessment
  must total at least 16/20 with no category below 3, the animal
  must have spent the minimum rehab time for its kind, and a
  senior keeper or manager other than the lead signs it off.
  A later poor assessment sends a release-ready animal back to
  in-rehab automatically.
* Release records the site, tag and satellite-tag references and
  needs a permit reference for protected kinds (turtles, dolphins,
  whales, seals). Post-release sightings can be logged against a
  released case, so survival is tracked, not assumed.
* Non-releasable is a senior decision with a reason; euthanasia
  needs a vet-role or senior sign-off and a reason; death records
  whether a necropsy was done. Transfers name the receiving
  institution.
* The due list surfaces overdue assessments, long-stay cases
  (over 180 days), release-ready animals waiting more than 14
  days, and reported cases not yet admitted after 2 days. The
  report rolls up outcomes and release rate by kind, median days
  in rehab, and sightings after release.
"""

from __future__ import annotations

from reefly import keepers
from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

KINDS = (
    "sea-turtle",
    "seal",
    "dolphin",
    "whale",
    "seabird",
    "shark",
    "ray",
    "other",
)
PROTECTED_KINDS = ("sea-turtle", "seal", "dolphin", "whale")
CAUSES = (
    "entanglement",
    "boat-strike",
    "ingestion",
    "disease",
    "injury",
    "orphaned",
    "stranding",
    "unknown",
)
CONDITIONS = ("critical", "poor", "fair", "good")
CASE_STATUSES = (
    "reported",
    "admitted",
    "in-rehab",
    "release-ready",
    "released",
    "transferred",
    "non-releasable",
    "died",
    "euthanised",
)
LIVE_STATUSES = ("reported", "admitted", "in-rehab", "release-ready")
TERMINAL_STATUSES = (
    "released",
    "transferred",
    "non-releasable",
    "died",
    "euthanised",
)
# Minimum days in rehab before an animal of each kind may be
# declared release-ready.
MIN_REHAB_DAYS = {
    "sea-turtle": 30,
    "seal": 21,
    "dolphin": 14,
    "whale": 14,
    "seabird": 10,
    "shark": 7,
    "ray": 7,
    "other": 7,
}
# Assessment cadence by current condition.
ASSESSMENT_INTERVAL_DAYS = {
    "critical": 3,
    "poor": 7,
    "fair": 14,
    "good": 14,
}
RELEASE_MIN_TOTAL = 16
RELEASE_MIN_CATEGORY = 3
LONG_STAY_DAYS = 180
RELEASE_WAIT_DAYS = 14
ADMISSION_WAIT_DAYS = 2
SCORE_FIELDS = ("body_condition", "mobility", "feeding", "behaviour")


def condition_for_total(total: int) -> str:
    """Map a 0-20 assessment total onto a condition band."""
    if total <= 6:
        return "critical"
    if total <= 11:
        return "poor"
    if total <= 15:
        return "fair"
    return "good"


def release_blockers(
    kind: str,
    admitted_on: str | None,
    latest: Row | None,
    as_of: str,
) -> list[str]:
    """Why this animal may not be declared release-ready yet."""
    blockers: list[str] = []
    if latest is None:
        blockers.append("no assessment on record")
    else:
        total = int(latest["total"])
        if total < RELEASE_MIN_TOTAL:
            blockers.append(
                f"latest assessment totals {total}/20, below" f" {RELEASE_MIN_TOTAL}"
            )
        weak = [
            field for field in SCORE_FIELDS if int(latest[field]) < RELEASE_MIN_CATEGORY
        ]
        if weak:
            blockers.append(
                "categories below " f"{RELEASE_MIN_CATEGORY}: {', '.join(weak)}"
            )
        if days_between(str(latest["assessed_on"]), as_of) > 14:
            blockers.append(
                f"latest assessment is from {latest['assessed_on']},"
                " more than 14 days old"
            )
    if admitted_on:
        stayed = days_between(admitted_on, as_of)
        minimum = MIN_REHAB_DAYS[kind]
        if stayed < minimum:
            blockers.append(
                f"only {stayed} day(s) in rehab; a {kind} needs at" f" least {minimum}"
            )
    return blockers


def _case_row(store: Store, code: str) -> Row:
    code = validate_code(code, "rescue case code")
    row = store.one("SELECT * FROM rescue_cases WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"rescue case {code} does not exist", code="case_not_found")
    return row


def _latest_assessment(store: Store, code: str) -> Row | None:
    return store.one(
        "SELECT * FROM rescue_assessments WHERE case_code = ?"
        " ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (code,),
    )


def _enrich_case(store: Store, case: Row, as_of: str) -> Row:
    latest = _latest_assessment(store, str(case["code"]))
    case["latest_assessment"] = latest
    case["assessment_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM rescue_assessments WHERE case_code = ?",
            (case["code"],),
        )
        or 0
    )
    case["sighting_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM rescue_sightings WHERE case_code = ?",
            (case["code"],),
        )
        or 0
    )
    if case["admitted_on"]:
        end = case["closed_on"] or as_of
        case["days_in_care"] = days_between(str(case["admitted_on"]), str(end))
    else:
        case["days_in_care"] = None
    if case["status"] in ("admitted", "in-rehab", "release-ready"):
        interval = ASSESSMENT_INTERVAL_DAYS[str(case["condition"])]
        base = str(latest["assessed_on"]) if latest else str(case["admitted_on"])
        case["next_assessment_due_on"] = add_days(base, interval)
        case["assessment_overdue"] = case["next_assessment_due_on"] < as_of
    else:
        case["next_assessment_due_on"] = None
        case["assessment_overdue"] = False
    case["release_blockers"] = (
        release_blockers(
            str(case["kind"]),
            str(case["admitted_on"]) if case["admitted_on"] else None,
            latest,
            as_of,
        )
        if case["status"] in ("admitted", "in-rehab")
        else []
    )
    return case


def report_case(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    found_on: str,
    location: str,
    condition: str,
    cause: str = "unknown",
    species_code: str | None = None,
    description: str = "",
    weight_kg: float | None = None,
    length_cm: float | None = None,
    reported_by: str = "",
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "rescue case code")
    kind = validate_choice(kind, KINDS, "kind")
    found = parse_date(found_on, "found_on")
    location = validate_text(location, "location", max_len=200)
    condition = validate_choice(condition, CONDITIONS, "condition")
    cause = validate_choice(cause, CAUSES, "cause")
    description = optional_text(description, "description")
    reported_by = optional_text(reported_by, "reported_by", max_len=120)
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if found > day:
        raise ValidationError(
            f"found_on {found} is after the report date {day}",
            code="date_order",
        )
    if weight_kg is not None:
        weight_kg = validate_float(
            weight_kg, "weight_kg", minimum=0.01, maximum=100_000
        )
    if length_cm is not None:
        length_cm = validate_float(length_cm, "length_cm", minimum=1, maximum=5_000)
    if species_code:
        species_mod.get_species(store, species_code)
    if store.one("SELECT code FROM rescue_cases WHERE code = ?", (code,)):
        raise ConflictError(f"rescue case {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO rescue_cases (code, kind, species_code,"
            " found_on, location, condition, cause, description,"
            " weight_kg, length_cm, reported_by, status_changed_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                species_code.upper() if species_code else None,
                found,
                location,
                condition,
                cause,
                description,
                weight_kg,
                length_cm,
                reported_by,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "rescue.report",
            "rescue_case",
            code,
            f"{kind} found {found} at {location}, {condition}," f" cause {cause}",
        )
    return get_case(store, code, as_of=day)


def get_case(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    case = _enrich_case(store, _case_row(store, code), day)
    case["assessments"] = store.all(
        "SELECT * FROM rescue_assessments WHERE case_code = ?"
        " ORDER BY assessed_on, id",
        (case["code"],),
    )
    case["sightings"] = store.all(
        "SELECT * FROM rescue_sightings WHERE case_code = ?" " ORDER BY sighted_on, id",
        (case["code"],),
    )
    return case


def list_cases(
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
        params.append(validate_choice(kind, KINDS, "kind"))
    if status:
        clauses.append("status = ?")
        params.append(validate_choice(status, CASE_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM rescue_cases{where}"  # noqa: S608
        " ORDER BY found_on, code LIMIT ?",
        (*params, limit),
    )
    return [_enrich_case(store, row, day) for row in rows]


def admit_case(
    store: Store,
    actor: str,
    code: str,
    *,
    tank_code: str,
    lead_code: str,
    permit_reference: str = "",
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    day = date_or_today(on, "on")
    permit_reference = optional_text(permit_reference, "permit_reference", max_len=80)
    if case["status"] != "reported":
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']}; only a"
            " reported case can be admitted",
            code="invalid_transition",
        )
    if day < str(case["found_on"]):
        raise ConflictError(
            f"cannot admit on {day}, before the animal was found"
            f" {case['found_on']}",
            code="date_order",
        )
    tank = tanks_mod.get_tank(store, tank_code)
    if tank["status"] != "active":
        raise ConflictError(
            f"tank {tank['code']} is {tank['status']}; a rescue"
            " animal needs an active holding tank",
            code="tank_not_active",
        )
    if tank["salinity_class"] == "fresh":
        raise ConflictError(
            f"tank {tank['code']} is freshwater; a stranded"
            f" {case['kind']} needs marine or brackish water",
            code="tank_salinity",
        )
    occupant = store.one(
        "SELECT code FROM rescue_cases WHERE tank_code = ?"
        " AND status IN ('admitted', 'in-rehab', 'release-ready')",
        (tank["code"],),
    )
    if occupant:
        raise ConflictError(
            f"tank {tank['code']} already holds rescue case"
            f" {occupant['code']}; rehab animals are isolated",
            code="tank_occupied",
        )
    lead = keepers.require_active_keeper(store, lead_code, "lead a rescue case")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE rescue_cases SET status = 'admitted',"
            " tank_code = ?, lead_code = ?, admitted_on = ?,"
            " permit_reference = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (
                tank["code"],
                lead["code"],
                day,
                permit_reference,
                day,
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "rescue.admit",
            "rescue_case",
            str(case["code"]),
            f"admitted to tank {tank['code']} under {lead['code']}" f" on {day}",
        )
    return get_case(store, str(case["code"]), as_of=day)


def assess_case(
    store: Store,
    actor: str,
    code: str,
    *,
    assessor_code: str,
    body_condition: int,
    mobility: int,
    feeding: int,
    behaviour: int,
    weight_kg: float | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    day = date_or_today(on, "on")
    scores = {
        field: validate_int(value, field, minimum=0, maximum=5)
        for field, value in (
            ("body_condition", body_condition),
            ("mobility", mobility),
            ("feeding", feeding),
            ("behaviour", behaviour),
        )
    }
    if weight_kg is not None:
        weight_kg = validate_float(
            weight_kg, "weight_kg", minimum=0.01, maximum=100_000
        )
    notes = optional_text(notes, "notes")
    if case["status"] not in ("admitted", "in-rehab", "release-ready"):
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']}; only"
            " an animal in care can be assessed",
            code="invalid_transition",
        )
    if day < str(case["admitted_on"]):
        raise ConflictError(
            f"assessment date {day} is before admission" f" {case['admitted_on']}",
            code="date_order",
        )
    assessor = keepers.require_active_keeper(
        store, assessor_code, "assess a rescue case"
    )
    total = sum(scores.values())
    condition = condition_for_total(total)
    # First assessment starts rehab; a poor score after
    # release-ready sends the animal back.
    new_status = str(case["status"])
    if new_status == "admitted":
        new_status = "in-rehab"
    elif new_status == "release-ready" and (
        total < RELEASE_MIN_TOTAL or min(scores.values()) < RELEASE_MIN_CATEGORY
    ):
        new_status = "in-rehab"
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO rescue_assessments (case_code, assessed_on,"
            " assessor_code, body_condition, mobility, feeding,"
            " behaviour, total, weight_kg, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                case["code"],
                day,
                assessor["code"],
                scores["body_condition"],
                scores["mobility"],
                scores["feeding"],
                scores["behaviour"],
                total,
                weight_kg,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        conn.execute(
            "UPDATE rescue_cases SET condition = ?, status = ?,"
            " weight_kg = COALESCE(?, weight_kg),"
            " status_changed_on = ?, updated_at = ? WHERE code = ?",
            (
                condition,
                new_status,
                weight_kg,
                day if new_status != case["status"] else case["status_changed_on"],
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "rescue.assess",
            "rescue_case",
            str(case["code"]),
            f"assessed {total}/20 ({condition}) by"
            f" {assessor['code']} on {day}"
            + (f"; status now {new_status}" if new_status != case["status"] else ""),
        )
    return get_case(store, str(case["code"]), as_of=day)


def mark_release_ready(
    store: Store,
    actor: str,
    code: str,
    *,
    approved_by: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    day = date_or_today(on, "on")
    if case["status"] != "in-rehab":
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']}; only"
            " an animal in rehab can become release-ready",
            code="invalid_transition",
        )
    approver = keepers.require_active_keeper(store, approved_by, "approve a release")
    if approver["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {approver['code']} is a {approver['role']};"
            " only a senior keeper or manager may approve release",
            code="senior_required",
        )
    if approver["code"] == case["lead_code"]:
        raise ConflictError(
            "the lead keeper cannot approve their own animal's"
            " release; a second senior must sign off",
            code="approver_is_lead",
        )
    blockers = release_blockers(
        str(case["kind"]),
        str(case["admitted_on"]),
        _latest_assessment(store, str(case["code"])),
        day,
    )
    if blockers:
        raise ConflictError(
            f"rescue case {case['code']} is not release-ready:"
            f" {'; '.join(blockers)}",
            code="release_blocked",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE rescue_cases SET status = 'release-ready',"
            " release_approved_by = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (approver["code"], day, now_iso(), case["code"]),
        )
        store.audit(
            conn,
            actor,
            "rescue.release_ready",
            "rescue_case",
            str(case["code"]),
            f"declared release-ready by {approver['code']} on {day}",
        )
    return get_case(store, str(case["code"]), as_of=day)


def release_case(
    store: Store,
    actor: str,
    code: str,
    *,
    site: str,
    tag_reference: str = "",
    satellite_tag: str = "",
    permit_reference: str = "",
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    site = validate_text(site, "site", max_len=200)
    tag_reference = optional_text(tag_reference, "tag_reference", max_len=80)
    satellite_tag = optional_text(satellite_tag, "satellite_tag", max_len=80)
    permit_reference = optional_text(
        permit_reference, "permit_reference", max_len=80
    ) or str(case["permit_reference"])
    day = date_or_today(on, "on")
    if case["status"] != "release-ready":
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']}; only"
            " a release-ready animal can be released",
            code="invalid_transition",
        )
    if case["kind"] in PROTECTED_KINDS and not permit_reference:
        raise ConflictError(
            f"a {case['kind']} is protected; release needs a permit" " reference",
            code="permit_required",
        )
    if day < str(case["status_changed_on"]):
        raise ConflictError(
            f"release date {day} is before release approval"
            f" {case['status_changed_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE rescue_cases SET status = 'released',"
            " release_site = ?, tag_reference = ?,"
            " satellite_tag = ?, permit_reference = ?,"
            " closed_on = ?, status_changed_on = ?, updated_at = ?"
            " WHERE code = ?",
            (
                site,
                tag_reference,
                satellite_tag,
                permit_reference,
                day,
                day,
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "rescue.release",
            "rescue_case",
            str(case["code"]),
            f"released at {site} on {day}"
            + (f", tag {tag_reference}" if tag_reference else ""),
        )
    return get_case(store, str(case["code"]), as_of=day)


def record_sighting(
    store: Store,
    actor: str,
    code: str,
    *,
    sighted_on: str,
    location: str,
    condition: str = "good",
    notes: str = "",
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    sighted = parse_date(sighted_on, "sighted_on")
    location = validate_text(location, "location", max_len=200)
    condition = validate_choice(condition, CONDITIONS, "condition")
    notes = optional_text(notes, "notes")
    day = date_or_today(on, "on")
    if case["status"] != "released":
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']};"
            " sightings belong to released animals",
            code="invalid_transition",
        )
    if sighted < str(case["closed_on"]):
        raise ConflictError(
            f"sighting {sighted} is before release" f" {case['closed_on']}",
            code="date_order",
        )
    if sighted > day:
        raise ValidationError(
            f"sighted_on {sighted} is after today {day}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO rescue_sightings (case_code, sighted_on,"
            " location, condition, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (case["code"], sighted, location, condition, notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "rescue.sighting",
            "rescue_case",
            str(case["code"]),
            f"sighted {sighted} at {location} ({condition}),"
            f" {days_between(str(case['closed_on']), sighted)}"
            " day(s) after release",
        )
    return get_case(store, str(case["code"]), as_of=day)


def _close_case(
    store: Store,
    actor: str,
    case: Row,
    new_status: str,
    day: str,
    detail: str,
    *,
    outcome_reason: str = "",
    destination: str = "",
    necropsy_done: bool | None = None,
) -> Row:
    if case["status"] in TERMINAL_STATUSES:
        raise ConflictError(
            f"rescue case {case['code']} is already" f" {case['status']}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE rescue_cases SET status = ?, closed_on = ?,"
            " outcome_reason = ?, destination = ?,"
            " necropsy_done = ?, status_changed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (
                new_status,
                day,
                outcome_reason,
                destination,
                None if necropsy_done is None else int(necropsy_done),
                day,
                now_iso(),
                case["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            f"rescue.{new_status}",
            "rescue_case",
            str(case["code"]),
            detail,
        )
    return get_case(store, str(case["code"]), as_of=day)


def transfer_case(
    store: Store,
    actor: str,
    code: str,
    *,
    destination: str,
    reason: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    destination = validate_text(destination, "destination", max_len=160)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    if case["status"] == "reported":
        raise ConflictError(
            "a reported case that was never admitted cannot be"
            " transferred; admit it first",
            code="invalid_transition",
        )
    return _close_case(
        store,
        actor,
        case,
        "transferred",
        day,
        f"transferred to {destination} on {day}: {reason}",
        outcome_reason=reason,
        destination=destination,
    )


def mark_non_releasable(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    decided_by: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    decider = keepers.require_active_keeper(
        store, decided_by, "declare an animal non-releasable"
    )
    if decider["role"] not in keepers.SENIOR_ROLES:
        raise ConflictError(
            f"keeper {decider['code']} is a {decider['role']}; only"
            " a senior keeper or manager may declare an animal"
            " non-releasable",
            code="senior_required",
        )
    if case["status"] not in ("in-rehab", "release-ready"):
        raise ConflictError(
            f"rescue case {case['code']} is {case['status']};"
            " non-releasable is decided from rehab",
            code="invalid_transition",
        )
    return _close_case(
        store,
        actor,
        case,
        "non-releasable",
        day,
        f"declared non-releasable by {decider['code']} on {day}:" f" {reason}",
        outcome_reason=reason,
    )


def record_death(
    store: Store,
    actor: str,
    code: str,
    *,
    cause: str,
    necropsy_done: bool = False,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    cause = validate_text(cause, "cause", max_len=300)
    day = date_or_today(on, "on")
    return _close_case(
        store,
        actor,
        case,
        "died",
        day,
        f"died on {day}: {cause}"
        + ("; necropsy done" if necropsy_done else "; no necropsy"),
        outcome_reason=cause,
        necropsy_done=necropsy_done,
    )


def euthanise_case(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    approved_by: str,
    on: str | None = None,
) -> Row:
    case = _case_row(store, code)
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    approver = keepers.require_active_keeper(store, approved_by, "approve euthanasia")
    if approver["role"] not in (*keepers.SENIOR_ROLES, "vet-tech"):
        raise ConflictError(
            f"keeper {approver['code']} is a {approver['role']};"
            " euthanasia needs a vet-tech, senior keeper or manager",
            code="senior_required",
        )
    return _close_case(
        store,
        actor,
        case,
        "euthanised",
        day,
        f"euthanised on {day} approved by {approver['code']}:" f" {reason}",
        outcome_reason=reason,
        necropsy_done=True,
    )


def due_rescue(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []

    def add(case: Row, reason: str, due_on: str, detail: str) -> None:
        rows.append(
            {
                "code": case["code"],
                "kind": case["kind"],
                "reason": reason,
                "due_on": due_on,
                "detail": detail,
            }
        )

    for case in list_cases(store, as_of=day, limit=1000):
        status = str(case["status"])
        if (
            status == "reported"
            and days_between(str(case["found_on"]), day) > ADMISSION_WAIT_DAYS
        ):
            add(
                case,
                "awaiting-admission",
                str(case["found_on"]),
                f"{case['kind']} reported {case['found_on']} at"
                f" {case['location']} still not admitted",
            )
        if case["assessment_overdue"]:
            add(
                case,
                "assessment-overdue",
                str(case["next_assessment_due_on"]),
                f"{case['condition']} {case['kind']} in tank"
                f" {case['tank_code']} was due assessment"
                f" {case['next_assessment_due_on']}",
            )
        if status in ("admitted", "in-rehab") and (
            case["days_in_care"] is not None
            and int(case["days_in_care"]) > LONG_STAY_DAYS
        ):
            add(
                case,
                "long-stay",
                str(case["admitted_on"]),
                f"{case['days_in_care']} days in care; review" " releasability",
            )
        if (
            status == "release-ready"
            and days_between(str(case["status_changed_on"]), day) > RELEASE_WAIT_DAYS
        ):
            add(
                case,
                "awaiting-release",
                str(case["status_changed_on"]),
                f"release-ready since {case['status_changed_on']};"
                " find a release window",
            )
    rows.sort(key=lambda r: (str(r["due_on"]), str(r["code"])))
    return rows


def rescue_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    cases = list_cases(store, as_of=day, limit=1000)
    by_kind: list[Row] = []
    for kind in KINDS:
        subset = [c for c in cases if c["kind"] == kind]
        if not subset:
            continue
        closed = [c for c in subset if c["status"] in TERMINAL_STATUSES]
        released = [c for c in subset if c["status"] == "released"]
        stays = sorted(
            int(c["days_in_care"]) for c in closed if c["days_in_care"] is not None
        )
        by_kind.append(
            {
                "kind": kind,
                "cases": len(subset),
                "in_care": sum(1 for c in subset if c["status"] in LIVE_STATUSES),
                "released": len(released),
                "release_rate_percent": percent(len(released), len(closed)),
                "median_days_in_care": (stays[len(stays) // 2] if stays else None),
                "sightings": sum(int(c["sighting_count"]) for c in subset),
            }
        )
    closed_all = [c for c in cases if c["status"] in TERMINAL_STATUSES]
    released_all = [c for c in cases if c["status"] == "released"]
    return {
        "as_of": day,
        "cases": len(cases),
        "in_care": sum(1 for c in cases if c["status"] in LIVE_STATUSES),
        "released": len(released_all),
        "transferred": sum(1 for c in cases if c["status"] == "transferred"),
        "non_releasable": sum(1 for c in cases if c["status"] == "non-releasable"),
        "died": sum(1 for c in cases if c["status"] == "died"),
        "euthanised": sum(1 for c in cases if c["status"] == "euthanised"),
        "release_rate_percent": percent(len(released_all), len(closed_all)),
        "sightings": sum(int(c["sighting_count"]) for c in cases),
        "by_kind": by_kind,
    }
