"""Housekeeping: cleaning zones, inspections, spills, evidence.

Visitors judge the aquarium by its glass, floors and restrooms
long before they judge its husbandry, and a wet floor beside a
touch pool is a liability, not a cosmetic issue. Housekeeping is
therefore scheduled, inspected and evidenced like any other
safety system:

* **Zones carry their own clocks.** Each zone -- gallery,
  restrooms, cafe, entrance, back-of-house -- fixes a routine
  cleaning interval in hours, a deep-clean interval in days and
  an inspection interval. A gallery zone belongs to an exhibit,
  and its deep clean happens before opening or while the exhibit
  is closed, never around visitors.
* **Cleans are records, not claims.** Every clean names who did
  it (an active keeper, or a contractor whose cost is recorded),
  when, how long it took and what consumables cost. Routine and
  deep cleans reset their clocks; spill and biohazard cleans do
  not, because mopping a spill is not cleaning the zone.
* **Inspections bite.** A scored inspection below the zone's pass
  mark opens a corrective reclean action with a next-day
  deadline. The action closes only on evidence: a routine or
  deep clean recorded after the failed inspection. A later
  passing inspection is what proves the zone recovered.
* **Spills run against a clock.** Spill, biohazard and
  broken-glass reports carry response targets by kind; resolving
  one links the clean that dealt with it and freezes the
  response time and whether the target was met, so the report
  shows response performance rather than anecdotes.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
    format_money,
    now_iso,
    optional_text,
    parse_money_cents,
    parse_time_minutes,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

ZONE_KINDS = (
    "gallery",
    "restrooms",
    "cafe",
    "entrance",
    "office",
    "back-of-house",
    "outdoor",
)
ZONE_STATUSES = ("active", "closed")
CLEAN_KINDS = ("routine", "deep", "spill", "biohazard")
REPORT_KINDS = ("spill", "biohazard", "broken-glass")
ACTION_STATUSES = ("open", "completed")

# Response targets in minutes, by report kind.
RESPONSE_TARGET_MINUTES = {"spill": 120, "biohazard": 60, "broken-glass": 30}
# Deep cleans of a gallery finish before this minute of the day
# unless the exhibit is closed.
OPENING_MINUTES = 9 * 60
DEFAULT_PASS_SCORE = 80


def _moment(day: str, minutes: int) -> datetime:
    return datetime.combine(date.fromisoformat(day), time()) + timedelta(
        minutes=minutes
    )


def _zone_row(store: Store, code: str) -> Row:
    code = validate_code(code, "cleaning zone code")
    row = store.one("SELECT * FROM cleaning_zones WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"cleaning zone {code} does not exist", code="zone_not_found"
        )
    return row


def _last_clean(store: Store, zone_code: str, kinds: tuple[str, ...]) -> Row | None:
    marks = ", ".join("?" for _ in kinds)
    return store.one(
        "SELECT * FROM cleaning_records WHERE zone_code = ?"  # noqa: S608
        f" AND kind IN ({marks})"
        " ORDER BY cleaned_on DESC, cleaned_minutes DESC, id DESC LIMIT 1",
        (zone_code, *kinds),
    )


def _decorate_zone(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = date_or_today(as_of, "as_of")
    end_of_day = _moment(day, 24 * 60)
    routine = _last_clean(store, str(row["code"]), ("routine", "deep"))
    if routine is None:
        row["last_routine_clean_on"] = None
        row["routine_overdue_hours"] = None
        row["routine_due"] = True
    else:
        due_at = _moment(
            str(routine["cleaned_on"]), int(routine["cleaned_minutes"])
        ) + timedelta(hours=float(row["routine_interval_hours"]))
        row["last_routine_clean_on"] = routine["cleaned_on"]
        row["routine_due_at"] = due_at.isoformat(timespec="minutes")
        row["routine_overdue_hours"] = round(
            max(0.0, (end_of_day - due_at).total_seconds() / 3600), 1
        )
        row["routine_due"] = due_at <= end_of_day
    deep = _last_clean(store, str(row["code"]), ("deep",))
    deep_base = str(deep["cleaned_on"]) if deep else str(row["created_on"])
    row["last_deep_clean_on"] = deep["cleaned_on"] if deep else None
    row["deep_due_on"] = add_days(deep_base, int(row["deep_interval_days"]))
    row["deep_due"] = str(row["deep_due_on"]) <= day
    inspection = store.one(
        "SELECT * FROM cleaning_inspections WHERE zone_code = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    insp_base = (
        str(inspection["inspected_on"]) if inspection else str(row["created_on"])
    )
    row["last_inspection_on"] = inspection["inspected_on"] if inspection else None
    row["last_inspection_score"] = inspection["score"] if inspection else None
    row["inspection_due_on"] = add_days(insp_base, int(row["inspection_interval_days"]))
    row["inspection_due"] = str(row["inspection_due_on"]) <= day
    row["open_actions"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM cleaning_actions"
            " WHERE zone_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    row["open_reports"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM spill_reports"
            " WHERE zone_code = ? AND resolved_cleaning_id IS NULL",
            (row["code"],),
        )
        or 0
    )
    return row


def get_zone(store: Store, code: str, *, as_of: str | None = None) -> Row:
    return _decorate_zone(store, _zone_row(store, code), as_of=as_of)


def list_zones(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, ZONE_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ZONE_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM cleaning_zones{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_zone(store, row) for row in rows]


def create_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    exhibit_code: str | None = None,
    area_m2: float = 0.0,
    routine_interval_hours: float = 24.0,
    deep_interval_days: int = 30,
    inspection_interval_days: int = 7,
    pass_score: int = DEFAULT_PASS_SCORE,
    created_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "cleaning zone code")
    name = validate_text(name, "name", max_len=120)
    kind = validate_choice(kind, ZONE_KINDS, "kind")
    if kind == "gallery" and not exhibit_code:
        raise ValidationError(
            "a gallery zone belongs to an exhibit", code="exhibit_required"
        )
    area_m2 = validate_float(area_m2, "area_m2", minimum=0, maximum=100000)
    routine_interval_hours = validate_float(
        routine_interval_hours, "routine_interval_hours", minimum=0.5, maximum=720
    )
    deep_interval_days = validate_int(
        deep_interval_days, "deep_interval_days", minimum=1, maximum=365
    )
    inspection_interval_days = validate_int(
        inspection_interval_days, "inspection_interval_days", minimum=1, maximum=90
    )
    pass_score = validate_int(pass_score, "pass_score", minimum=1, maximum=100)
    day = date_or_today(created_on, "created_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if exhibit_code is not None:
            exhibit_code = validate_code(exhibit_code, "exhibit code")
            if (
                store.one("SELECT code FROM exhibits WHERE code = ?", (exhibit_code,))
                is None
            ):
                raise NotFoundError(
                    f"exhibit {exhibit_code} does not exist",
                    code="exhibit_not_found",
                )
        if conn.execute(
            "SELECT code FROM cleaning_zones WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"cleaning zone {code} already exists", code="zone_exists"
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO cleaning_zones (code, name, kind, exhibit_code,"
            " area_m2, routine_interval_hours, deep_interval_days,"
            " inspection_interval_days, pass_score, status, created_on,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                exhibit_code,
                area_m2,
                routine_interval_hours,
                deep_interval_days,
                inspection_interval_days,
                pass_score,
                day,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "cleaning_zone_created",
            "cleaning_zone",
            code,
            f"{name} ({kind}), routine every {routine_interval_hours}h,"
            f" deep every {deep_interval_days}d",
        )
    return get_zone(store, code)


def set_zone_status(store: Store, actor: str, code: str, status: str) -> Row:
    status = validate_choice(status, ZONE_STATUSES, "status")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, code)
        if zone["status"] == status:
            raise ConflictError(
                f"cleaning zone {code} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE cleaning_zones SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), zone["code"]),
        )
        store.audit(
            conn,
            actor,
            "cleaning_zone_status",
            "cleaning_zone",
            str(zone["code"]),
            f"{zone['status']} -> {status}",
        )
    return get_zone(store, code)


# -- cleaning records ---------------------------------------------------------


def record_cleaning(
    store: Store,
    actor: str,
    zone_code: str,
    *,
    kind: str = "routine",
    cleaned_on: str | None = None,
    cleaned_at: str = "07:00",
    keeper_code: str | None = None,
    contractor: str = "",
    duration_minutes: int = 30,
    consumables_cost: str | int = 0,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, CLEAN_KINDS, "kind")
    day = date_or_today(cleaned_on, "cleaned_on")
    minutes = parse_time_minutes(cleaned_at, "cleaned_at")
    duration_minutes = validate_int(
        duration_minutes, "duration_minutes", minimum=1, maximum=1440
    )
    cost_cents = parse_money_cents(str(consumables_cost), "consumables_cost")
    if cost_cents < 0:
        raise ValidationError(
            "consumables cost cannot be negative", code="invalid_money"
        )
    contractor = optional_text(contractor, "contractor", max_len=120)
    if bool(keeper_code) == bool(contractor):
        raise ValidationError(
            "exactly one of keeper_code and contractor names the cleaner",
            code="cleaner_required",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code)
        if zone["status"] != "active":
            raise ConflictError(
                f"cleaning zone {zone['code']} is closed", code="zone_closed"
            )
        if keeper_code is not None:
            keeper_code = validate_code(keeper_code, "keeper code")
            keeper = store.one("SELECT * FROM keepers WHERE code = ?", (keeper_code,))
            if keeper is None:
                raise NotFoundError(
                    f"keeper {keeper_code} does not exist",
                    code="keeper_not_found",
                )
            if keeper["status"] != "active":
                raise ConflictError(
                    f"keeper {keeper_code} is {keeper['status']};"
                    " only active keepers clean",
                    code="keeper_not_active",
                )
        if kind == "deep" and zone["kind"] == "gallery" and zone["exhibit_code"]:
            exhibit = store.one(
                "SELECT * FROM exhibits WHERE code = ?", (zone["exhibit_code"],)
            )
            if (
                exhibit is not None
                and exhibit["status"] == "open"
                and minutes >= OPENING_MINUTES
            ):
                raise ConflictError(
                    f"deep-cleaning gallery {zone['code']} around visitors"
                    f" is refused; finish before {format_minutes(OPENING_MINUTES)}"
                    " or close the exhibit",
                    code="deep_clean_around_visitors",
                )
        cursor = conn.execute(
            "INSERT INTO cleaning_records (zone_code, kind, cleaned_on,"
            " cleaned_minutes, keeper_code, contractor, duration_minutes,"
            " consumables_cost_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"],
                kind,
                day,
                minutes,
                keeper_code,
                contractor,
                duration_minutes,
                cost_cents,
                notes,
                now_iso(),
            ),
        )
        cleaning_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "zone_cleaned",
            "cleaning_zone",
            str(zone["code"]),
            f"{kind} clean on {day} {format_minutes(minutes)} by"
            f" {keeper_code or contractor}, {duration_minutes} minutes",
        )
    row = store.one("SELECT * FROM cleaning_records WHERE id = ?", (cleaning_id,))
    return dict(row) if row else {}


def list_cleanings(
    store: Store, zone_code: str | None = None, *, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "cleaning zone code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, CLEAN_KINDS, "kind"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM cleaning_records{where}"  # noqa: S608
        " ORDER BY cleaned_on, cleaned_minutes, id",
        tuple(params),
    )


# -- inspections and corrective actions ---------------------------------------


def record_inspection(
    store: Store,
    actor: str,
    zone_code: str,
    *,
    score: int,
    inspector: str,
    inspected_on: str | None = None,
    findings: str = "",
) -> Row:
    score = validate_int(score, "score", minimum=0, maximum=100)
    inspector = validate_text(inspector, "inspector", max_len=100)
    day = date_or_today(inspected_on, "inspected_on")
    findings = optional_text(findings, "findings")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code)
        passed = score >= int(zone["pass_score"])
        cursor = conn.execute(
            "INSERT INTO cleaning_inspections (zone_code, inspected_on,"
            " inspector, score, passed, findings, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (zone["code"], day, inspector, score, int(passed), findings, now_iso()),
        )
        inspection_id = int(cursor.lastrowid or 0)
        action_id = None
        if not passed:
            existing = store.one(
                "SELECT id FROM cleaning_actions WHERE zone_code = ?"
                " AND status = 'open'",
                (zone["code"],),
            )
            if existing is None:
                cursor = conn.execute(
                    "INSERT INTO cleaning_actions (zone_code,"
                    " inspection_id, opened_on, deadline_on, status,"
                    " created_at) VALUES (?, ?, ?, ?, 'open', ?)",
                    (zone["code"], inspection_id, day, add_days(day, 1), now_iso()),
                )
                action_id = int(cursor.lastrowid or 0)
            else:
                action_id = int(existing["id"])
        store.audit(
            conn,
            actor,
            "zone_inspected",
            "cleaning_zone",
            str(zone["code"]),
            f"inspection {score}/100 by {inspector} on {day}:"
            f" {'pass' if passed else 'FAIL, reclean action opened'}",
        )
    row = store.one("SELECT * FROM cleaning_inspections WHERE id = ?", (inspection_id,))
    result = dict(row) if row else {}
    result["action_id"] = action_id
    return result


def list_actions(store: Store, *, open_only: bool = False) -> list[Row]:
    if open_only:
        return store.all(
            "SELECT * FROM cleaning_actions WHERE status = 'open'"
            " ORDER BY deadline_on, id"
        )
    return store.all("SELECT * FROM cleaning_actions ORDER BY opened_on, id")


def complete_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    cleaning_id: int,
    completed_on: str | None = None,
) -> Row:
    action_id = validate_int(action_id, "action_id", minimum=1)
    cleaning_id = validate_int(cleaning_id, "cleaning_id", minimum=1)
    day = date_or_today(completed_on, "completed_on")
    with store.mutate(actor) as conn:
        action = store.one("SELECT * FROM cleaning_actions WHERE id = ?", (action_id,))
        if action is None:
            raise NotFoundError(
                f"cleaning action {action_id} does not exist",
                code="action_not_found",
            )
        if action["status"] != "open":
            raise ConflictError(
                f"cleaning action {action_id} is already completed",
                code="action_completed",
            )
        cleaning = store.one(
            "SELECT * FROM cleaning_records WHERE id = ?", (cleaning_id,)
        )
        if cleaning is None:
            raise NotFoundError(
                f"cleaning record {cleaning_id} does not exist",
                code="cleaning_not_found",
            )
        if cleaning["zone_code"] != action["zone_code"]:
            raise ValidationError(
                "the evidence clean belongs to another zone",
                code="wrong_zone",
            )
        if cleaning["kind"] not in ("routine", "deep"):
            raise ValidationError(
                f"a {cleaning['kind']} clean does not close a reclean"
                " action; routine or deep evidence is required",
                code="wrong_clean_kind",
            )
        if str(cleaning["cleaned_on"]) < str(action["opened_on"]):
            raise ValidationError(
                "the evidence clean predates the failed inspection",
                code="evidence_predates",
            )
        conn.execute(
            "UPDATE cleaning_actions SET status = 'completed',"
            " completed_on = ?, cleaning_id = ? WHERE id = ?",
            (day, cleaning_id, action_id),
        )
        store.audit(
            conn,
            actor,
            "cleaning_action_completed",
            "cleaning_zone",
            str(action["zone_code"]),
            f"reclean action {action_id} closed by cleaning" f" {cleaning_id} on {day}",
        )
    row = store.one("SELECT * FROM cleaning_actions WHERE id = ?", (action_id,))
    return dict(row) if row else {}


# -- spill reports ------------------------------------------------------------


def report_spill(
    store: Store,
    actor: str,
    zone_code: str,
    *,
    kind: str = "spill",
    reported_on: str | None = None,
    reported_at: str = "12:00",
    description: str = "",
) -> Row:
    kind = validate_choice(kind, REPORT_KINDS, "kind")
    day = date_or_today(reported_on, "reported_on")
    minutes = parse_time_minutes(reported_at, "reported_at")
    description = optional_text(description, "description")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code)
        cursor = conn.execute(
            "INSERT INTO spill_reports (zone_code, kind, reported_on,"
            " reported_minutes, target_minutes, description, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"],
                kind,
                day,
                minutes,
                RESPONSE_TARGET_MINUTES[kind],
                description,
                now_iso(),
            ),
        )
        report_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "spill_reported",
            "cleaning_zone",
            str(zone["code"]),
            f"{kind} report {report_id} at {day} {format_minutes(minutes)},"
            f" target {RESPONSE_TARGET_MINUTES[kind]} minutes",
        )
    row = store.one("SELECT * FROM spill_reports WHERE id = ?", (report_id,))
    return dict(row) if row else {}


def resolve_spill(store: Store, actor: str, report_id: int, *, cleaning_id: int) -> Row:
    report_id = validate_int(report_id, "report_id", minimum=1)
    cleaning_id = validate_int(cleaning_id, "cleaning_id", minimum=1)
    with store.mutate(actor) as conn:
        report = store.one("SELECT * FROM spill_reports WHERE id = ?", (report_id,))
        if report is None:
            raise NotFoundError(
                f"spill report {report_id} does not exist",
                code="report_not_found",
            )
        if report["resolved_cleaning_id"] is not None:
            raise ConflictError(
                f"spill report {report_id} is already resolved",
                code="report_resolved",
            )
        cleaning = store.one(
            "SELECT * FROM cleaning_records WHERE id = ?", (cleaning_id,)
        )
        if cleaning is None:
            raise NotFoundError(
                f"cleaning record {cleaning_id} does not exist",
                code="cleaning_not_found",
            )
        if cleaning["zone_code"] != report["zone_code"]:
            raise ValidationError(
                "the resolving clean belongs to another zone", code="wrong_zone"
            )
        expected_kind = "biohazard" if report["kind"] == "biohazard" else "spill"
        if cleaning["kind"] != expected_kind:
            raise ValidationError(
                f"a {report['kind']} report resolves with a {expected_kind}"
                f" clean, not {cleaning['kind']}",
                code="wrong_clean_kind",
            )
        reported = _moment(str(report["reported_on"]), int(report["reported_minutes"]))
        cleaned = _moment(str(cleaning["cleaned_on"]), int(cleaning["cleaned_minutes"]))
        response = int((cleaned - reported).total_seconds() // 60)
        if response < 0:
            raise ValidationError(
                "the resolving clean predates the report", code="evidence_predates"
            )
        met = response <= int(report["target_minutes"])
        conn.execute(
            "UPDATE spill_reports SET resolved_cleaning_id = ?,"
            " response_minutes = ?, target_met = ? WHERE id = ?",
            (cleaning_id, response, int(met), report_id),
        )
        store.audit(
            conn,
            actor,
            "spill_resolved",
            "cleaning_zone",
            str(report["zone_code"]),
            f"{report['kind']} report {report_id} resolved in"
            f" {response} minutes (target {report['target_minutes']}):"
            f" {'met' if met else 'MISSED'}",
        )
    row = store.one("SELECT * FROM spill_reports WHERE id = ?", (report_id,))
    return dict(row) if row else {}


def list_reports(store: Store, *, open_only: bool = False) -> list[Row]:
    if open_only:
        return store.all(
            "SELECT * FROM spill_reports"
            " WHERE resolved_cleaning_id IS NULL"
            " ORDER BY reported_on, reported_minutes, id"
        )
    return store.all(
        "SELECT * FROM spill_reports" " ORDER BY reported_on, reported_minutes, id"
    )


# -- due and report -----------------------------------------------------------


def housekeeping_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    routine_overdue = []
    deep_overdue = []
    inspections_due = []
    for zone in list_zones(store, status="active"):
        decorated = _decorate_zone(store, zone, as_of=day)
        if decorated["routine_due"]:
            routine_overdue.append(decorated)
        if decorated["deep_due"]:
            deep_overdue.append(decorated)
        if decorated["inspection_due"]:
            inspections_due.append(decorated)
    overdue_actions = []
    for action in list_actions(store, open_only=True):
        entry = dict(action)
        entry["days_overdue"] = max(0, days_between(str(action["deadline_on"]), day))
        overdue_actions.append(entry)
    open_reports = []
    end_of_day = _moment(day, 24 * 60)
    for report in list_reports(store, open_only=True):
        reported = _moment(str(report["reported_on"]), int(report["reported_minutes"]))
        age = int((end_of_day - reported).total_seconds() // 60)
        entry = dict(report)
        entry["age_minutes"] = age
        entry["past_target"] = age > int(report["target_minutes"])
        open_reports.append(entry)
    return {
        "as_of": day,
        "routine_overdue": routine_overdue,
        "deep_overdue": deep_overdue,
        "inspections_due": inspections_due,
        "open_actions": overdue_actions,
        "open_reports": open_reports,
        "due_count": len(routine_overdue)
        + len(deep_overdue)
        + len(inspections_due)
        + len(overdue_actions)
        + len(open_reports),
    }


def housekeeping_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    zones = list_zones(store)
    cleans = list_cleanings(store)
    inspections = store.all("SELECT * FROM cleaning_inspections")
    reports = list_reports(store)
    resolved = [r for r in reports if r["resolved_cleaning_id"] is not None]
    total_area = sum(float(z["area_m2"]) for z in zones)
    consumables = sum(int(c["consumables_cost_cents"]) for c in cleans)
    minutes = sum(int(c["duration_minutes"]) for c in cleans)
    scores = [int(i["score"]) for i in inspections]
    responses = [int(r["response_minutes"]) for r in resolved]
    return {
        "as_of": day,
        "zones": len(zones),
        "cleans": len(cleans),
        "cleans_by_kind": {
            kind: sum(1 for c in cleans if c["kind"] == kind) for kind in CLEAN_KINDS
        },
        "cleaning_hours": round(minutes / 60, 1),
        "consumables_cents": consumables,
        "consumables": format_money(consumables),
        "cost_per_m2_cents": (
            round(consumables / total_area, 2) if total_area else None
        ),
        "inspections": len(inspections),
        "inspection_pass_percent": percent(
            sum(1 for i in inspections if i["passed"]), len(inspections)
        ),
        "average_inspection_score": (
            round(sum(scores) / len(scores), 1) if scores else None
        ),
        "open_actions": len(list_actions(store, open_only=True)),
        "spill_reports": len(reports),
        "spill_target_met_percent": percent(
            sum(1 for r in resolved if r["target_met"]), len(resolved)
        ),
        "average_response_minutes": (
            round(sum(responses) / len(responses), 1) if responses else None
        ),
        "open_reports": len(reports) - len(resolved),
    }
