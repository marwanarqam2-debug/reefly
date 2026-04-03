"""Building water hygiene: outlets, flushing, temperatures, Legionella.

Tank water has its own modules; this is the water in the building's
pipes -- taps, showers, hose bibs, drinking fountains and eyewash
stations -- where the hazard is Legionella growing in warm,
stagnant pipework. The control regime is the standard one, made
mechanical:

* **Outlets are flushed on a clock.** Little-used outlets are
  flushed at their interval (weekly by default); an outlet taken
  out of use still stagnates, so after thirty days out of use it
  surfaces as a remove-or-flush finding instead of being forgotten.
* **Temperatures are judged against bands.** Hot water must reach
  50 C within a minute, cold must be at or below 20 C within two,
  and mixed (anti-scald) outlets must sit in 38-43 C. A failing
  check opens a remedial action in the same transaction; sentinel
  outlets (nearest and furthest from the calorifier) are checked
  weekly, the rest monthly.
* **Samples carry action levels.** Legionella below 100 CFU/L
  passes, 100-999 is a monitor result that opens a resample and an
  investigation, 1000+ is a failure that opens disinfection, and
  10000+ takes the outlet out of use on the spot. A disinfection
  action cannot be closed on assertion: a later sample under
  100 CFU/L must exist, so closure is evidence, not paperwork.
* **Risk assessments expire by rating.** High-risk systems are
  reassessed every six months, medium yearly, low every two
  years; a new assessment supersedes the old one for its area.
"""

from __future__ import annotations

import sqlite3

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    add_months,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

OUTLET_KINDS = (
    "tap",
    "shower",
    "hose-bib",
    "drinking-fountain",
    "eyewash",
    "toilet-cistern",
    "expansion-vessel",
    "calorifier",
)
SUPPLIES = ("hot", "cold", "mixed")
OUTLET_STATUSES = ("in-service", "out-of-use", "decommissioned")
ACTION_KINDS = (
    "flush",
    "descale",
    "disinfect",
    "replace-valve",
    "resample",
    "investigate",
    "remove-outlet",
)
ACTION_STATUSES = ("open", "completed", "cancelled")
SEVERITIES = ("low", "medium", "high", "critical")
RISK_RATINGS = ("low", "medium", "high")

HOT_MIN_C = 50.0
HOT_WITHIN_SECONDS = 60
COLD_MAX_C = 20.0
COLD_WITHIN_SECONDS = 120
MIXED_MIN_C = 38.0
MIXED_MAX_C = 43.0
LEGIONELLA_MONITOR_CFU = 100
LEGIONELLA_FAIL_CFU = 1000
LEGIONELLA_SHUTDOWN_CFU = 10_000
OUT_OF_USE_STAGNATION_DAYS = 30
SAMPLE_INTERVAL_DAYS = 90
ACTION_DUE_DAYS = {"critical": 1, "high": 7, "medium": 30, "low": 90}
REVIEW_MONTHS = {"high": 6, "medium": 12, "low": 24}


def temperature_verdict(supply: str, temp_c: float, seconds_to_temp: int) -> str:
    """Judge a temperature check against its supply band."""
    if supply == "hot":
        ok = temp_c >= HOT_MIN_C and seconds_to_temp <= HOT_WITHIN_SECONDS
    elif supply == "cold":
        ok = temp_c <= COLD_MAX_C and seconds_to_temp <= COLD_WITHIN_SECONDS
    else:
        ok = MIXED_MIN_C <= temp_c <= MIXED_MAX_C
    return "pass" if ok else "fail"


def legionella_verdict(cfu_per_litre: int) -> str:
    if cfu_per_litre >= LEGIONELLA_FAIL_CFU:
        return "fail"
    if cfu_per_litre >= LEGIONELLA_MONITOR_CFU:
        return "monitor"
    return "pass"


def _outlet_row(store: Store, code: str) -> Row:
    code = validate_code(code, "outlet code")
    row = store.one("SELECT * FROM water_outlets WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"outlet {code} does not exist", code="outlet_not_found")
    return row


def create_outlet(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    supply: str,
    location: str,
    exhibit_code: str | None = None,
    sentinel: bool = False,
    flush_interval_days: int = 7,
    installed_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "outlet code")
    kind = validate_choice(kind, OUTLET_KINDS, "kind")
    supply = validate_choice(supply, SUPPLIES, "supply")
    location = validate_text(location, "location")
    interval = validate_int(
        flush_interval_days, "flush_interval_days", minimum=1, maximum=90
    )
    installed = date_or_today(installed_on, "installed_on")
    notes = optional_text(notes, "notes")
    if kind == "shower" and supply == "cold":
        raise ValidationError(
            "a shower on a cold-only supply is a scald-control"
            " finding, not an outlet; register it as mixed",
            code="shower_needs_mixed",
        )
    with store.mutate(actor) as conn:
        exhibit = None
        if exhibit_code:
            exhibit = validate_code(exhibit_code, "exhibit code")
            if not conn.execute(
                "SELECT code FROM exhibits WHERE code = ?", (exhibit,)
            ).fetchone():
                raise NotFoundError(
                    f"exhibit {exhibit} does not exist",
                    code="exhibit_not_found",
                )
        if conn.execute(
            "SELECT code FROM water_outlets WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"outlet {code} already exists", code="outlet_exists")
        conn.execute(
            "INSERT INTO water_outlets (code, kind, supply, location,"
            " exhibit_code, sentinel, flush_interval_days, status,"
            " installed_on, last_flushed_on, status_since_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " 'in-service', ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                supply,
                location,
                exhibit,
                int(sentinel),
                interval,
                installed,
                installed,
                installed,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "outlet_created",
            "water_outlet",
            code,
            f"{supply} {kind} at {location}" + (" (sentinel)" if sentinel else ""),
        )
    return get_outlet(store, code)


def _decorate_outlet(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["flush_due_on"] = add_days(
        str(row["last_flushed_on"]), int(row["flush_interval_days"])
    )
    row["flush_overdue"] = (
        row["status"] == "in-service" and str(row["flush_due_on"]) < day
    )
    temp_interval = 7 if row["sentinel"] else 30
    last_temp = store.one(
        "SELECT MAX(checked_on) AS latest FROM outlet_temp_checks"
        " WHERE outlet_code = ?",
        (row["code"],),
    )
    latest_temp = last_temp["latest"] if last_temp else None
    row["last_temp_check_on"] = latest_temp
    row["temp_check_due_on"] = add_days(
        str(latest_temp or row["installed_on"]), temp_interval
    )
    row["temp_check_overdue"] = (
        row["status"] == "in-service" and str(row["temp_check_due_on"]) < day
    )
    last_sample = store.one(
        "SELECT sampled_on, legionella_cfu, verdict FROM outlet_samples"
        " WHERE outlet_code = ? ORDER BY sampled_on DESC, id DESC"
        " LIMIT 1",
        (row["code"],),
    )
    row["last_sample"] = dict(last_sample) if last_sample else None
    row["sample_due_on"] = add_days(
        str(last_sample["sampled_on"]) if last_sample else str(row["installed_on"]),
        SAMPLE_INTERVAL_DAYS,
    )
    row["sample_overdue"] = (
        bool(row["sentinel"])
        and row["status"] == "in-service"
        and str(row["sample_due_on"]) < day
    )
    row["open_actions"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM hygiene_actions"
            " WHERE outlet_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    row["stagnant"] = (
        row["status"] == "out-of-use"
        and days_between(str(row["status_since_on"]), day) > OUT_OF_USE_STAGNATION_DAYS
    )
    return row


def get_outlet(store: Store, code: str, *, as_of: str | None = None) -> Row:
    outlet = _decorate_outlet(store, _outlet_row(store, code), as_of=as_of)
    outlet["temp_checks"] = store.all(
        "SELECT * FROM outlet_temp_checks WHERE outlet_code = ?"
        " ORDER BY checked_on DESC, id DESC LIMIT 20",
        (outlet["code"],),
    )
    outlet["samples"] = store.all(
        "SELECT * FROM outlet_samples WHERE outlet_code = ?"
        " ORDER BY sampled_on DESC, id DESC LIMIT 20",
        (outlet["code"],),
    )
    outlet["actions"] = list_actions(store, outlet_code=code)
    return outlet


def list_outlets(
    store: Store,
    *,
    status: str | None = None,
    exhibit_code: str | None = None,
    sentinel: bool | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, OUTLET_STATUSES, "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    if sentinel is not None:
        clauses.append("sentinel = ?")
        params.append(int(sentinel))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM water_outlets{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_outlet(store, row, as_of=as_of) for row in rows]


def set_outlet_status(
    store: Store,
    actor: str,
    code: str,
    *,
    status: str,
    on: str | None = None,
    reason: str = "",
) -> Row:
    status = validate_choice(status, OUTLET_STATUSES, "status")
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        outlet = _outlet_row(store, code)
        if outlet["status"] == status:
            raise ConflictError(
                f"outlet {outlet['code']} is already {status}",
                code="status_unchanged",
            )
        if status == "in-service" and outlet["status"] == "out-of-use":
            latest = conn.execute(
                "SELECT legionella_cfu FROM outlet_samples"
                " WHERE outlet_code = ?"
                " ORDER BY sampled_on DESC, id DESC LIMIT 1",
                (outlet["code"],),
            ).fetchone()
            if latest and int(latest["legionella_cfu"]) >= LEGIONELLA_FAIL_CFU:
                raise ConflictError(
                    f"outlet {outlet['code']} last sampled"
                    f" {latest['legionella_cfu']} CFU/L; it returns"
                    " only on a passing resample",
                    code="resample_required",
                )
        conn.execute(
            "UPDATE water_outlets SET status = ?, status_since_on = ?,"
            " updated_at = ? WHERE code = ?",
            (status, day, now_iso(), outlet["code"]),
        )
        store.audit(
            conn,
            actor,
            "outlet_status",
            "water_outlet",
            str(outlet["code"]),
            f"{outlet['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_outlet(store, code, as_of=day)


def _open_action(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    *,
    outlet_code: str,
    kind: str,
    severity: str,
    reason: str,
    day: str,
) -> int:
    """Open a remedial action unless an identical one is already open."""
    existing = conn.execute(
        "SELECT id FROM hygiene_actions WHERE outlet_code = ?"
        " AND kind = ? AND status = 'open'",
        (outlet_code, kind),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cursor = conn.execute(
        "INSERT INTO hygiene_actions (outlet_code, kind, severity,"
        " reason, opened_on, due_on, status, completed_on,"
        " completed_by, evidence, cost_cents, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, NULL, '', 0, ?, ?)",
        (
            outlet_code,
            kind,
            severity,
            reason,
            day,
            add_days(day, ACTION_DUE_DAYS[severity]),
            now_iso(),
            now_iso(),
        ),
    )
    store.audit(
        conn,
        actor,
        "hygiene_action_opened",
        "water_outlet",
        outlet_code,
        f"{severity} {kind}: {reason}",
    )
    return int(cursor.lastrowid or 0)


def record_flush(
    store: Store,
    actor: str,
    outlet_code: str,
    *,
    flushed_by: str,
    duration_minutes: float,
    flushed_on: str | None = None,
    notes: str = "",
) -> Row:
    flushed_by = validate_text(flushed_by, "flushed_by", max_len=100)
    duration = validate_float(
        duration_minutes, "duration_minutes", minimum=0.1, maximum=240
    )
    day = date_or_today(flushed_on, "flushed_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        outlet = _outlet_row(store, outlet_code)
        if outlet["status"] == "decommissioned":
            raise ConflictError(
                f"outlet {outlet['code']} is decommissioned",
                code="outlet_decommissioned",
            )
        if day < str(outlet["installed_on"]):
            raise ValidationError("flush predates the outlet", code="date_order")
        cursor = conn.execute(
            "INSERT INTO outlet_flushes (outlet_code, flushed_on,"
            " flushed_by, duration_minutes, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (outlet["code"], day, flushed_by, duration, notes, now_iso()),
        )
        flush_id = int(cursor.lastrowid or 0)
        if day > str(outlet["last_flushed_on"]):
            conn.execute(
                "UPDATE water_outlets SET last_flushed_on = ?,"
                " updated_at = ? WHERE code = ?",
                (day, now_iso(), outlet["code"]),
            )
        # A flush closes an open flush action for this outlet.
        conn.execute(
            "UPDATE hygiene_actions SET status = 'completed',"
            " completed_on = ?, completed_by = ?,"
            " evidence = 'flush recorded', updated_at = ?"
            " WHERE outlet_code = ? AND kind = 'flush'"
            " AND status = 'open' AND opened_on <= ?",
            (day, flushed_by, now_iso(), outlet["code"], day),
        )
        store.audit(
            conn,
            actor,
            "outlet_flushed",
            "water_outlet",
            str(outlet["code"]),
            f"flushed {duration:g} min by {flushed_by}",
        )
    row = store.one("SELECT * FROM outlet_flushes WHERE id = ?", (flush_id,))
    return dict(row) if row else {}


def record_temp_check(
    store: Store,
    actor: str,
    outlet_code: str,
    *,
    checked_by: str,
    temp_c: float,
    seconds_to_temp: int = 0,
    checked_on: str | None = None,
    notes: str = "",
) -> Row:
    checked_by = validate_text(checked_by, "checked_by", max_len=100)
    temp = validate_float(temp_c, "temp_c", minimum=-10, maximum=100)
    seconds = validate_int(seconds_to_temp, "seconds_to_temp", minimum=0, maximum=3600)
    day = date_or_today(checked_on, "checked_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        outlet = _outlet_row(store, outlet_code)
        if outlet["status"] == "decommissioned":
            raise ConflictError(
                f"outlet {outlet['code']} is decommissioned",
                code="outlet_decommissioned",
            )
        verdict = temperature_verdict(str(outlet["supply"]), temp, seconds)
        cursor = conn.execute(
            "INSERT INTO outlet_temp_checks (outlet_code, checked_on,"
            " checked_by, temp_c, seconds_to_temp, verdict, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (outlet["code"], day, checked_by, temp, seconds, verdict, notes, now_iso()),
        )
        check_id = int(cursor.lastrowid or 0)
        action_id = None
        if verdict == "fail":
            action_id = _open_action(
                store,
                conn,
                actor,
                outlet_code=str(outlet["code"]),
                kind="investigate",
                severity="high",
                reason=f"{outlet['supply']} temperature {temp:g} C"
                f" after {seconds}s is outside its band",
                day=day,
            )
        store.audit(
            conn,
            actor,
            "outlet_temp_check",
            "water_outlet",
            str(outlet["code"]),
            f"{temp:g} C in {seconds}s: {verdict}",
        )
    row = store.one("SELECT * FROM outlet_temp_checks WHERE id = ?", (check_id,))
    result = dict(row) if row else {}
    result["action_id"] = action_id
    return result


def record_sample(
    store: Store,
    actor: str,
    outlet_code: str,
    *,
    legionella_cfu: int,
    sampled_on: str | None = None,
    lab_reference: str = "",
    sampled_by: str = "",
    notes: str = "",
) -> Row:
    cfu = validate_int(legionella_cfu, "legionella_cfu", minimum=0, maximum=10_000_000)
    day = date_or_today(sampled_on, "sampled_on")
    lab_reference = optional_text(lab_reference, "lab_reference", max_len=100)
    sampled_by = optional_text(sampled_by, "sampled_by", max_len=100)
    notes = optional_text(notes, "notes")
    verdict = legionella_verdict(cfu)
    with store.mutate(actor) as conn:
        outlet = _outlet_row(store, outlet_code)
        if outlet["status"] == "decommissioned":
            raise ConflictError(
                f"outlet {outlet['code']} is decommissioned",
                code="outlet_decommissioned",
            )
        cursor = conn.execute(
            "INSERT INTO outlet_samples (outlet_code, sampled_on,"
            " sampled_by, lab_reference, legionella_cfu, verdict,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                outlet["code"],
                day,
                sampled_by,
                lab_reference,
                cfu,
                verdict,
                notes,
                now_iso(),
            ),
        )
        sample_id = int(cursor.lastrowid or 0)
        action_ids: list[int] = []
        if verdict == "monitor":
            action_ids.append(
                _open_action(
                    store,
                    conn,
                    actor,
                    outlet_code=str(outlet["code"]),
                    kind="resample",
                    severity="medium",
                    reason=f"Legionella {cfu} CFU/L is in the monitor"
                    " band; resample within two weeks",
                    day=day,
                )
            )
            action_ids.append(
                _open_action(
                    store,
                    conn,
                    actor,
                    outlet_code=str(outlet["code"]),
                    kind="investigate",
                    severity="medium",
                    reason=f"Legionella {cfu} CFU/L at {outlet['code']}",
                    day=day,
                )
            )
        elif verdict == "fail":
            severity = "critical" if cfu >= LEGIONELLA_SHUTDOWN_CFU else "high"
            action_ids.append(
                _open_action(
                    store,
                    conn,
                    actor,
                    outlet_code=str(outlet["code"]),
                    kind="disinfect",
                    severity=severity,
                    reason=f"Legionella {cfu} CFU/L at {outlet['code']}",
                    day=day,
                )
            )
            action_ids.append(
                _open_action(
                    store,
                    conn,
                    actor,
                    outlet_code=str(outlet["code"]),
                    kind="resample",
                    severity=severity,
                    reason="post-disinfection resample required",
                    day=day,
                )
            )
            if cfu >= LEGIONELLA_SHUTDOWN_CFU and outlet["status"] == "in-service":
                conn.execute(
                    "UPDATE water_outlets SET status = 'out-of-use',"
                    " status_since_on = ?, updated_at = ?"
                    " WHERE code = ?",
                    (day, now_iso(), outlet["code"]),
                )
        store.audit(
            conn,
            actor,
            "outlet_sample",
            "water_outlet",
            str(outlet["code"]),
            f"Legionella {cfu} CFU/L: {verdict}"
            + (f" (lab {lab_reference})" if lab_reference else ""),
        )
    row = store.one("SELECT * FROM outlet_samples WHERE id = ?", (sample_id,))
    result = dict(row) if row else {}
    result["action_ids"] = action_ids
    result["outlet_status"] = _outlet_row(store, outlet_code)["status"]
    return result


def list_actions(
    store: Store,
    *,
    outlet_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if outlet_code is not None:
        clauses.append("outlet_code = ?")
        params.append(validate_code(outlet_code, "outlet code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ACTION_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM hygiene_actions{where}"  # noqa: S608
        " ORDER BY due_on, id",
        tuple(params),
    )
    day = as_of or today_iso()
    result: list[Row] = []
    for row in rows:
        entry = dict(row)
        entry["days_overdue"] = (
            max(0, days_between(str(row["due_on"]), day))
            if row["status"] == "open"
            else 0
        )
        result.append(entry)
    return result


def complete_action(
    store: Store,
    actor: str,
    action_id: int,
    *,
    completed_by: str,
    evidence: str,
    completed_on: str | None = None,
    cost: str | int | None = None,
) -> Row:
    completed_by = validate_text(completed_by, "completed_by", max_len=100)
    evidence = validate_text(evidence, "evidence")
    day = date_or_today(completed_on, "completed_on")
    cost_cents = parse_money_cents(str(cost), "cost") if cost is not None else 0
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM hygiene_actions WHERE id = ?",
            (validate_int(action_id, "action_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"hygiene action {action_id} does not exist",
                code="action_not_found",
            )
        if row["status"] != "open":
            raise ConflictError(
                f"action {action_id} is {row['status']}",
                code="action_not_open",
            )
        if day < str(row["opened_on"]):
            raise ValidationError("completion predates the action", code="date_order")
        if row["kind"] in ("disinfect", "resample"):
            # Strictly after opening: the sample that opened the
            # action is not its own evidence.
            latest = conn.execute(
                "SELECT legionella_cfu, sampled_on FROM outlet_samples"
                " WHERE outlet_code = ? AND sampled_on > ?"
                " ORDER BY sampled_on DESC, id DESC LIMIT 1",
                (row["outlet_code"], row["opened_on"]),
            ).fetchone()
            if row["kind"] == "resample" and latest is None:
                raise ConflictError(
                    "a resample action closes on a sample taken after"
                    " it opened, not on assertion",
                    code="resample_evidence_required",
                )
            if row["kind"] == "disinfect" and (
                latest is None
                or int(latest["legionella_cfu"]) >= LEGIONELLA_MONITOR_CFU
            ):
                raise ConflictError(
                    "disinfection closes only on a later sample under"
                    f" {LEGIONELLA_MONITOR_CFU} CFU/L",
                    code="clearance_sample_required",
                )
        conn.execute(
            "UPDATE hygiene_actions SET status = 'completed',"
            " completed_on = ?, completed_by = ?, evidence = ?,"
            " cost_cents = ?, updated_at = ? WHERE id = ?",
            (day, completed_by, evidence, cost_cents, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "hygiene_action_completed",
            "water_outlet",
            str(row["outlet_code"]),
            f"{row['kind']} completed by {completed_by}:" f" {evidence}",
        )
    rows = list_actions(store)
    return next(r for r in rows if int(r["id"]) == action_id)


def cancel_action(store: Store, actor: str, action_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM hygiene_actions WHERE id = ?",
            (validate_int(action_id, "action_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"hygiene action {action_id} does not exist",
                code="action_not_found",
            )
        if row["status"] != "open":
            raise ConflictError(
                f"action {action_id} is {row['status']}",
                code="action_not_open",
            )
        if row["severity"] in ("high", "critical"):
            raise ConflictError(
                "a high or critical hygiene action cannot be"
                " cancelled; complete it or decommission the outlet",
                code="action_not_cancellable",
            )
        conn.execute(
            "UPDATE hygiene_actions SET status = 'cancelled',"
            " evidence = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), action_id),
        )
        store.audit(
            conn,
            actor,
            "hygiene_action_cancelled",
            "water_outlet",
            str(row["outlet_code"]),
            f"{row['kind']} cancelled: {reason}",
        )
    rows = list_actions(store)
    return next(r for r in rows if int(r["id"]) == action_id)


def record_risk_assessment(
    store: Store,
    actor: str,
    *,
    code: str,
    area: str,
    assessor: str,
    risk_rating: str,
    assessed_on: str | None = None,
    exhibit_code: str | None = None,
    findings: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "assessment code")
    area = validate_text(area, "area")
    assessor = validate_text(assessor, "assessor", max_len=100)
    risk_rating = validate_choice(risk_rating, RISK_RATINGS, "risk_rating")
    day = date_or_today(assessed_on, "assessed_on")
    findings = optional_text(findings, "findings")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = None
        if exhibit_code:
            exhibit = validate_code(exhibit_code, "exhibit code")
            if not conn.execute(
                "SELECT code FROM exhibits WHERE code = ?", (exhibit,)
            ).fetchone():
                raise NotFoundError(
                    f"exhibit {exhibit} does not exist",
                    code="exhibit_not_found",
                )
        if conn.execute(
            "SELECT code FROM hygiene_assessments WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"assessment {code} already exists",
                code="assessment_exists",
            )
        conn.execute(
            "UPDATE hygiene_assessments SET status = 'superseded',"
            " updated_at = ? WHERE area = ? AND status = 'current'",
            (now_iso(), area),
        )
        next_review = add_months(day, REVIEW_MONTHS[risk_rating])
        conn.execute(
            "INSERT INTO hygiene_assessments (code, area, exhibit_code,"
            " assessor, risk_rating, assessed_on, next_review_on,"
            " status, findings, notes, created_at, updated_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?, ?)",
            (
                code,
                area,
                exhibit,
                assessor,
                risk_rating,
                day,
                next_review,
                findings,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "hygiene_assessment",
            "hygiene_area",
            area,
            f"{risk_rating} risk assessed by {assessor};" f" review by {next_review}",
        )
    row = store.one("SELECT * FROM hygiene_assessments WHERE code = ?", (code,))
    return dict(row) if row else {}


def list_assessments(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM hygiene_assessments WHERE status = ?"
            " ORDER BY next_review_on, code",
            (validate_choice(status, ("current", "superseded"), "status"),),
        )
    else:
        rows = store.all(
            "SELECT * FROM hygiene_assessments" " ORDER BY next_review_on, code"
        )
    day = as_of or today_iso()
    result: list[Row] = []
    for row in rows:
        entry = dict(row)
        entry["review_overdue"] = (
            row["status"] == "current" and str(row["next_review_on"]) < day
        )
        result.append(entry)
    return result


def hygiene_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    outlets = list_outlets(store, as_of=day)
    actions = list_actions(store, status="open", as_of=day)
    return {
        "as_of": day,
        "flush_overdue": [o for o in outlets if o["flush_overdue"]],
        "temp_check_overdue": [o for o in outlets if o["temp_check_overdue"]],
        "sample_overdue": [o for o in outlets if o["sample_overdue"]],
        "stagnant_out_of_use": [o for o in outlets if o["stagnant"]],
        "actions_overdue": [a for a in actions if int(a["days_overdue"]) > 0],
        "actions_open": actions,
        "assessments_review_due": [
            a
            for a in list_assessments(store, status="current", as_of=day)
            if a["review_overdue"]
        ],
    }


def hygiene_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    outlets = list_outlets(store, as_of=day)
    in_service = [o for o in outlets if o["status"] == "in-service"]
    temp = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(verdict = 'pass'), 0) AS passed"
        " FROM outlet_temp_checks"
    )
    samples = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(verdict = 'pass'), 0) AS passed,"
        " COALESCE(SUM(verdict = 'monitor'), 0) AS monitor,"
        " COALESCE(SUM(verdict = 'fail'), 0) AS failed"
        " FROM outlet_samples"
    )
    costs = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total"
        " FROM hygiene_actions WHERE status = 'completed'"
    )
    due = hygiene_due(store, as_of=day)
    return {
        "as_of": day,
        "outlets_in_service": len(in_service),
        "outlets_out_of_use": len([o for o in outlets if o["status"] == "out-of-use"]),
        "sentinel_outlets": len([o for o in outlets if o["sentinel"]]),
        "flush_compliance_percent": percent(
            len([o for o in in_service if not o["flush_overdue"]]),
            len(in_service),
        ),
        "temp_checks_total": int(temp["total"]) if temp else 0,
        "temp_pass_percent": percent(
            int(temp["passed"]) if temp else 0,
            int(temp["total"]) if temp else 0,
        ),
        "samples_total": int(samples["total"]) if samples else 0,
        "samples_monitor": int(samples["monitor"]) if samples else 0,
        "samples_failed": int(samples["failed"]) if samples else 0,
        "actions_open": len(due["actions_open"]),
        "actions_overdue": len(due["actions_overdue"]),
        "action_cost_cents_total": int(costs["total"]) if costs else 0,
        "assessments_review_due": len(due["assessments_review_due"]),
    }
