"""Waste and recycling: streams, bins, collections and diversion.

An aquarium throws away fish waste, cafe food, cardboard, glass,
chemical containers and clinical sharps, and the difference between
them is the whole job:

* Streams declare a category and a contamination limit. Recycling,
  compost, food, scrap metal and e-waste count as diverted from
  landfill; general, hazardous and clinical do not. A stream cannot
  retire while bins for it are still deployed.
* Contractors carry a licence reference with an expiry date and a
  flag for hazardous work. A suspended contractor collects nothing.
* Bins belong to a stream, sit somewhere (optionally in an exhibit),
  hold a known capacity and are collected on an interval. A bin
  cannot be collected after it is removed, and collections are
  chronological per bin.
* A collection is weighed and inspected: contamination over the
  stream's limit cannot be accepted -- the load is rejected with a
  reason or it does not leave. Weight over the bin's capacity needs
  an overfill reason. Hazardous and clinical loads need a manifest
  reference and a contractor licensed for hazardous work whose
  licence is in date on the collection day.
* Monthly diversion goals are set per calendar month; the report
  derives diversion from accepted weights only, so rejected loads
  never flatter the number, and compares the current month against
  its goal. The due list surfaces overdue bins, streams with no bin
  deployed, and contractor licences expired or expiring.
"""

from __future__ import annotations

import re

from reefly import keepers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

CATEGORIES = (
    "general",
    "recycling",
    "compost",
    "food",
    "hazardous",
    "clinical",
    "e-waste",
    "scrap-metal",
)
# Categories that count as diverted from landfill when accepted.
DIVERTED_CATEGORIES = ("recycling", "compost", "food", "e-waste", "scrap-metal")
# Categories that need a manifest and a hazardous-licensed contractor.
MANIFEST_CATEGORIES = ("hazardous", "clinical")
OUTCOMES = ("accepted", "rejected")
LICENCE_WARNING_DAYS = 30
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def validate_month(value: str, field: str = "month") -> str:
    value = value.strip()
    if not MONTH_RE.match(value):
        raise ValidationError(
            f"{field} must be a calendar month (YYYY-MM); got {value!r}",
            code="invalid_month",
        )
    return value


# -- streams ----------------------------------------------------------------------


def _stream_row(store: Store, code: str) -> Row:
    code = validate_code(code, "stream code")
    row = store.one("SELECT * FROM waste_streams WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"waste stream {code} does not exist", code="waste_stream_not_found"
        )
    return row


def _enrich_stream(store: Store, stream: Row) -> Row:
    totals = require_row(
        store.one(
            "SELECT"
            " (SELECT COUNT(*) FROM waste_bins"
            "   WHERE stream_code = ? AND status = 'active') AS bins,"
            " (SELECT COALESCE(SUM(c.weight_kg), 0) FROM waste_collections c"
            "   JOIN waste_bins b ON b.code = c.bin_code"
            "   WHERE b.stream_code = ? AND c.outcome = 'accepted')"
            "   AS accepted_kg,"
            " (SELECT COUNT(*) FROM waste_collections c"
            "   JOIN waste_bins b ON b.code = c.bin_code"
            "   WHERE b.stream_code = ? AND c.outcome = 'rejected')"
            "   AS rejected_loads",
            (stream["code"], stream["code"], stream["code"]),
        ),
        "waste stream totals",
    )
    stream["active_bins"] = int(totals["bins"] or 0)
    stream["accepted_kg"] = round(float(totals["accepted_kg"] or 0), 2)
    stream["rejected_loads"] = int(totals["rejected_loads"] or 0)
    stream["diverted"] = stream["category"] in DIVERTED_CATEGORIES
    stream["needs_manifest"] = stream["category"] in MANIFEST_CATEGORIES
    return stream


def create_stream(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    contamination_limit_percent: float = 10,
    notes: str = "",
) -> Row:
    code = validate_code(code, "stream code")
    name = validate_text(name, "name")
    category = validate_choice(category, CATEGORIES, "category")
    contamination_limit_percent = validate_float(
        contamination_limit_percent,
        "contamination_limit_percent",
        minimum=0,
        maximum=100,
    )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM waste_streams WHERE code = ?", (code,)):
        raise ConflictError(
            f"waste stream {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO waste_streams (code, name, category,"
            " contamination_limit_percent, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                category,
                contamination_limit_percent,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "waste.stream_create", "waste_stream", code, category)
    return get_stream(store, code)


def get_stream(store: Store, code: str) -> Row:
    return _enrich_stream(store, _stream_row(store, code))


def list_streams(
    store: Store,
    *,
    category: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, CATEGORIES, "category"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM waste_streams"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category, code"
    return [_enrich_stream(store, row) for row in store.all(sql, tuple(params))]


def retire_stream(store: Store, actor: str, code: str, *, reason: str) -> Row:
    stream = _stream_row(store, code)
    if stream["status"] == "retired":
        raise ConflictError(
            f"waste stream {stream['code']} is already retired",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    bins = int(
        store.scalar(
            "SELECT COUNT(*) FROM waste_bins"
            " WHERE stream_code = ? AND status = 'active'",
            (stream["code"],),
        )
        or 0
    )
    if bins:
        raise ConflictError(
            f"{bins} bin(s) for {stream['code']} are still deployed;"
            " remove them before retiring the stream",
            code="bins_deployed",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE waste_streams SET status = 'retired', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), stream["code"]),
        )
        store.audit(
            conn,
            actor,
            "waste.stream_retire",
            "waste_stream",
            str(stream["code"]),
            reason,
        )
    return get_stream(store, str(stream["code"]))


# -- contractors ------------------------------------------------------------------


def _contractor_row(store: Store, code: str) -> Row:
    code = validate_code(code, "contractor code")
    row = store.one("SELECT * FROM waste_contractors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"waste contractor {code} does not exist",
            code="waste_contractor_not_found",
        )
    return row


def _enrich_contractor(contractor: Row, as_of: str) -> Row:
    expires = contractor["licence_expires_on"]
    contractor["licence_expired"] = bool(expires and str(expires) < as_of)
    contractor["licence_expiring"] = bool(
        expires
        and not contractor["licence_expired"]
        and days_between(as_of, str(expires)) <= LICENCE_WARNING_DAYS
    )
    return contractor


def create_contractor(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    licence_ref: str = "",
    licence_expires_on: str | None = None,
    licensed_hazardous: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "contractor code")
    name = validate_text(name, "name")
    licence_ref = optional_text(licence_ref, "licence_ref", max_len=100)
    expires = (
        parse_date(licence_expires_on, "licence_expires_on")
        if licence_expires_on
        else None
    )
    if licensed_hazardous and not licence_ref:
        raise ValidationError(
            "a contractor licensed for hazardous waste must carry a"
            " licence reference",
            code="licence_ref_required",
        )
    if licensed_hazardous and not expires:
        raise ValidationError(
            "a contractor licensed for hazardous waste must carry a"
            " licence expiry date",
            code="licence_expiry_required",
        )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM waste_contractors WHERE code = ?", (code,)):
        raise ConflictError(
            f"waste contractor {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO waste_contractors (code, name, licence_ref,"
            " licence_expires_on, licensed_hazardous, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                licence_ref,
                expires,
                1 if licensed_hazardous else 0,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "waste.contractor_create",
            "waste_contractor",
            code,
            "hazardous" if licensed_hazardous else "general",
        )
    return get_contractor(store, code)


def get_contractor(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_contractor(_contractor_row(store, code), day)


def list_contractors(
    store: Store,
    *,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "suspended"), "status"))
    sql = "SELECT * FROM waste_contractors"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return [_enrich_contractor(row, day) for row in store.all(sql, tuple(params))]


def set_contractor_status(
    store: Store, actor: str, code: str, status: str, *, reason: str
) -> Row:
    contractor = _contractor_row(store, code)
    status = validate_choice(status, ("active", "suspended"), "status")
    if contractor["status"] == status:
        raise ConflictError(
            f"waste contractor {contractor['code']} is already {status}",
            code="no_change",
        )
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE waste_contractors SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), contractor["code"]),
        )
        store.audit(
            conn,
            actor,
            "waste.contractor_status",
            "waste_contractor",
            str(contractor["code"]),
            f"{contractor['status']} -> {status}: {reason}",
        )
    return get_contractor(store, str(contractor["code"]))


# -- bins -------------------------------------------------------------------------


def _bin_row(store: Store, code: str) -> Row:
    code = validate_code(code, "bin code")
    row = store.one(
        "SELECT b.*, s.category AS stream_category,"
        " s.contamination_limit_percent AS contamination_limit_percent,"
        " s.status AS stream_status"
        " FROM waste_bins b JOIN waste_streams s ON s.code = b.stream_code"
        " WHERE b.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"waste bin {code} does not exist", code="waste_bin_not_found"
        )
    return row


def _enrich_bin(store: Store, waste_bin: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS collections,"
            " COALESCE(SUM(CASE WHEN outcome = 'accepted'"
            "   THEN weight_kg ELSE 0 END), 0) AS accepted_kg,"
            " MAX(collected_on) AS last_collected_on"
            " FROM waste_collections WHERE bin_code = ?",
            (waste_bin["code"],),
        ),
        "waste bin totals",
    )
    waste_bin["collections"] = int(totals["collections"] or 0)
    waste_bin["accepted_kg"] = round(float(totals["accepted_kg"] or 0), 2)
    waste_bin["last_collected_on"] = totals["last_collected_on"]
    base = totals["last_collected_on"] or waste_bin["installed_on"]
    waste_bin["next_due_on"] = add_days(
        str(base), int(waste_bin["collection_interval_days"])
    )
    waste_bin["overdue"] = bool(
        waste_bin["status"] == "active" and waste_bin["next_due_on"] < as_of
    )
    return waste_bin


def create_bin(
    store: Store,
    actor: str,
    *,
    code: str,
    stream_code: str,
    location: str,
    capacity_kg: float,
    exhibit_code: str | None = None,
    installed_on: str | None = None,
    collection_interval_days: int = 7,
    notes: str = "",
) -> Row:
    code = validate_code(code, "bin code")
    location = validate_text(location, "location", max_len=200)
    capacity_kg = validate_float(
        capacity_kg, "capacity_kg", minimum=0.01, maximum=100000
    )
    installed = date_or_today(installed_on, "installed_on")
    collection_interval_days = validate_int(
        collection_interval_days,
        "collection_interval_days",
        minimum=1,
        maximum=31,
    )
    notes = optional_text(notes, "notes")
    stream = _stream_row(store, stream_code)
    if stream["status"] != "active":
        raise ConflictError(
            f"waste stream {stream['code']} is retired; bins cannot be"
            " deployed for it",
            code="stream_retired",
        )
    exhibit = None
    if exhibit_code:
        exhibit = validate_code(exhibit_code, "exhibit code")
        if not store.one("SELECT code FROM exhibits WHERE code = ?", (exhibit,)):
            raise NotFoundError(
                f"exhibit {exhibit} does not exist", code="exhibit_not_found"
            )
    if store.one("SELECT code FROM waste_bins WHERE code = ?", (code,)):
        raise ConflictError(f"waste bin {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO waste_bins (code, stream_code, exhibit_code,"
            " location, capacity_kg, installed_on,"
            " collection_interval_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                stream["code"],
                exhibit,
                location,
                capacity_kg,
                installed,
                collection_interval_days,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "waste.bin_create",
            "waste_bin",
            code,
            f"{stream['code']} at {location}",
        )
    return get_bin(store, code, as_of=installed)


def get_bin(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_bin(store, _bin_row(store, code), day)


def list_bins(
    store: Store,
    *,
    stream_code: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if stream_code is not None:
        clauses.append("b.stream_code = ?")
        params.append(validate_code(stream_code, "stream code"))
    if status is not None:
        clauses.append("b.status = ?")
        params.append(validate_choice(status, ("active", "removed"), "status"))
    if exhibit_code is not None:
        clauses.append("b.exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    sql = (
        "SELECT b.*, s.category AS stream_category,"
        " s.contamination_limit_percent AS contamination_limit_percent,"
        " s.status AS stream_status"
        " FROM waste_bins b JOIN waste_streams s ON s.code = b.stream_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY b.stream_code, b.code"
    return [_enrich_bin(store, row, day) for row in store.all(sql, tuple(params))]


def remove_bin(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    removed_on: str | None = None,
) -> Row:
    waste_bin = _bin_row(store, code)
    if waste_bin["status"] == "removed":
        raise ConflictError(
            f"waste bin {waste_bin['code']} is already removed",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(removed_on, "removed_on")
    require_not_before(
        day, str(waste_bin["installed_on"]), "removed_on", "installed_on"
    )
    last = store.scalar(
        "SELECT MAX(collected_on) FROM waste_collections WHERE bin_code = ?",
        (waste_bin["code"],),
    )
    if last:
        require_not_before(day, str(last), "removed_on", "last collection")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE waste_bins SET status = 'removed', removed_on = ?,"
            " removal_reason = ?, updated_at = ? WHERE code = ?",
            (day, reason, now_iso(), waste_bin["code"]),
        )
        store.audit(
            conn, actor, "waste.bin_remove", "waste_bin", str(waste_bin["code"]), reason
        )
    return get_bin(store, str(waste_bin["code"]), as_of=day)


# -- collections ------------------------------------------------------------------


def record_collection(
    store: Store,
    actor: str,
    bin_code: str,
    *,
    contractor_code: str,
    keeper_code: str,
    weight_kg: float,
    collected_on: str | None = None,
    contamination_percent: float = 0,
    outcome: str = "accepted",
    rejection_reason: str = "",
    manifest_ref: str = "",
    cost_cents: int | None = None,
    overfill_reason: str = "",
    notes: str = "",
) -> Row:
    waste_bin = _bin_row(store, bin_code)
    if waste_bin["status"] != "active":
        raise ConflictError(
            f"waste bin {waste_bin['code']} is removed and cannot be" " collected",
            code="bin_removed",
        )
    contractor = _contractor_row(store, contractor_code)
    if contractor["status"] != "active":
        raise ConflictError(
            f"waste contractor {contractor['code']} is suspended and"
            " collects nothing",
            code="contractor_suspended",
        )
    keeper = _require_active_keeper(store, keeper_code, "sign off waste collections")
    day = date_or_today(collected_on, "collected_on")
    require_not_before(
        day, str(waste_bin["installed_on"]), "collected_on", "installed_on"
    )
    last = store.scalar(
        "SELECT MAX(collected_on) FROM waste_collections WHERE bin_code = ?",
        (waste_bin["code"],),
    )
    if last:
        require_not_before(day, str(last), "collected_on", "last collection")
    weight_kg = validate_float(weight_kg, "weight_kg", minimum=0.01, maximum=100000)
    contamination_percent = validate_float(
        contamination_percent, "contamination_percent", minimum=0, maximum=100
    )
    outcome = validate_choice(outcome, OUTCOMES, "outcome")
    rejection_reason = optional_text(rejection_reason, "rejection_reason", max_len=300)
    manifest_ref = optional_text(manifest_ref, "manifest_ref", max_len=100)
    overfill_reason = optional_text(overfill_reason, "overfill_reason", max_len=300)
    notes = optional_text(notes, "notes")
    if cost_cents is not None:
        cost_cents = validate_int(cost_cents, "cost_cents", minimum=0)

    limit = float(waste_bin["contamination_limit_percent"])
    if contamination_percent > limit and outcome == "accepted":
        raise ConflictError(
            f"contamination {contamination_percent}% exceeds the"
            f" {waste_bin['stream_code']} limit of {limit}%; the load"
            " must be rejected, not accepted",
            code="contamination_over_limit",
        )
    if outcome == "rejected" and not rejection_reason:
        raise ValidationError(
            "a rejected load needs a rejection reason",
            code="rejection_reason_required",
        )
    if outcome == "accepted" and rejection_reason:
        raise ValidationError(
            "an accepted load carries no rejection reason",
            code="rejection_reason_not_allowed",
        )
    if weight_kg > float(waste_bin["capacity_kg"]) and not overfill_reason:
        raise ValidationError(
            f"{weight_kg} kg exceeds bin capacity"
            f" {waste_bin['capacity_kg']} kg; an overfill reason is"
            " required",
            code="overfill_reason_required",
        )
    if waste_bin["stream_category"] in MANIFEST_CATEGORIES:
        if not manifest_ref:
            raise ValidationError(
                f"a {waste_bin['stream_category']} load needs a manifest" " reference",
                code="manifest_required",
            )
        if not contractor["licensed_hazardous"]:
            raise ConflictError(
                f"contractor {contractor['code']} is not licensed for"
                " hazardous waste",
                code="contractor_not_licensed",
            )
        expires = contractor["licence_expires_on"]
        if expires and str(expires) < day:
            raise ConflictError(
                f"contractor {contractor['code']} licence expired on"
                f" {expires}; it cannot take a"
                f" {waste_bin['stream_category']} load on {day}",
                code="licence_expired",
            )

    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO waste_collections (bin_code, contractor_code,"
            " keeper_code, collected_on, weight_kg, contamination_percent,"
            " outcome, rejection_reason, manifest_ref, cost_cents,"
            " overfill_reason, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                waste_bin["code"],
                contractor["code"],
                keeper["code"],
                day,
                weight_kg,
                contamination_percent,
                outcome,
                rejection_reason,
                manifest_ref,
                cost_cents,
                overfill_reason,
                notes,
                now_iso(),
            ),
        )
        collection_id = int(require_row(cursor.lastrowid, "collection id"))
        store.audit(
            conn,
            actor,
            "waste.collect",
            "waste_bin",
            str(waste_bin["code"]),
            f"{outcome} {weight_kg} kg by {contractor['code']} on {day}",
        )
    return require_row(
        store.one("SELECT * FROM waste_collections WHERE id = ?", (collection_id,)),
        "waste collection",
    )


def list_collections(
    store: Store,
    *,
    bin_code: str | None = None,
    stream_code: str | None = None,
    contractor_code: str | None = None,
    outcome: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if bin_code is not None:
        clauses.append("c.bin_code = ?")
        params.append(validate_code(bin_code, "bin code"))
    if stream_code is not None:
        clauses.append("b.stream_code = ?")
        params.append(validate_code(stream_code, "stream code"))
    if contractor_code is not None:
        clauses.append("c.contractor_code = ?")
        params.append(validate_code(contractor_code, "contractor code"))
    if outcome is not None:
        clauses.append("c.outcome = ?")
        params.append(validate_choice(outcome, OUTCOMES, "outcome"))
    sql = (
        "SELECT c.*, b.stream_code FROM waste_collections c"
        " JOIN waste_bins b ON b.code = c.bin_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY c.collected_on DESC, c.id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- monthly goals ------------------------------------------------------------------


def set_goal(
    store: Store,
    actor: str,
    *,
    month: str,
    diversion_target_percent: float,
    keeper_code: str,
    notes: str = "",
) -> Row:
    month = validate_month(month)
    diversion_target_percent = validate_float(
        diversion_target_percent,
        "diversion_target_percent",
        minimum=0,
        maximum=100,
    )
    keeper = _require_active_keeper(store, keeper_code, "set waste goals")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO waste_goals (month, diversion_target_percent,"
            " set_by, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(month) DO UPDATE SET"
            " diversion_target_percent = excluded.diversion_target_percent,"
            " set_by = excluded.set_by, notes = excluded.notes,"
            " updated_at = excluded.updated_at",
            (
                month,
                diversion_target_percent,
                keeper["code"],
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "waste.goal_set",
            "waste_goal",
            month,
            f"{diversion_target_percent}% diversion",
        )
    return require_row(
        store.one("SELECT * FROM waste_goals WHERE month = ?", (month,)),
        "waste goal",
    )


def list_goals(store: Store) -> list[Row]:
    return store.all("SELECT * FROM waste_goals ORDER BY month")


def _month_diversion(store: Store, month: str) -> Row:
    start = f"{month}-01"
    # First day of the next month bounds the half-open window.
    year, mon = int(month[:4]), int(month[5:7])
    end = f"{year + (mon == 12):04d}-{mon % 12 + 1:02d}-01"
    totals = require_row(
        store.one(
            "SELECT COALESCE(SUM(c.weight_kg), 0) AS accepted_kg,"
            " COALESCE(SUM(CASE WHEN s.category IN"
            "   ('recycling', 'compost', 'food', 'e-waste', 'scrap-metal')"
            "   THEN c.weight_kg ELSE 0 END), 0) AS diverted_kg"
            " FROM waste_collections c"
            " JOIN waste_bins b ON b.code = c.bin_code"
            " JOIN waste_streams s ON s.code = b.stream_code"
            " WHERE c.outcome = 'accepted'"
            "   AND c.collected_on >= ? AND c.collected_on < ?",
            (start, end),
        ),
        "monthly diversion",
    )
    accepted = float(totals["accepted_kg"] or 0)
    diverted = float(totals["diverted_kg"] or 0)
    goal = store.one("SELECT * FROM waste_goals WHERE month = ?", (month,))
    return {
        "month": month,
        "accepted_kg": round(accepted, 2),
        "diverted_kg": round(diverted, 2),
        "diversion_percent": percent(diverted, accepted),
        "target_percent": (float(goal["diversion_target_percent"]) if goal else None),
        "target_met": (
            bool(
                accepted > 0
                and percent(diverted, accepted)
                >= float(goal["diversion_target_percent"])
            )
            if goal
            else None
        ),
    }


# -- due list and report ------------------------------------------------------------


def due_waste(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for waste_bin in list_bins(store, status="active", as_of=day):
        if waste_bin["overdue"]:
            due.append(
                {
                    "code": waste_bin["code"],
                    "kind": "bin-collection",
                    "stream_code": waste_bin["stream_code"],
                    "reason": (
                        f"collection was due {waste_bin['next_due_on']}"
                        f" (every {waste_bin['collection_interval_days']}"
                        " days)"
                    ),
                    "overdue": True,
                }
            )
    for stream in list_streams(store, status="active"):
        if stream["active_bins"] == 0:
            due.append(
                {
                    "code": stream["code"],
                    "kind": "stream-no-bin",
                    "stream_code": stream["code"],
                    "reason": f"{stream['category']} stream has no active bin",
                    "overdue": True,
                }
            )
    for contractor in list_contractors(store, status="active", as_of=day):
        if contractor["licence_expired"]:
            due.append(
                {
                    "code": contractor["code"],
                    "kind": "licence-expired",
                    "stream_code": None,
                    "reason": (
                        f"licence {contractor['licence_ref']} expired"
                        f" {contractor['licence_expires_on']}"
                    ),
                    "overdue": True,
                }
            )
        elif contractor["licence_expiring"]:
            due.append(
                {
                    "code": contractor["code"],
                    "kind": "licence-expiring",
                    "stream_code": None,
                    "reason": (
                        f"licence {contractor['licence_ref']} expires"
                        f" {contractor['licence_expires_on']}"
                    ),
                    "overdue": False,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def waste_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN c.outcome = 'accepted'"
            "   THEN c.weight_kg ELSE 0 END), 0) AS accepted_kg,"
            " COALESCE(SUM(CASE WHEN c.outcome = 'accepted' AND s.category IN"
            "   ('recycling', 'compost', 'food', 'e-waste', 'scrap-metal')"
            "   THEN c.weight_kg ELSE 0 END), 0) AS diverted_kg,"
            " COALESCE(SUM(CASE WHEN c.outcome = 'rejected'"
            "   THEN c.weight_kg ELSE 0 END), 0) AS rejected_kg,"
            " SUM(CASE WHEN c.outcome = 'rejected' THEN 1 ELSE 0 END)"
            "   AS rejected_loads,"
            " COALESCE(SUM(c.cost_cents), 0) AS cost_cents,"
            " COALESCE(SUM(c.weight_kg * c.contamination_percent), 0)"
            "   AS contamination_weighted,"
            " COALESCE(SUM(c.weight_kg), 0) AS weighed_kg"
            " FROM waste_collections c"
            " JOIN waste_bins b ON b.code = c.bin_code"
            " JOIN waste_streams s ON s.code = b.stream_code"
            " WHERE c.collected_on BETWEEN ? AND ?",
            (start, day),
        ),
        "waste report totals",
    )
    accepted = float(totals["accepted_kg"] or 0)
    diverted = float(totals["diverted_kg"] or 0)
    weighed = float(totals["weighed_kg"] or 0)
    cost_cents = int(totals["cost_cents"] or 0)
    by_stream = store.all(
        "SELECT b.stream_code AS stream_code, s.category AS category,"
        " COALESCE(SUM(CASE WHEN c.outcome = 'accepted'"
        "   THEN c.weight_kg ELSE 0 END), 0) AS accepted_kg,"
        " SUM(CASE WHEN c.outcome = 'rejected' THEN 1 ELSE 0 END)"
        "   AS rejected_loads"
        " FROM waste_collections c"
        " JOIN waste_bins b ON b.code = c.bin_code"
        " JOIN waste_streams s ON s.code = b.stream_code"
        " WHERE c.collected_on BETWEEN ? AND ?"
        " GROUP BY b.stream_code, s.category"
        " ORDER BY accepted_kg DESC, b.stream_code",
        (start, day),
    )
    bins = list_bins(store, status="active", as_of=day)
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "accepted_kg": round(accepted, 2),
        "diverted_kg": round(diverted, 2),
        "landfill_kg": round(accepted - diverted, 2),
        "diversion_percent": percent(diverted, accepted),
        "rejected_kg": round(float(totals["rejected_kg"] or 0), 2),
        "rejected_loads": int(totals["rejected_loads"] or 0),
        "weighted_contamination_percent": (
            round(float(totals["contamination_weighted"] or 0) / weighed, 2)
            if weighed
            else 0.0
        ),
        "cost_cents": cost_cents,
        "cost_per_tonne_cents": (
            round(cost_cents / (accepted / 1000)) if accepted else 0
        ),
        "by_stream": by_stream,
        "active_bins": len(bins),
        "overdue_bins": sum(1 for b in bins if b["overdue"]),
        "current_month": _month_diversion(store, day[:7]),
    }
