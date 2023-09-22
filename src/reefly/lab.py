"""Veterinary laboratory diagnostics: orders, samples, results.

The health module records checks and treatment courses; this module
is the laboratory behind them. A vet or keeper opens an order against
a specimen, samples are collected against individual analytes, and
every sample walks a chain of custody -- collected, received,
in analysis, then reported or rejected -- with a custody event at
each hand-off naming the keeper and the place.

Rules that make it more than a register:

* Analytes declare the sample kind they accept (blood, tissue, swab,
  faecal, water) and a turnaround target. Reference ranges are per
  analyte and species, optionally narrowed to a life stage, with
  critical limits outside the normal band.
* A result is flagged against the specimen's species range (the
  life-stage range wins over the any-stage range): low, normal, high,
  critical-low, critical-high, or no-range when the laboratory has
  published no range for that species yet.
* A critical result must be acknowledged by an active keeper other
  than the reporter; until then it sits on the due list.
* A rejected sample needs a reason and can be recollected exactly
  once, the new sample linked back to the rejected one. An order
  completes itself when every sample is terminal and at least one
  was reported; an order whose samples all rejected stays open
  awaiting recollection. Cancelling an order cancels its pending
  samples but is refused once anything is in analysis or reported.
* Deceased specimens may only be ordered for necropsy work, and
  necropsy orders may only name deceased specimens.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

SAMPLE_KINDS = ("blood", "tissue", "swab", "faecal", "water", "urine")
ORDER_KINDS = ("diagnostic", "screening", "necropsy")
PRIORITIES = ("routine", "urgent", "stat")
# Days from ordering to the due date, by priority.
PRIORITY_DUE_DAYS = {"routine": 7, "urgent": 2, "stat": 0}
SAMPLE_STATUSES = (
    "collected",
    "received",
    "in_analysis",
    "reported",
    "rejected",
    "cancelled",
)
TERMINAL_STATUSES = ("reported", "rejected", "cancelled")
FLAGS = (
    "low",
    "normal",
    "high",
    "critical-low",
    "critical-high",
    "no-range",
)
CRITICAL_FLAGS = ("critical-low", "critical-high")
LIFE_STAGES = ("any", "egg", "larva", "juvenile", "subadult", "adult", "senior")
# A collected sample that has not reached the lab in this many days
# is chased on the due list.
CUSTODY_STALE_DAYS = 2


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _custody(
    conn: sqlite3.Connection,
    sample_code: str,
    event: str,
    keeper_code: str,
    on: str,
    location: str,
    notes: str,
) -> None:
    conn.execute(
        "INSERT INTO lab_custody_events (sample_code, event, keeper_code,"
        " event_on, location, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sample_code, event, keeper_code, on, location, notes, now_iso()),
    )


# -- analytes and reference ranges ---------------------------------------------


def _analyte_row(store: Store, code: str) -> Row:
    code = validate_code(code, "analyte code")
    row = store.one("SELECT * FROM lab_analytes WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"lab analyte {code} does not exist", code="analyte_not_found"
        )
    return row


def _enrich_analyte(store: Store, analyte: Row) -> Row:
    totals = require_row(
        store.one(
            "SELECT"
            " (SELECT COUNT(*) FROM lab_reference_ranges"
            "   WHERE analyte_code = ?) AS ranges,"
            " (SELECT COUNT(*) FROM lab_samples"
            "   WHERE analyte_code = ?"
            "     AND status IN ('collected', 'received',"
            "                    'in_analysis')) AS open_samples,"
            " (SELECT COUNT(*) FROM lab_results r"
            "   JOIN lab_samples s ON s.code = r.sample_code"
            "   WHERE s.analyte_code = ?) AS results",
            (analyte["code"], analyte["code"], analyte["code"]),
        ),
        "analyte totals",
    )
    analyte["reference_ranges"] = int(totals["ranges"] or 0)
    analyte["open_samples"] = int(totals["open_samples"] or 0)
    analyte["results"] = int(totals["results"] or 0)
    return analyte


def create_analyte(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    unit: str,
    sample_kind: str,
    method: str = "",
    turnaround_days: int = 3,
    notes: str = "",
) -> Row:
    code = validate_code(code, "analyte code")
    name = validate_text(name, "name")
    unit = validate_text(unit, "unit", max_len=40)
    sample_kind = validate_choice(sample_kind, SAMPLE_KINDS, "sample_kind")
    method = optional_text(method, "method", max_len=200)
    turnaround_days = validate_int(
        turnaround_days, "turnaround_days", minimum=0, maximum=90
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM lab_analytes WHERE code = ?", (code,)):
        raise ConflictError(f"lab analyte {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lab_analytes (code, name, unit, sample_kind,"
            " method, turnaround_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                unit,
                sample_kind,
                method,
                turnaround_days,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "lab.analyte_create", "lab_analyte", code, sample_kind)
    return get_analyte(store, code)


def get_analyte(store: Store, code: str) -> Row:
    return _enrich_analyte(store, _analyte_row(store, code))


def list_analytes(
    store: Store,
    *,
    sample_kind: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if sample_kind is not None:
        clauses.append("sample_kind = ?")
        params.append(validate_choice(sample_kind, SAMPLE_KINDS, "sample_kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM lab_analytes"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sample_kind, code"
    return [_enrich_analyte(store, row) for row in store.all(sql, tuple(params))]


def retire_analyte(store: Store, actor: str, code: str, *, reason: str) -> Row:
    analyte = _analyte_row(store, code)
    if analyte["status"] == "retired":
        raise ConflictError(
            f"lab analyte {analyte['code']} is already retired",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    open_samples = int(
        store.scalar(
            "SELECT COUNT(*) FROM lab_samples WHERE analyte_code = ?"
            " AND status IN ('collected', 'received', 'in_analysis')",
            (analyte["code"],),
        )
        or 0
    )
    if open_samples:
        raise ConflictError(
            f"{open_samples} sample(s) for {analyte['code']} are still"
            " in the laboratory; report or reject them before retiring"
            " the analyte",
            code="samples_open",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE lab_analytes SET status = 'retired', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), analyte["code"]),
        )
        store.audit(
            conn,
            actor,
            "lab.analyte_retire",
            "lab_analyte",
            str(analyte["code"]),
            reason,
        )
    return get_analyte(store, str(analyte["code"]))


def set_reference_range(
    store: Store,
    actor: str,
    *,
    analyte_code: str,
    species_code: str,
    low: float,
    high: float,
    critical_low: float | None = None,
    critical_high: float | None = None,
    life_stage: str = "any",
    notes: str = "",
) -> Row:
    analyte = _analyte_row(store, analyte_code)
    if analyte["status"] != "active":
        raise ConflictError(
            f"lab analyte {analyte['code']} is retired; ranges cannot"
            " be published for it",
            code="analyte_retired",
        )
    species_code = validate_code(species_code, "species code")
    if not store.one("SELECT code FROM species WHERE code = ?", (species_code,)):
        raise NotFoundError(
            f"species {species_code} does not exist", code="species_not_found"
        )
    life_stage = validate_choice(life_stage, LIFE_STAGES, "life_stage")
    low = validate_float(low, "low")
    high = validate_float(high, "high")
    if low >= high:
        raise ValidationError(
            f"reference range is empty or reversed: {low}..{high}",
            code="invalid_range",
        )
    if critical_low is not None:
        critical_low = validate_float(critical_low, "critical_low")
        if critical_low >= low:
            raise ValidationError(
                f"critical_low {critical_low} must sit below the"
                f" reference low {low}",
                code="invalid_range",
            )
    if critical_high is not None:
        critical_high = validate_float(critical_high, "critical_high")
        if critical_high <= high:
            raise ValidationError(
                f"critical_high {critical_high} must sit above the"
                f" reference high {high}",
                code="invalid_range",
            )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lab_reference_ranges (analyte_code, species_code,"
            " life_stage, low_value, high_value, critical_low,"
            " critical_high, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(analyte_code, species_code, life_stage)"
            " DO UPDATE SET low_value = excluded.low_value,"
            " high_value = excluded.high_value,"
            " critical_low = excluded.critical_low,"
            " critical_high = excluded.critical_high,"
            " notes = excluded.notes, updated_at = excluded.updated_at",
            (
                analyte["code"],
                species_code,
                life_stage,
                low,
                high,
                critical_low,
                critical_high,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "lab.range_set",
            "lab_analyte",
            str(analyte["code"]),
            f"{species_code}/{life_stage} {low}..{high} {analyte['unit']}",
        )
    return require_row(
        store.one(
            "SELECT * FROM lab_reference_ranges WHERE analyte_code = ?"
            " AND species_code = ? AND life_stage = ?",
            (analyte["code"], species_code, life_stage),
        ),
        "reference range",
    )


def list_reference_ranges(
    store: Store,
    *,
    analyte_code: str | None = None,
    species_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if analyte_code is not None:
        clauses.append("analyte_code = ?")
        params.append(validate_code(analyte_code, "analyte code"))
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(validate_code(species_code, "species code"))
    sql = "SELECT * FROM lab_reference_ranges"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY analyte_code, species_code, life_stage"
    return store.all(sql, tuple(params))


def _range_for(
    store: Store, analyte_code: str, species_code: str, life_stage: str
) -> Row | None:
    """The range a result is judged by: life-stage specific wins."""
    row = store.one(
        "SELECT * FROM lab_reference_ranges WHERE analyte_code = ?"
        " AND species_code = ? AND life_stage = ?",
        (analyte_code, species_code, life_stage),
    )
    if row is None and life_stage != "any":
        row = store.one(
            "SELECT * FROM lab_reference_ranges WHERE analyte_code = ?"
            " AND species_code = ? AND life_stage = 'any'",
            (analyte_code, species_code),
        )
    return row


def flag_value(value: float, reference: Row | None) -> str:
    """Classify a result value against its reference range."""
    if reference is None:
        return "no-range"
    critical_low = reference["critical_low"]
    critical_high = reference["critical_high"]
    if critical_low is not None and value <= float(critical_low):
        return "critical-low"
    if critical_high is not None and value >= float(critical_high):
        return "critical-high"
    if value < float(reference["low_value"]):
        return "low"
    if value > float(reference["high_value"]):
        return "high"
    return "normal"


# -- orders ---------------------------------------------------------------------


def _order_row(store: Store, code: str) -> Row:
    code = validate_code(code, "order code")
    row = store.one(
        "SELECT o.*, sp.species_code, sp.life_stage,"
        " sp.status AS specimen_status"
        " FROM lab_orders o JOIN specimens sp ON sp.code = o.specimen_code"
        " WHERE o.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"lab order {code} does not exist", code="order_not_found")
    return row


def _enrich_order(store: Store, order: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS samples,"
            " SUM(CASE WHEN status = 'reported' THEN 1 ELSE 0 END)"
            "   AS reported,"
            " SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END)"
            "   AS rejected,"
            " SUM(CASE WHEN status IN ('collected', 'received',"
            "   'in_analysis') THEN 1 ELSE 0 END) AS pending"
            " FROM lab_samples WHERE order_code = ?",
            (order["code"],),
        ),
        "order totals",
    )
    order["samples"] = int(totals["samples"] or 0)
    order["reported"] = int(totals["reported"] or 0)
    order["rejected"] = int(totals["rejected"] or 0)
    order["pending"] = int(totals["pending"] or 0)
    order["overdue"] = bool(order["status"] == "open" and str(order["due_on"]) < as_of)
    return order


def create_order(
    store: Store,
    actor: str,
    *,
    code: str,
    specimen_code: str,
    requested_by: str,
    reason: str,
    kind: str = "diagnostic",
    priority: str = "routine",
    ordered_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "order code")
    reason = validate_text(reason, "reason", max_len=300)
    kind = validate_choice(kind, ORDER_KINDS, "kind")
    priority = validate_choice(priority, PRIORITIES, "priority")
    ordered = date_or_today(ordered_on, "ordered_on")
    notes = optional_text(notes, "notes")
    specimen = specimens.get_specimen(store, specimen_code)
    keeper = _require_active_keeper(store, requested_by, "request lab work")
    if specimen["status"] == "deceased" and kind != "necropsy":
        raise ConflictError(
            f"specimen {specimen['code']} is deceased; only necropsy"
            " orders may name it",
            code="specimen_deceased",
        )
    if kind == "necropsy" and specimen["status"] != "deceased":
        raise ConflictError(
            f"necropsy order names specimen {specimen['code']} which"
            f" is {specimen['status']}, not deceased",
            code="necropsy_requires_deceased",
        )
    if specimen["status"] in ("transferred-out", "released"):
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['status']} and"
            " cannot be sampled",
            code="specimen_gone",
        )
    if store.one("SELECT code FROM lab_orders WHERE code = ?", (code,)):
        raise ConflictError(f"lab order {code} already exists", code="already_exists")
    due_on = add_days(ordered, PRIORITY_DUE_DAYS[priority])
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lab_orders (code, specimen_code, requested_by,"
            " kind, priority, reason, ordered_on, due_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                specimen["code"],
                keeper["code"],
                kind,
                priority,
                reason,
                ordered,
                due_on,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "lab.order_create",
            "lab_order",
            code,
            f"{kind}/{priority} for {specimen['code']}: {reason}",
        )
    return get_order(store, code, as_of=ordered)


def get_order(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    order = _enrich_order(store, _order_row(store, code), day)
    order["sample_rows"] = list_samples(store, order_code=str(order["code"]))
    return order


def list_orders(
    store: Store,
    *,
    specimen_code: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if specimen_code is not None:
        clauses.append("o.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if status is not None:
        clauses.append("o.status = ?")
        params.append(
            validate_choice(status, ("open", "completed", "cancelled"), "status")
        )
    if priority is not None:
        clauses.append("o.priority = ?")
        params.append(validate_choice(priority, PRIORITIES, "priority"))
    sql = (
        "SELECT o.*, sp.species_code, sp.life_stage,"
        " sp.status AS specimen_status"
        " FROM lab_orders o JOIN specimens sp ON sp.code = o.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY o.due_on, o.code"
    return [_enrich_order(store, row, day) for row in store.all(sql, tuple(params))]


def cancel_order(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    cancelled_on: str | None = None,
) -> Row:
    order = _order_row(store, code)
    if order["status"] != "open":
        raise ConflictError(
            f"lab order {order['code']} is {order['status']} and cannot"
            " be cancelled",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(cancelled_on, "cancelled_on")
    require_not_before(day, str(order["ordered_on"]), "cancelled_on", "ordered_on")
    busy = int(
        store.scalar(
            "SELECT COUNT(*) FROM lab_samples WHERE order_code = ?"
            " AND status IN ('in_analysis', 'reported')",
            (order["code"],),
        )
        or 0
    )
    if busy:
        raise ConflictError(
            f"{busy} sample(s) on {order['code']} are in analysis or"
            " reported; the order cannot be cancelled under them",
            code="samples_in_progress",
        )
    pending = store.all(
        "SELECT code, collected_by FROM lab_samples WHERE order_code = ?"
        " AND status IN ('collected', 'received')",
        (order["code"],),
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE lab_samples SET status = 'cancelled', updated_at = ?"
            " WHERE order_code = ?"
            " AND status IN ('collected', 'received')",
            (now_iso(), order["code"]),
        )
        for sample in pending:
            _custody(
                conn,
                str(sample["code"]),
                "cancelled",
                str(sample["collected_by"]),
                day,
                "",
                f"order cancelled: {reason}",
            )
        conn.execute(
            "UPDATE lab_orders SET status = 'cancelled',"
            " cancelled_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), order["code"]),
        )
        store.audit(
            conn, actor, "lab.order_cancel", "lab_order", str(order["code"]), reason
        )
    return get_order(store, str(order["code"]), as_of=day)


def _maybe_complete_order(
    conn: sqlite3.Connection, store: Store, order_code: str
) -> None:
    """Complete an order whose samples are all terminal, one reported."""
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS samples,"
            " SUM(CASE WHEN status = 'reported' THEN 1 ELSE 0 END)"
            "   AS reported,"
            " SUM(CASE WHEN status IN ('collected', 'received',"
            "   'in_analysis') THEN 1 ELSE 0 END) AS pending,"
            " MAX(reported_on) AS last_reported"
            " FROM lab_samples WHERE order_code = ?",
            (order_code,),
        ),
        "order completion totals",
    )
    if (
        int(totals["samples"] or 0) > 0
        and int(totals["pending"] or 0) == 0
        and int(totals["reported"] or 0) > 0
    ):
        conn.execute(
            "UPDATE lab_orders SET status = 'completed',"
            " completed_on = ?, updated_at = ?"
            " WHERE code = ? AND status = 'open'",
            (totals["last_reported"], now_iso(), order_code),
        )


# -- samples and custody ---------------------------------------------------------


def _sample_row(store: Store, code: str) -> Row:
    code = validate_code(code, "sample code")
    row = store.one(
        "SELECT s.*, o.specimen_code, o.priority, o.due_on AS order_due_on,"
        " sp.species_code, sp.life_stage, a.unit, a.turnaround_days"
        " FROM lab_samples s"
        " JOIN lab_orders o ON o.code = s.order_code"
        " JOIN specimens sp ON sp.code = o.specimen_code"
        " JOIN lab_analytes a ON a.code = s.analyte_code"
        " WHERE s.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"lab sample {code} does not exist", code="sample_not_found"
        )
    return row


def _enrich_sample(store: Store, sample: Row) -> Row:
    sample["has_reference_range"] = (
        _range_for(
            store,
            str(sample["analyte_code"]),
            str(sample["species_code"]),
            str(sample["life_stage"]),
        )
        is not None
    )
    sample["recollected_as"] = store.scalar(
        "SELECT code FROM lab_samples WHERE recollect_of = ?",
        (sample["code"],),
    )
    result = store.one(
        "SELECT * FROM lab_results WHERE sample_code = ?", (sample["code"],)
    )
    sample["result_flag"] = result["flag"] if result else None
    sample["result_value"] = result["value"] if result else None
    return sample


def add_sample(
    store: Store,
    actor: str,
    order_code: str,
    *,
    code: str,
    analyte_code: str,
    collected_by: str,
    collected_on: str | None = None,
    volume_ml: float | None = None,
    location: str = "",
    notes: str = "",
) -> Row:
    order = _order_row(store, order_code)
    if order["status"] != "open":
        raise ConflictError(
            f"lab order {order['code']} is {order['status']}; samples"
            " cannot be added",
            code="order_not_open",
        )
    code = validate_code(code, "sample code")
    analyte = _analyte_row(store, analyte_code)
    if analyte["status"] != "active":
        raise ConflictError(
            f"lab analyte {analyte['code']} is retired", code="analyte_retired"
        )
    keeper = _require_active_keeper(store, collected_by, "collect samples")
    collected = date_or_today(collected_on, "collected_on")
    require_not_before(
        collected, str(order["ordered_on"]), "collected_on", "ordered_on"
    )
    if volume_ml is not None:
        volume_ml = validate_float(volume_ml, "volume_ml", minimum=0.01, maximum=5000)
    location = optional_text(location, "location", max_len=200)
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM lab_samples WHERE code = ?", (code,)):
        raise ConflictError(f"lab sample {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lab_samples (code, order_code, analyte_code,"
            " sample_kind, collected_by, collected_on, volume_ml, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                order["code"],
                analyte["code"],
                analyte["sample_kind"],
                keeper["code"],
                collected,
                volume_ml,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        _custody(conn, code, "collected", str(keeper["code"]), collected, location, "")
        store.audit(
            conn,
            actor,
            "lab.sample_collect",
            "lab_sample",
            code,
            f"{analyte['code']} for {order['code']}",
        )
    return get_sample(store, code)


def get_sample(store: Store, code: str) -> Row:
    sample = _enrich_sample(store, _sample_row(store, code))
    sample["custody"] = store.all(
        "SELECT * FROM lab_custody_events WHERE sample_code = ?"
        " ORDER BY event_on, id",
        (sample["code"],),
    )
    return sample


def list_samples(
    store: Store,
    *,
    order_code: str | None = None,
    analyte_code: str | None = None,
    status: str | None = None,
    specimen_code: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if order_code is not None:
        clauses.append("s.order_code = ?")
        params.append(validate_code(order_code, "order code"))
    if analyte_code is not None:
        clauses.append("s.analyte_code = ?")
        params.append(validate_code(analyte_code, "analyte code"))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SAMPLE_STATUSES, "status"))
    if specimen_code is not None:
        clauses.append("o.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    sql = (
        "SELECT s.*, o.specimen_code, o.priority, o.due_on AS order_due_on,"
        " sp.species_code, sp.life_stage, a.unit, a.turnaround_days"
        " FROM lab_samples s"
        " JOIN lab_orders o ON o.code = s.order_code"
        " JOIN specimens sp ON sp.code = o.specimen_code"
        " JOIN lab_analytes a ON a.code = s.analyte_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.collected_on DESC, s.code LIMIT ?"
    params.append(limit)
    return [_enrich_sample(store, row) for row in store.all(sql, tuple(params))]


def _transition_sample(
    store: Store,
    actor: str,
    code: str,
    *,
    from_status: str,
    keeper_code: str,
    on: str | None,
    location: str,
    action: str,
    event: str,
    date_column: str,
    keeper_column: str,
    floor_column: str,
) -> Row:
    sample = _sample_row(store, code)
    if sample["status"] != from_status:
        raise ConflictError(
            f"lab sample {sample['code']} is {sample['status']}; only a"
            f" {from_status} sample can move to {event}",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "handle lab samples")
    day = date_or_today(on, "on")
    require_not_before(day, str(sample[floor_column]), "on", floor_column)
    location = optional_text(location, "location", max_len=200)
    new_status = {"received": "received", "analysis-started": "in_analysis"}[event]
    with store.mutate(actor) as conn:
        conn.execute(
            f"UPDATE lab_samples SET status = ?, {date_column} = ?,"  # noqa: S608
            f" {keeper_column} = ?, updated_at = ? WHERE code = ?",
            (new_status, day, keeper["code"], now_iso(), sample["code"]),
        )
        _custody(
            conn, str(sample["code"]), event, str(keeper["code"]), day, location, ""
        )
        store.audit(
            conn, actor, action, "lab_sample", str(sample["code"]), f"{event} {day}"
        )
    return get_sample(store, str(sample["code"]))


def receive_sample(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
    location: str = "laboratory",
) -> Row:
    return _transition_sample(
        store,
        actor,
        code,
        from_status="collected",
        keeper_code=keeper_code,
        on=on,
        location=location,
        action="lab.sample_receive",
        event="received",
        date_column="received_on",
        keeper_column="received_by",
        floor_column="collected_on",
    )


def start_analysis(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
    location: str = "laboratory",
) -> Row:
    return _transition_sample(
        store,
        actor,
        code,
        from_status="received",
        keeper_code=keeper_code,
        on=on,
        location=location,
        action="lab.sample_analysis",
        event="analysis-started",
        date_column="analysis_started_on",
        keeper_column="analysis_by",
        floor_column="received_on",
    )


def reject_sample(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    reason: str,
    on: str | None = None,
) -> Row:
    sample = _sample_row(store, code)
    if sample["status"] not in ("collected", "received", "in_analysis"):
        raise ConflictError(
            f"lab sample {sample['code']} is {sample['status']} and"
            " cannot be rejected",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "reject lab samples")
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    require_not_before(day, str(sample["collected_on"]), "on", "collected_on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE lab_samples SET status = 'rejected',"
            " rejected_on = ?, rejected_by = ?, rejection_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (day, keeper["code"], reason, now_iso(), sample["code"]),
        )
        _custody(
            conn, str(sample["code"]), "rejected", str(keeper["code"]), day, "", reason
        )
        store.audit(
            conn, actor, "lab.sample_reject", "lab_sample", str(sample["code"]), reason
        )
        _maybe_complete_order(conn, store, str(sample["order_code"]))
    return get_sample(store, str(sample["code"]))


def recollect_sample(
    store: Store,
    actor: str,
    code: str,
    *,
    new_code: str,
    collected_by: str,
    collected_on: str | None = None,
    volume_ml: float | None = None,
    location: str = "",
    notes: str = "",
) -> Row:
    sample = _sample_row(store, code)
    if sample["status"] != "rejected":
        raise ConflictError(
            f"lab sample {sample['code']} is {sample['status']}; only a"
            " rejected sample can be recollected",
            code="invalid_transition",
        )
    order = _order_row(store, str(sample["order_code"]))
    if order["status"] != "open":
        raise ConflictError(
            f"lab order {order['code']} is {order['status']}; the"
            " sample cannot be recollected under it",
            code="order_not_open",
        )
    existing = store.scalar(
        "SELECT code FROM lab_samples WHERE recollect_of = ?", (sample["code"],)
    )
    if existing:
        raise ConflictError(
            f"lab sample {sample['code']} was already recollected as" f" {existing}",
            code="already_recollected",
        )
    new_code = validate_code(new_code, "sample code")
    keeper = _require_active_keeper(store, collected_by, "collect samples")
    collected = date_or_today(collected_on, "collected_on")
    require_not_before(
        collected, str(sample["rejected_on"]), "collected_on", "rejected_on"
    )
    if volume_ml is not None:
        volume_ml = validate_float(volume_ml, "volume_ml", minimum=0.01, maximum=5000)
    location = optional_text(location, "location", max_len=200)
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM lab_samples WHERE code = ?", (new_code,)):
        raise ConflictError(
            f"lab sample {new_code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO lab_samples (code, order_code, analyte_code,"
            " sample_kind, collected_by, collected_on, volume_ml,"
            " recollect_of, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_code,
                sample["order_code"],
                sample["analyte_code"],
                sample["sample_kind"],
                keeper["code"],
                collected,
                volume_ml,
                sample["code"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        _custody(
            conn,
            new_code,
            "collected",
            str(keeper["code"]),
            collected,
            location,
            f"recollection of {sample['code']}",
        )
        store.audit(
            conn,
            actor,
            "lab.sample_recollect",
            "lab_sample",
            new_code,
            f"recollects {sample['code']}",
        )
    return get_sample(store, new_code)


# -- results ---------------------------------------------------------------------


def report_result(
    store: Store,
    actor: str,
    sample_code: str,
    *,
    value: float,
    reported_by: str,
    reported_on: str | None = None,
    notes: str = "",
) -> Row:
    sample = _sample_row(store, sample_code)
    if sample["status"] != "in_analysis":
        raise ConflictError(
            f"lab sample {sample['code']} is {sample['status']}; a"
            " result can only be reported from analysis",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, reported_by, "report lab results")
    value = validate_float(value, "value")
    day = date_or_today(reported_on, "reported_on")
    require_not_before(
        day, str(sample["analysis_started_on"]), "reported_on", "analysis_started_on"
    )
    notes = optional_text(notes, "notes")
    reference = _range_for(
        store,
        str(sample["analyte_code"]),
        str(sample["species_code"]),
        str(sample["life_stage"]),
    )
    flag = flag_value(value, reference)
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO lab_results (sample_code, value, flag,"
            " reference_low, reference_high, reported_by, reported_on,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sample["code"],
                value,
                flag,
                reference["low_value"] if reference else None,
                reference["high_value"] if reference else None,
                keeper["code"],
                day,
                notes,
                now_iso(),
            ),
        )
        result_id = int(require_row(cursor.lastrowid, "result id"))
        conn.execute(
            "UPDATE lab_samples SET status = 'reported',"
            " reported_on = ?, updated_at = ? WHERE code = ?",
            (day, now_iso(), sample["code"]),
        )
        _custody(
            conn,
            str(sample["code"]),
            "reported",
            str(keeper["code"]),
            day,
            "laboratory",
            f"{value} {sample['unit']} ({flag})",
        )
        store.audit(
            conn,
            actor,
            "lab.result_report",
            "lab_sample",
            str(sample["code"]),
            f"{sample['analyte_code']} {value} {sample['unit']} {flag}",
        )
        _maybe_complete_order(conn, store, str(sample["order_code"]))
    return get_result(store, result_id)


def _result_row(store: Store, result_id: int) -> Row:
    result_id = validate_int(result_id, "result id", minimum=1)
    row = store.one(
        "SELECT r.*, s.analyte_code, s.order_code, o.specimen_code,"
        " sp.species_code, a.unit"
        " FROM lab_results r"
        " JOIN lab_samples s ON s.code = r.sample_code"
        " JOIN lab_orders o ON o.code = s.order_code"
        " JOIN specimens sp ON sp.code = o.specimen_code"
        " JOIN lab_analytes a ON a.code = s.analyte_code"
        " WHERE r.id = ?",
        (result_id,),
    )
    if row is None:
        raise NotFoundError(
            f"lab result {result_id} does not exist", code="result_not_found"
        )
    return row


def get_result(store: Store, result_id: int) -> Row:
    result = _result_row(store, result_id)
    result["critical"] = result["flag"] in CRITICAL_FLAGS
    result["acknowledged"] = result["acknowledged_by"] is not None
    return result


def list_results(
    store: Store,
    *,
    specimen_code: str | None = None,
    analyte_code: str | None = None,
    flag: str | None = None,
    unacknowledged_critical: bool = False,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if specimen_code is not None:
        clauses.append("o.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if analyte_code is not None:
        clauses.append("s.analyte_code = ?")
        params.append(validate_code(analyte_code, "analyte code"))
    if flag is not None:
        clauses.append("r.flag = ?")
        params.append(validate_choice(flag, FLAGS, "flag"))
    if unacknowledged_critical:
        clauses.append(
            "r.flag IN ('critical-low', 'critical-high')"
            " AND r.acknowledged_by IS NULL"
        )
    sql = (
        "SELECT r.*, s.analyte_code, s.order_code, o.specimen_code,"
        " sp.species_code, a.unit"
        " FROM lab_results r"
        " JOIN lab_samples s ON s.code = r.sample_code"
        " JOIN lab_orders o ON o.code = s.order_code"
        " JOIN specimens sp ON sp.code = o.specimen_code"
        " JOIN lab_analytes a ON a.code = s.analyte_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY r.reported_on DESC, r.id DESC LIMIT ?"
    params.append(limit)
    results = store.all(sql, tuple(params))
    for result in results:
        result["critical"] = result["flag"] in CRITICAL_FLAGS
        result["acknowledged"] = result["acknowledged_by"] is not None
    return results


def acknowledge_result(
    store: Store,
    actor: str,
    result_id: int,
    *,
    keeper_code: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    result = _result_row(store, result_id)
    if result["flag"] not in CRITICAL_FLAGS:
        raise ConflictError(
            f"lab result {result['id']} is {result['flag']}; only a"
            " critical result needs acknowledgement",
            code="not_critical",
        )
    if result["acknowledged_by"] is not None:
        raise ConflictError(
            f"lab result {result['id']} was already acknowledged by"
            f" {result['acknowledged_by']}",
            code="already_acknowledged",
        )
    keeper = _require_active_keeper(store, keeper_code, "acknowledge lab results")
    if keeper["code"] == result["reported_by"]:
        raise ConflictError(
            "a critical result must be acknowledged by a keeper other"
            f" than its reporter {result['reported_by']}",
            code="acknowledger_is_reporter",
        )
    day = date_or_today(on, "on")
    require_not_before(day, str(result["reported_on"]), "on", "reported_on")
    notes = optional_text(notes, "notes", max_len=300)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE lab_results SET acknowledged_by = ?,"
            " acknowledged_on = ?, acknowledgement_notes = ?"
            " WHERE id = ?",
            (keeper["code"], day, notes, result["id"]),
        )
        store.audit(
            conn,
            actor,
            "lab.result_acknowledge",
            "lab_sample",
            str(result["sample_code"]),
            f"critical {result['analyte_code']} acknowledged",
        )
    return get_result(store, int(result["id"]))


# -- due list and report -----------------------------------------------------------


def due_lab(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for result in list_results(store, unacknowledged_critical=True, limit=1000):
        due.append(
            {
                "code": result["sample_code"],
                "kind": "critical-unacknowledged",
                "specimen_code": result["specimen_code"],
                "reason": (
                    f"{result['analyte_code']} {result['value']}"
                    f" {result['unit']} is {result['flag']} since"
                    f" {result['reported_on']} and nobody has"
                    " acknowledged it"
                ),
                "overdue": True,
            }
        )
    for order in list_orders(store, status="open", as_of=day):
        if order["overdue"]:
            due.append(
                {
                    "code": order["code"],
                    "kind": "order-overdue",
                    "specimen_code": order["specimen_code"],
                    "reason": (
                        f"{order['priority']} order was due"
                        f" {order['due_on']} with {order['pending']}"
                        " sample(s) pending"
                    ),
                    "overdue": True,
                }
            )
        elif order["samples"] == 0:
            due.append(
                {
                    "code": order["code"],
                    "kind": "order-no-sample",
                    "specimen_code": order["specimen_code"],
                    "reason": "open order has no sample collected yet",
                    "overdue": order["due_on"] <= day,
                }
            )
    for sample in list_samples(store, limit=1000):
        if sample["status"] == "collected":
            age = days_between(str(sample["collected_on"]), day)
            if age > CUSTODY_STALE_DAYS:
                due.append(
                    {
                        "code": sample["code"],
                        "kind": "custody-stale",
                        "specimen_code": sample["specimen_code"],
                        "reason": (
                            f"collected {sample['collected_on']} and"
                            " still not received by the laboratory"
                        ),
                        "overdue": True,
                    }
                )
        elif sample["status"] == "in_analysis":
            age = days_between(str(sample["analysis_started_on"]), day)
            if age > int(sample["turnaround_days"]):
                due.append(
                    {
                        "code": sample["code"],
                        "kind": "analysis-overdue",
                        "specimen_code": sample["specimen_code"],
                        "reason": (
                            f"in analysis since"
                            f" {sample['analysis_started_on']}, past the"
                            f" {sample['turnaround_days']}-day turnaround"
                            f" for {sample['analyte_code']}"
                        ),
                        "overdue": True,
                    }
                )
        elif sample["status"] == "rejected" and not sample["recollected_as"]:
            order = _order_row(store, str(sample["order_code"]))
            if order["status"] == "open":
                due.append(
                    {
                        "code": sample["code"],
                        "kind": "recollect-needed",
                        "specimen_code": sample["specimen_code"],
                        "reason": (
                            f"rejected {sample['rejected_on']}:"
                            f" {sample['rejection_reason']}; no"
                            " recollection taken"
                        ),
                        "overdue": False,
                    }
                )
        if (
            sample["status"] in ("collected", "received", "in_analysis")
            and not sample["has_reference_range"]
        ):
            due.append(
                {
                    "code": sample["code"],
                    "kind": "no-reference-range",
                    "specimen_code": sample["specimen_code"],
                    "reason": (
                        f"no {sample['analyte_code']} reference range"
                        f" published for {sample['species_code']}; the"
                        " result will flag no-range"
                    ),
                    "overdue": False,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def lab_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    orders = require_row(
        store.one(
            "SELECT COUNT(*) AS orders,"
            " SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_orders,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)"
            "   AS cancelled,"
            " SUM(CASE WHEN priority = 'stat' THEN 1 ELSE 0 END) AS stat"
            " FROM lab_orders WHERE ordered_on BETWEEN ? AND ?",
            (start, day),
        ),
        "lab order totals",
    )
    samples = require_row(
        store.one(
            "SELECT COUNT(*) AS samples,"
            " SUM(CASE WHEN status = 'reported' THEN 1 ELSE 0 END)"
            "   AS reported,"
            " SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END)"
            "   AS rejected,"
            " SUM(CASE WHEN recollect_of IS NOT NULL THEN 1 ELSE 0 END)"
            "   AS recollections,"
            " AVG(CASE WHEN status = 'reported'"
            "   THEN julianday(reported_on) - julianday(collected_on)"
            "   END) AS avg_turnaround"
            " FROM lab_samples WHERE collected_on BETWEEN ? AND ?",
            (start, day),
        ),
        "lab sample totals",
    )
    results = require_row(
        store.one(
            "SELECT COUNT(*) AS results,"
            " SUM(CASE WHEN flag IN ('critical-low', 'critical-high')"
            "   THEN 1 ELSE 0 END) AS critical,"
            " SUM(CASE WHEN flag IN ('critical-low', 'critical-high')"
            "   AND acknowledged_by IS NOT NULL THEN 1 ELSE 0 END)"
            "   AS critical_acknowledged,"
            " SUM(CASE WHEN flag = 'normal' THEN 1 ELSE 0 END) AS normal,"
            " SUM(CASE WHEN flag = 'no-range' THEN 1 ELSE 0 END)"
            "   AS no_range"
            " FROM lab_results WHERE reported_on BETWEEN ? AND ?",
            (start, day),
        ),
        "lab result totals",
    )
    by_analyte = store.all(
        "SELECT s.analyte_code AS analyte_code, COUNT(*) AS results,"
        " SUM(CASE WHEN r.flag IN ('critical-low', 'critical-high')"
        "   THEN 1 ELSE 0 END) AS critical,"
        " SUM(CASE WHEN r.flag != 'normal' THEN 1 ELSE 0 END)"
        "   AS abnormal"
        " FROM lab_results r JOIN lab_samples s ON s.code = r.sample_code"
        " WHERE r.reported_on BETWEEN ? AND ?"
        " GROUP BY s.analyte_code ORDER BY results DESC, s.analyte_code",
        (start, day),
    )
    sample_count = int(samples["samples"] or 0)
    critical = int(results["critical"] or 0)
    avg_turnaround = samples["avg_turnaround"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "orders": int(orders["orders"] or 0),
        "open_orders": int(orders["open_orders"] or 0),
        "completed_orders": int(orders["completed"] or 0),
        "cancelled_orders": int(orders["cancelled"] or 0),
        "stat_orders": int(orders["stat"] or 0),
        "samples": sample_count,
        "reported_samples": int(samples["reported"] or 0),
        "rejected_samples": int(samples["rejected"] or 0),
        "rejection_percent": percent(
            float(samples["rejected"] or 0), float(sample_count)
        ),
        "recollections": int(samples["recollections"] or 0),
        "avg_turnaround_days": (
            round(float(avg_turnaround), 2) if avg_turnaround is not None else None
        ),
        "results": int(results["results"] or 0),
        "normal_results": int(results["normal"] or 0),
        "critical_results": critical,
        "critical_acknowledged": int(results["critical_acknowledged"] or 0),
        "critical_acknowledgement_percent": percent(
            float(results["critical_acknowledged"] or 0), float(critical)
        ),
        "no_range_results": int(results["no_range"] or 0),
        "by_analyte": by_analyte,
        "due": len(due_lab(store, as_of=day)),
    }
