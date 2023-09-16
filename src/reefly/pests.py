"""Pest management: integrated pest management around live animals.

An aquarium is warm, wet and full of food, so pests are managed as a
programme with rules, not as occasional spraying:

* Pest profiles name what is being kept out (rodents, stored-product
  insects, drain flies, gulls) with a category and a risk level. A
  profile cannot retire while sightings of it are still open.
* Zones declare their sensitivity -- animal areas and food areas are
  not the plant room -- and may belong to an exhibit. A zone cannot
  close while monitors are still deployed in it or sightings are open.
* Monitors (snap traps, bait stations, pheromone and light traps,
  glue boards, live traps) are checked on an interval. Inspections
  are chronological, attributed to an active keeper, and the result
  must agree with the count: a catch names the pest and how many,
  a clear board caught nothing. A damaged or missing monitor stays
  on the due list until it is seen whole again or removed.
* Sightings are reported by a keeper with a severity. Closing a
  high or critical sighting needs a second keeper and a written
  resolution, so the person who raised the alarm cannot quietly
  clear it themselves.
* Treatments respect the animals: spraying or fumigating an animal
  area needs the area closed and its exhibit not open to visitors,
  fumigation and spraying must name the chemical used (an active
  toxic, environmental or general chemical from the hazmat register),
  baiting needs a bait station actually deployed in the zone, and
  proofing/sanitation/trapping may not claim a chemical at all.
  A treatment linked to a sighting in the same zone marks that
  sighting actioned.
* The due list surfaces overdue monitor checks, damaged or missing
  monitors, open sightings past their severity's response window,
  and active zones with no monitor deployed. The report rolls up
  catches, catch rate, treatments and sightings over a window.
"""

from __future__ import annotations

from reefly import keepers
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
    validate_int,
    validate_text,
)

CATEGORIES = ("rodent", "insect", "arachnid", "bird", "mollusc", "other")
RISK_LEVELS = ("low", "medium", "high")
SENSITIVITIES = (
    "animal-area",
    "food-area",
    "public",
    "back-of-house",
    "plant-room",
)
MONITOR_KINDS = (
    "snap-trap",
    "live-trap",
    "glue-board",
    "bait-station",
    "pheromone-trap",
    "light-trap",
)
INSPECTION_RESULTS = ("clear", "catch", "activity", "damaged", "missing")
SEVERITIES = ("low", "medium", "high", "critical")
SIGHTING_STATUSES = ("open", "actioned", "closed")
TREATMENT_METHODS = (
    "baiting",
    "spraying",
    "fumigation",
    "proofing",
    "trapping",
    "sanitation",
)
# Methods that put a chemical into the air or onto surfaces.
CHEMICAL_METHODS = ("baiting", "spraying", "fumigation")
# Methods that must name the chemical they used.
CHEMICAL_REQUIRED = ("spraying", "fumigation")
# Hazard classes a pest-control chemical may carry in the register.
PESTICIDE_HAZARDS = ("toxic", "environmental", "general")
# Days an open sighting may age before it is overdue, by severity.
SIGHTING_RESPONSE_DAYS = {"critical": 0, "high": 2, "medium": 7, "low": 14}


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


# -- pest profiles --------------------------------------------------------------


def _profile_row(store: Store, code: str) -> Row:
    code = validate_code(code, "pest code")
    row = store.one("SELECT * FROM pest_profiles WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"pest {code} does not exist", code="pest_not_found")
    return row


def _enrich_profile(store: Store, profile: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT"
            " (SELECT COUNT(*) FROM pest_sightings"
            "   WHERE pest_code = ? AND status != 'closed') AS open_sightings,"
            " (SELECT COALESCE(SUM(catch_count), 0) FROM pest_inspections"
            "   WHERE pest_code = ?) AS total_catches,"
            " (SELECT MAX(inspected_on) FROM pest_inspections"
            "   WHERE pest_code = ? AND result = 'catch') AS last_catch_on",
            (profile["code"], profile["code"], profile["code"]),
        ),
        "pest profile totals",
    )
    profile["open_sightings"] = int(totals["open_sightings"] or 0)
    profile["total_catches"] = int(totals["total_catches"] or 0)
    profile["last_catch_on"] = totals["last_catch_on"]
    profile["caught_recently"] = bool(
        totals["last_catch_on"]
        and days_between(str(totals["last_catch_on"]), as_of) <= 30
    )
    return profile


def create_profile(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    risk: str = "medium",
    notes: str = "",
) -> Row:
    code = validate_code(code, "pest code")
    name = validate_text(name, "name")
    category = validate_choice(category, CATEGORIES, "category")
    risk = validate_choice(risk, RISK_LEVELS, "risk")
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM pest_profiles WHERE code = ?", (code,)):
        raise ConflictError(f"pest {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO pest_profiles (code, name, category, risk, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, name, category, risk, notes, now_iso(), now_iso()),
        )
        store.audit(conn, actor, "pest.profile_create", "pest", code, category)
    return get_profile(store, code)


def get_profile(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_profile(store, _profile_row(store, code), day)


def list_profiles(
    store: Store,
    *,
    category: str | None = None,
    risk: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, CATEGORIES, "category"))
    if risk is not None:
        clauses.append("risk = ?")
        params.append(validate_choice(risk, RISK_LEVELS, "risk"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "retired"), "status"))
    sql = "SELECT * FROM pest_profiles"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category, code"
    return [_enrich_profile(store, row, day) for row in store.all(sql, tuple(params))]


def retire_profile(store: Store, actor: str, code: str, *, reason: str) -> Row:
    profile = _profile_row(store, code)
    if profile["status"] == "retired":
        raise ConflictError(
            f"pest {profile['code']} is already retired",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    open_sightings = int(
        store.scalar(
            "SELECT COUNT(*) FROM pest_sightings"
            " WHERE pest_code = ? AND status != 'closed'",
            (profile["code"],),
        )
        or 0
    )
    if open_sightings:
        raise ConflictError(
            f"{open_sightings} sighting(s) of {profile['code']} are still"
            " open; close them before retiring the profile",
            code="open_sightings",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE pest_profiles SET status = 'retired', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), profile["code"]),
        )
        store.audit(
            conn, actor, "pest.profile_retire", "pest", str(profile["code"]), reason
        )
    return get_profile(store, str(profile["code"]))


# -- zones ------------------------------------------------------------------------


def _zone_row(store: Store, code: str) -> Row:
    code = validate_code(code, "zone code")
    row = store.one("SELECT * FROM pest_zones WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"pest zone {code} does not exist", code="pest_zone_not_found"
        )
    return row


def _enrich_zone(store: Store, zone: Row) -> Row:
    totals = require_row(
        store.one(
            "SELECT"
            " (SELECT COUNT(*) FROM pest_monitors"
            "   WHERE zone_code = ? AND status = 'active') AS monitors,"
            " (SELECT COUNT(*) FROM pest_sightings"
            "   WHERE zone_code = ? AND status != 'closed')"
            "   AS open_sightings",
            (zone["code"], zone["code"]),
        ),
        "pest zone totals",
    )
    zone["active_monitors"] = int(totals["monitors"] or 0)
    zone["open_sightings"] = int(totals["open_sightings"] or 0)
    zone["unmonitored"] = bool(
        zone["status"] == "active" and zone["active_monitors"] == 0
    )
    return zone


def create_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    sensitivity: str,
    exhibit_code: str | None = None,
    location: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "zone code")
    name = validate_text(name, "name")
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    location = optional_text(location, "location", max_len=200)
    notes = optional_text(notes, "notes")
    exhibit = None
    if exhibit_code:
        exhibit = validate_code(exhibit_code, "exhibit code")
        if not store.one("SELECT code FROM exhibits WHERE code = ?", (exhibit,)):
            raise NotFoundError(
                f"exhibit {exhibit} does not exist", code="exhibit_not_found"
            )
    if store.one("SELECT code FROM pest_zones WHERE code = ?", (code,)):
        raise ConflictError(f"pest zone {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO pest_zones (code, name, exhibit_code, sensitivity,"
            " location, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                exhibit,
                sensitivity,
                location,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(conn, actor, "pest.zone_create", "pest_zone", code, sensitivity)
    return get_zone(store, code)


def get_zone(store: Store, code: str) -> Row:
    return _enrich_zone(store, _zone_row(store, code))


def list_zones(
    store: Store,
    *,
    sensitivity: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if sensitivity is not None:
        clauses.append("sensitivity = ?")
        params.append(validate_choice(sensitivity, SENSITIVITIES, "sensitivity"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "closed"), "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    sql = "SELECT * FROM pest_zones"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sensitivity, code"
    return [_enrich_zone(store, row) for row in store.all(sql, tuple(params))]


def close_zone(store: Store, actor: str, code: str, *, reason: str) -> Row:
    zone = _zone_row(store, code)
    if zone["status"] == "closed":
        raise ConflictError(
            f"pest zone {zone['code']} is already closed",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    enriched = _enrich_zone(store, dict(zone))
    if enriched["active_monitors"]:
        raise ConflictError(
            f"{enriched['active_monitors']} monitor(s) are still deployed"
            f" in {zone['code']}; remove them before closing the zone",
            code="monitors_deployed",
        )
    if enriched["open_sightings"]:
        raise ConflictError(
            f"{enriched['open_sightings']} sighting(s) are still open in"
            f" {zone['code']}; close them before closing the zone",
            code="open_sightings",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE pest_zones SET status = 'closed', updated_at = ?" " WHERE code = ?",
            (now_iso(), zone["code"]),
        )
        store.audit(
            conn, actor, "pest.zone_close", "pest_zone", str(zone["code"]), reason
        )
    return get_zone(store, str(zone["code"]))


# -- monitors ---------------------------------------------------------------------


def _monitor_row(store: Store, code: str) -> Row:
    code = validate_code(code, "monitor code")
    row = store.one("SELECT * FROM pest_monitors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"pest monitor {code} does not exist", code="pest_monitor_not_found"
        )
    return row


def _enrich_monitor(store: Store, monitor: Row, as_of: str) -> Row:
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS inspections,"
            " COALESCE(SUM(catch_count), 0) AS catches,"
            " MAX(inspected_on) AS last_inspected_on"
            " FROM pest_inspections WHERE monitor_code = ?",
            (monitor["code"],),
        ),
        "pest monitor totals",
    )
    latest = store.one(
        "SELECT result FROM pest_inspections WHERE monitor_code = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (monitor["code"],),
    )
    monitor["inspections"] = int(totals["inspections"] or 0)
    monitor["total_catches"] = int(totals["catches"] or 0)
    monitor["last_inspected_on"] = totals["last_inspected_on"]
    monitor["last_result"] = latest["result"] if latest else None
    base = totals["last_inspected_on"] or monitor["installed_on"]
    monitor["next_due_on"] = add_days(str(base), int(monitor["check_interval_days"]))
    monitor["overdue"] = bool(
        monitor["status"] == "active" and monitor["next_due_on"] < as_of
    )
    monitor["needs_attention"] = bool(
        monitor["status"] == "active"
        and monitor["last_result"] in ("damaged", "missing")
    )
    return monitor


def create_monitor(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    kind: str,
    installed_on: str | None = None,
    check_interval_days: int = 14,
    notes: str = "",
) -> Row:
    code = validate_code(code, "monitor code")
    kind = validate_choice(kind, MONITOR_KINDS, "kind")
    installed = date_or_today(installed_on, "installed_on")
    check_interval_days = validate_int(
        check_interval_days, "check_interval_days", minimum=1, maximum=90
    )
    notes = optional_text(notes, "notes")
    zone = _zone_row(store, zone_code)
    if zone["status"] != "active":
        raise ConflictError(
            f"pest zone {zone['code']} is closed; monitors cannot be" " deployed there",
            code="zone_closed",
        )
    if store.one("SELECT code FROM pest_monitors WHERE code = ?", (code,)):
        raise ConflictError(
            f"pest monitor {code} already exists", code="already_exists"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO pest_monitors (code, zone_code, kind, installed_on,"
            " check_interval_days, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                zone["code"],
                kind,
                installed,
                check_interval_days,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "pest.monitor_create",
            "pest_monitor",
            code,
            f"{kind} in {zone['code']}",
        )
    return get_monitor(store, code, as_of=installed)


def get_monitor(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_monitor(store, _monitor_row(store, code), day)


def list_monitors(
    store: Store,
    *,
    zone_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, MONITOR_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("active", "removed"), "status"))
    sql = "SELECT * FROM pest_monitors"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY zone_code, code"
    return [_enrich_monitor(store, row, day) for row in store.all(sql, tuple(params))]


def remove_monitor(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    removed_on: str | None = None,
) -> Row:
    monitor = _monitor_row(store, code)
    if monitor["status"] == "removed":
        raise ConflictError(
            f"pest monitor {monitor['code']} is already removed",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(removed_on, "removed_on")
    require_not_before(day, str(monitor["installed_on"]), "removed_on", "installed_on")
    last = store.scalar(
        "SELECT MAX(inspected_on) FROM pest_inspections WHERE monitor_code = ?",
        (monitor["code"],),
    )
    if last:
        require_not_before(day, str(last), "removed_on", "last inspection")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE pest_monitors SET status = 'removed', removed_on = ?,"
            " removal_reason = ?, updated_at = ? WHERE code = ?",
            (day, reason, now_iso(), monitor["code"]),
        )
        store.audit(
            conn,
            actor,
            "pest.monitor_remove",
            "pest_monitor",
            str(monitor["code"]),
            reason,
        )
    return get_monitor(store, str(monitor["code"]), as_of=day)


# -- inspections ------------------------------------------------------------------


def record_inspection(
    store: Store,
    actor: str,
    monitor_code: str,
    *,
    keeper_code: str,
    result: str,
    inspected_on: str | None = None,
    catch_count: int = 0,
    pest_code: str | None = None,
    notes: str = "",
) -> Row:
    monitor = _monitor_row(store, monitor_code)
    if monitor["status"] != "active":
        raise ConflictError(
            f"pest monitor {monitor['code']} is removed and cannot be" " inspected",
            code="monitor_removed",
        )
    keeper = _require_active_keeper(store, keeper_code, "inspect pest monitors")
    result = validate_choice(result, INSPECTION_RESULTS, "result")
    day = date_or_today(inspected_on, "inspected_on")
    require_not_before(
        day, str(monitor["installed_on"]), "inspected_on", "installed_on"
    )
    last = store.scalar(
        "SELECT MAX(inspected_on) FROM pest_inspections WHERE monitor_code = ?",
        (monitor["code"],),
    )
    if last:
        require_not_before(day, str(last), "inspected_on", "last inspection")
    catch_count = validate_int(catch_count, "catch_count", minimum=0, maximum=10000)
    pest = None
    if pest_code:
        profile = _profile_row(store, pest_code)
        if profile["status"] != "active":
            raise ConflictError(
                f"pest {profile['code']} is retired and cannot be recorded"
                " in new inspections",
                code="pest_retired",
            )
        pest = str(profile["code"])
    if result == "catch":
        if catch_count < 1:
            raise ValidationError(
                "a catch inspection must count at least one animal",
                code="catch_count_required",
            )
        if pest is None:
            raise ValidationError(
                "a catch inspection must name the pest caught",
                code="catch_pest_required",
            )
    elif catch_count:
        raise ValidationError(
            f"a {result} inspection cannot carry a catch count",
            code="catch_count_not_allowed",
        )
    if result in ("damaged", "missing") and pest is not None:
        raise ValidationError(
            f"a {result} monitor caught nothing; do not name a pest",
            code="catch_pest_not_allowed",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO pest_inspections (monitor_code, keeper_code,"
            " inspected_on, result, catch_count, pest_code, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                monitor["code"],
                keeper["code"],
                day,
                result,
                catch_count,
                pest,
                notes,
                now_iso(),
            ),
        )
        inspection_id = int(require_row(cursor.lastrowid, "inspection id"))
        store.audit(
            conn,
            actor,
            "pest.inspect",
            "pest_monitor",
            str(monitor["code"]),
            f"{result} by {keeper['code']} on {day}",
        )
    return require_row(
        store.one("SELECT * FROM pest_inspections WHERE id = ?", (inspection_id,)),
        "pest inspection",
    )


def list_inspections(
    store: Store,
    *,
    monitor_code: str | None = None,
    zone_code: str | None = None,
    result: str | None = None,
    pest_code: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if monitor_code is not None:
        clauses.append("i.monitor_code = ?")
        params.append(validate_code(monitor_code, "monitor code"))
    if zone_code is not None:
        clauses.append("m.zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if result is not None:
        clauses.append("i.result = ?")
        params.append(validate_choice(result, INSPECTION_RESULTS, "result"))
    if pest_code is not None:
        clauses.append("i.pest_code = ?")
        params.append(validate_code(pest_code, "pest code"))
    sql = (
        "SELECT i.*, m.zone_code FROM pest_inspections i"
        " JOIN pest_monitors m ON m.code = i.monitor_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY i.inspected_on DESC, i.id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- sightings --------------------------------------------------------------------


def _sighting_row(store: Store, sighting_id: int) -> Row:
    sighting_id = validate_int(sighting_id, "sighting_id", minimum=1)
    row = store.one("SELECT * FROM pest_sightings WHERE id = ?", (sighting_id,))
    if row is None:
        raise NotFoundError(
            f"pest sighting {sighting_id} does not exist",
            code="pest_sighting_not_found",
        )
    return row


def _enrich_sighting(sighting: Row, as_of: str) -> Row:
    if sighting["status"] == "closed":
        sighting["age_days"] = days_between(
            str(sighting["reported_on"]), str(sighting["closed_on"])
        )
        sighting["overdue"] = False
    else:
        sighting["age_days"] = days_between(str(sighting["reported_on"]), as_of)
        window = SIGHTING_RESPONSE_DAYS[str(sighting["severity"])]
        sighting["overdue"] = sighting["age_days"] > window
    return sighting


def report_sighting(
    store: Store,
    actor: str,
    *,
    zone_code: str,
    reported_by: str,
    description: str,
    severity: str = "medium",
    pest_code: str | None = None,
    reported_on: str | None = None,
) -> Row:
    zone = _zone_row(store, zone_code)
    if zone["status"] != "active":
        raise ConflictError(
            f"pest zone {zone['code']} is closed; sightings belong to an"
            " active zone",
            code="zone_closed",
        )
    keeper = _require_active_keeper(store, reported_by, "report pest sightings")
    severity = validate_choice(severity, SEVERITIES, "severity")
    description = validate_text(description, "description", max_len=500)
    day = date_or_today(reported_on, "reported_on")
    pest = None
    if pest_code:
        profile = _profile_row(store, pest_code)
        if profile["status"] != "active":
            raise ConflictError(
                f"pest {profile['code']} is retired and cannot be sighted",
                code="pest_retired",
            )
        pest = str(profile["code"])
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO pest_sightings (zone_code, pest_code, reported_by,"
            " reported_on, severity, description, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"],
                pest,
                keeper["code"],
                day,
                severity,
                description,
                now_iso(),
                now_iso(),
            ),
        )
        sighting_id = int(require_row(cursor.lastrowid, "sighting id"))
        store.audit(
            conn,
            actor,
            "pest.sighting_report",
            "pest_sighting",
            str(sighting_id),
            f"{severity} in {zone['code']}",
        )
    return get_sighting(store, sighting_id, as_of=day)


def get_sighting(store: Store, sighting_id: int, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_sighting(_sighting_row(store, sighting_id), day)


def list_sightings(
    store: Store,
    *,
    zone_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    pest_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SIGHTING_STATUSES, "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, SEVERITIES, "severity"))
    if pest_code is not None:
        clauses.append("pest_code = ?")
        params.append(validate_code(pest_code, "pest code"))
    sql = "SELECT * FROM pest_sightings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY reported_on, id"
    return [_enrich_sighting(row, day) for row in store.all(sql, tuple(params))]


def close_sighting(
    store: Store,
    actor: str,
    sighting_id: int,
    *,
    keeper_code: str,
    resolution: str,
    closed_on: str | None = None,
) -> Row:
    sighting = _sighting_row(store, sighting_id)
    if sighting["status"] == "closed":
        raise ConflictError(
            f"pest sighting {sighting_id} is already closed",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "close pest sightings")
    resolution = validate_text(resolution, "resolution", max_len=500)
    day = date_or_today(closed_on, "closed_on")
    require_not_before(day, str(sighting["reported_on"]), "closed_on", "reported_on")
    if sighting["severity"] in ("high", "critical") and (
        keeper["code"] == sighting["reported_by"]
    ):
        raise ConflictError(
            f"a {sighting['severity']} sighting must be closed by a keeper"
            " other than the one who reported it",
            code="independent_closure_required",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE pest_sightings SET status = 'closed', closed_by = ?,"
            " closed_on = ?, resolution = ?, updated_at = ? WHERE id = ?",
            (keeper["code"], day, resolution, now_iso(), sighting["id"]),
        )
        store.audit(
            conn,
            actor,
            "pest.sighting_close",
            "pest_sighting",
            str(sighting["id"]),
            resolution,
        )
    return get_sighting(store, int(sighting["id"]), as_of=day)


# -- treatments -------------------------------------------------------------------


def record_treatment(
    store: Store,
    actor: str,
    *,
    zone_code: str,
    keeper_code: str,
    method: str,
    treated_on: str | None = None,
    chemical_code: str | None = None,
    sighting_id: int | None = None,
    area_closed: bool = False,
    notes: str = "",
) -> Row:
    zone = _zone_row(store, zone_code)
    if zone["status"] != "active":
        raise ConflictError(
            f"pest zone {zone['code']} is closed and cannot be treated",
            code="zone_closed",
        )
    keeper = _require_active_keeper(store, keeper_code, "treat pest zones")
    method = validate_choice(method, TREATMENT_METHODS, "method")
    day = date_or_today(treated_on, "treated_on")
    notes = optional_text(notes, "notes")

    chemical = None
    if chemical_code:
        if method not in CHEMICAL_METHODS:
            raise ValidationError(
                f"{method} does not use a chemical; do not name one",
                code="chemical_not_allowed",
            )
        code = validate_code(chemical_code, "chemical code")
        row = store.one(
            "SELECT code, hazard_class, status FROM chemicals WHERE code = ?",
            (code,),
        )
        if row is None:
            raise NotFoundError(
                f"chemical {code} does not exist", code="chemical_not_found"
            )
        if row["status"] != "active":
            raise ConflictError(
                f"chemical {code} is retired and cannot be used for pest" " control",
                code="chemical_retired",
            )
        if row["hazard_class"] not in PESTICIDE_HAZARDS:
            raise ValidationError(
                f"a {row['hazard_class']} chemical is not a pesticide;"
                " pest treatments use toxic, environmental or general"
                " chemicals",
                code="not_a_pesticide",
            )
        chemical = str(row["code"])
    elif method in CHEMICAL_REQUIRED:
        raise ValidationError(
            f"{method} must name the chemical used",
            code="chemical_required",
        )

    if method in ("spraying", "fumigation") and zone["sensitivity"] in (
        "animal-area",
        "food-area",
    ):
        if not area_closed:
            raise ConflictError(
                f"{method} a {zone['sensitivity']} needs the area closed"
                " first; pass area_closed once animals and food are out",
                code="area_must_be_closed",
            )
        if zone["exhibit_code"]:
            exhibit = store.one(
                "SELECT status FROM exhibits WHERE code = ?",
                (zone["exhibit_code"],),
            )
            if exhibit and exhibit["status"] == "open":
                raise ConflictError(
                    f"exhibit {zone['exhibit_code']} is open to visitors;"
                    f" {method} waits until it closes",
                    code="exhibit_open",
                )
    if method == "baiting":
        stations = int(
            store.scalar(
                "SELECT COUNT(*) FROM pest_monitors WHERE zone_code = ?"
                " AND kind = 'bait-station' AND status = 'active'",
                (zone["code"],),
            )
            or 0
        )
        if not stations:
            raise ConflictError(
                f"zone {zone['code']} has no active bait station; bait is"
                " only laid in stations, never loose",
                code="no_bait_station",
            )

    sighting = None
    if sighting_id is not None:
        sighting = _sighting_row(store, sighting_id)
        if sighting["zone_code"] != zone["code"]:
            raise ValidationError(
                f"sighting {sighting_id} is in zone"
                f" {sighting['zone_code']}, not {zone['code']}",
                code="sighting_zone_mismatch",
            )
        if sighting["status"] == "closed":
            raise ConflictError(
                f"sighting {sighting_id} is already closed",
                code="invalid_transition",
            )
        require_not_before(
            day, str(sighting["reported_on"]), "treated_on", "reported_on"
        )

    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO pest_treatments (zone_code, keeper_code,"
            " treated_on, method, chemical_code, sighting_id, area_closed,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"],
                keeper["code"],
                day,
                method,
                chemical,
                sighting["id"] if sighting else None,
                1 if area_closed else 0,
                notes,
                now_iso(),
            ),
        )
        treatment_id = int(require_row(cursor.lastrowid, "treatment id"))
        if sighting is not None and sighting["status"] == "open":
            conn.execute(
                "UPDATE pest_sightings SET status = 'actioned',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), sighting["id"]),
            )
        store.audit(
            conn,
            actor,
            "pest.treat",
            "pest_zone",
            str(zone["code"]),
            f"{method} by {keeper['code']} on {day}",
        )
    return require_row(
        store.one("SELECT * FROM pest_treatments WHERE id = ?", (treatment_id,)),
        "pest treatment",
    )


def list_treatments(
    store: Store,
    *,
    zone_code: str | None = None,
    method: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if method is not None:
        clauses.append("method = ?")
        params.append(validate_choice(method, TREATMENT_METHODS, "method"))
    sql = "SELECT * FROM pest_treatments"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY treated_on DESC, id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


# -- due list and report ------------------------------------------------------------


def due_pests(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for monitor in list_monitors(store, status="active", as_of=day):
        if monitor["needs_attention"]:
            due.append(
                {
                    "code": monitor["code"],
                    "kind": "monitor-damaged",
                    "zone_code": monitor["zone_code"],
                    "reason": (
                        f"monitor last seen {monitor['last_result']} on"
                        f" {monitor['last_inspected_on']}"
                    ),
                    "overdue": True,
                }
            )
        elif monitor["overdue"]:
            due.append(
                {
                    "code": monitor["code"],
                    "kind": "monitor-check",
                    "zone_code": monitor["zone_code"],
                    "reason": (
                        f"check was due {monitor['next_due_on']}"
                        f" (every {monitor['check_interval_days']} days)"
                    ),
                    "overdue": True,
                }
            )
    for sighting in list_sightings(store, as_of=day):
        if sighting["status"] == "closed":
            continue
        due.append(
            {
                "code": str(sighting["id"]),
                "kind": "sighting",
                "zone_code": sighting["zone_code"],
                "reason": (
                    f"{sighting['severity']} sighting open"
                    f" {sighting['age_days']} day(s)"
                    f" ({sighting['status']})"
                ),
                "overdue": bool(sighting["overdue"]),
            }
        )
    for zone in list_zones(store, status="active"):
        if zone["unmonitored"]:
            due.append(
                {
                    "code": zone["code"],
                    "kind": "zone-unmonitored",
                    "zone_code": zone["code"],
                    "reason": (f"{zone['sensitivity']} zone has no active monitor"),
                    "overdue": True,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def pest_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    window = require_row(
        store.one(
            "SELECT COUNT(*) AS inspections,"
            " COALESCE(SUM(catch_count), 0) AS catches,"
            " SUM(CASE WHEN result = 'catch' THEN 1 ELSE 0 END)"
            "   AS catch_inspections"
            " FROM pest_inspections"
            " WHERE inspected_on BETWEEN ? AND ?",
            (start, day),
        ),
        "pest report window",
    )
    inspections = int(window["inspections"] or 0)
    catches = int(window["catches"] or 0)
    by_pest = store.all(
        "SELECT pest_code, SUM(catch_count) AS catches"
        " FROM pest_inspections"
        " WHERE result = 'catch' AND inspected_on BETWEEN ? AND ?"
        " GROUP BY pest_code ORDER BY catches DESC, pest_code",
        (start, day),
    )
    by_zone = store.all(
        "SELECT m.zone_code AS zone_code,"
        " COALESCE(SUM(i.catch_count), 0) AS catches,"
        " COUNT(*) AS inspections"
        " FROM pest_inspections i"
        " JOIN pest_monitors m ON m.code = i.monitor_code"
        " WHERE i.inspected_on BETWEEN ? AND ?"
        " GROUP BY m.zone_code ORDER BY catches DESC, m.zone_code",
        (start, day),
    )
    treatments = store.all(
        "SELECT method, COUNT(*) AS treatments FROM pest_treatments"
        " WHERE treated_on BETWEEN ? AND ?"
        " GROUP BY method ORDER BY method",
        (start, day),
    )
    sightings = require_row(
        store.one(
            "SELECT"
            " SUM(CASE WHEN reported_on BETWEEN ? AND ? THEN 1 ELSE 0 END)"
            "   AS reported,"
            " SUM(CASE WHEN closed_on BETWEEN ? AND ? THEN 1 ELSE 0 END)"
            "   AS closed,"
            " SUM(CASE WHEN status != 'closed' THEN 1 ELSE 0 END)"
            "   AS open_now"
            " FROM pest_sightings",
            (start, day, start, day),
        ),
        "pest sighting totals",
    )
    monitors = list_monitors(store, status="active", as_of=day)
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "inspections": inspections,
        "catches": catches,
        "catch_inspections": int(window["catch_inspections"] or 0),
        "catch_rate_percent": percent(
            int(window["catch_inspections"] or 0), inspections
        ),
        "catches_by_pest": by_pest,
        "catches_by_zone": by_zone,
        "treatments_by_method": treatments,
        "sightings_reported": int(sightings["reported"] or 0),
        "sightings_closed": int(sightings["closed"] or 0),
        "sightings_open": int(sightings["open_now"] or 0),
        "active_monitors": len(monitors),
        "overdue_monitors": sum(1 for m in monitors if m["overdue"]),
        "damaged_monitors": sum(1 for m in monitors if m["needs_attention"]),
        "unmonitored_zones": sum(
            1 for z in list_zones(store, status="active") if z["unmonitored"]
        ),
    }
