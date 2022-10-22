"""Effluent and waste: discharge permits, exceedances and manifests.

Everything an aquarium takes in leaves again: backwash water, water
changes, cafe grease, dead stock, spent lamps and chemical drums.
Regulators care about both streams, so Reefly accounts for them:

* Discharge points (sewer, storm drain, sea outfall, reuse) carry
  permit limits -- maximum daily volume and effluent quality bands
  for pH, BOD, suspended solids, ammonia, chlorine and temperature.
  Effluent tests are scored against those limits and every breach
  becomes a tracked exceedance that must be acknowledged and
  resolved with a corrective action, like a water alert.
* Discharge events record actual volumes by source (water change,
  filter backwash, cleaning, storm overflow), optionally tied to
  the tank they came from. A compliance check totals each day
  against the permit's daily cap, because a single over-cap day is
  a breach even when the monthly average looks fine.
* Solid waste leaves in batches by kind (general, recycling,
  organic, hazardous, medical, electronic). Hazardous and medical
  batches cannot be collected without a manifest reference, batch
  status is a state machine, and the report computes the diversion
  rate -- the share of collected weight kept out of landfill.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import exhibits as exhibits_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_range,
    validate_text,
)

POINT_KINDS = ("sewer", "storm", "sea", "reuse")
POINT_STATUSES = ("active", "suspended", "closed")
EVENT_KINDS = ("water-change", "backwash", "cleaning", "storm-overflow", "other")
WASTE_KINDS = ("general", "recycling", "organic", "hazardous", "medical", "electronic")
WASTE_STATUSES = ("stored", "awaiting-collection", "collected", "disposed")
EXCEEDANCE_STATUSES = ("open", "acknowledged", "resolved")
MANIFEST_KINDS = ("hazardous", "medical")
DIVERTED_KINDS = ("recycling", "organic")
# A test value this multiple of its limit is a critical exceedance.
CRITICAL_MULTIPLE = 2.0


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


# -- pure calculations --------------------------------------------------------


def load_kg(volume_litres: float, concentration_mg_l: float) -> float:
    """Pollutant load in kg for a volume at a concentration."""
    return round(volume_litres * concentration_mg_l / 1_000_000.0, 4)


def diversion_rate(rows: list[Row]) -> float:
    """Share of collected/disposed weight diverted from landfill."""
    total = sum(r["weight_kg"] for r in rows)
    diverted = sum(r["weight_kg"] for r in rows if r["kind"] in DIVERTED_KINDS)
    return percent(diverted, total)


def exceedance_severity(value: float, limit: float) -> str:
    if limit > 0 and value >= CRITICAL_MULTIPLE * limit:
        return "critical"
    return "warning"


# -- discharge points -----------------------------------------------------------


def get_point(store: Store, code: str) -> Row:
    code = validate_code(code, "discharge point code")
    row = store.one("SELECT * FROM discharge_points WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"discharge point {code} does not exist", code="point_not_found"
        )
    row = dict(row)
    row["open_exceedances"] = store.scalar(
        "SELECT COUNT(*) FROM effluent_exceedances"
        " WHERE point_code = ? AND status = 'open'",
        (code,),
    )
    latest = store.one(
        "SELECT * FROM effluent_tests WHERE point_code = ?"
        " ORDER BY tested_on DESC, id DESC LIMIT 1",
        (code,),
    )
    row["latest_test"] = latest
    return row


def create_point(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "sewer",
    permit_ref: str = "",
    max_daily_litres: float = 0.0,
    ph_min: float = 6.0,
    ph_max: float = 9.0,
    bod_max_mg_l: float | None = None,
    tss_max_mg_l: float | None = None,
    ammonia_max_mg_l: float | None = None,
    chlorine_max_mg_l: float | None = None,
    temp_max_c: float | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "discharge point code")
    kind = validate_choice(kind, POINT_KINDS, "kind")
    max_daily = validate_float(max_daily_litres, "max_daily_litres", minimum=0.0)
    ph_low, ph_high = validate_range(
        validate_float(ph_min, "ph_min", minimum=0.0, maximum=14.0),
        validate_float(ph_max, "ph_max", minimum=0.0, maximum=14.0),
        "pH",
    )

    def optional_limit(value: float | None, field: str) -> float | None:
        if value is None:
            return None
        return validate_float(value, field, minimum=0.0)

    limits = {
        "bod_max_mg_l": optional_limit(bod_max_mg_l, "bod_max_mg_l"),
        "tss_max_mg_l": optional_limit(tss_max_mg_l, "tss_max_mg_l"),
        "ammonia_max_mg_l": optional_limit(ammonia_max_mg_l, "ammonia_max_mg_l"),
        "chlorine_max_mg_l": optional_limit(chlorine_max_mg_l, "chlorine_max_mg_l"),
        "temp_max_c": (
            validate_float(temp_max_c, "temp_max_c", minimum=0.0, maximum=60.0)
            if temp_max_c is not None
            else None
        ),
    }
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM discharge_points WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"discharge point {code} already exists", code="point_exists"
            )
        conn.execute(
            "INSERT INTO discharge_points (code, name, kind, permit_ref,"
            " max_daily_litres, ph_min, ph_max, bod_max_mg_l, tss_max_mg_l,"
            " ammonia_max_mg_l, chlorine_max_mg_l, temp_max_c, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                optional_text(permit_ref, "permit_ref", max_len=100),
                max_daily,
                ph_low,
                ph_high,
                limits["bod_max_mg_l"],
                limits["tss_max_mg_l"],
                limits["ammonia_max_mg_l"],
                limits["chlorine_max_mg_l"],
                limits["temp_max_c"],
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "discharge_point", code, kind)
    return get_point(store, code)


def list_points(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM discharge_points WHERE 1 = 1"
    params: list[object] = []
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, POINT_KINDS, "kind"))
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, POINT_STATUSES, "status"))
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["open_exceedances"] = store.scalar(
            "SELECT COUNT(*) FROM effluent_exceedances"
            " WHERE point_code = ? AND status = 'open'",
            (row["code"],),
        )
    return rows


def set_point_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    point = get_point(store, code)
    status = validate_choice(status, POINT_STATUSES, "status")
    if point["status"] == status:
        raise ConflictError(
            f"discharge point {point['code']} is already {status}",
            code="point_status_same",
        )
    if status == "closed" and point["open_exceedances"]:
        raise ConflictError(
            f"discharge point {point['code']} has"
            f" {point['open_exceedances']} open exceedance(s); resolve them"
            " before closing the point",
            code="point_open_exceedances",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE discharge_points SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), point["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "discharge_point",
            point["code"],
            f"{point['status']}->{status} {reason}".strip(),
        )
    return get_point(store, point["code"])


# -- effluent tests and exceedances -----------------------------------------------


def _test_exceedances(point: Row, values: Row) -> list[Row]:
    """Score one effluent test against the permit limits; pure."""
    found: list[Row] = []

    def add(parameter: str, value: float, limit: float, severity: str) -> None:
        found.append(
            {
                "parameter": parameter,
                "value": value,
                "limit_value": limit,
                "severity": severity,
                "message": f"{parameter} {value} breaches permit limit {limit}"
                f" at {point['code']}",
            }
        )

    ph = values["ph"]
    if ph is not None and (ph < point["ph_min"] or ph > point["ph_max"]):
        limit = point["ph_min"] if ph < point["ph_min"] else point["ph_max"]
        add("ph", ph, limit, "critical" if abs(ph - limit) >= 1.0 else "warning")
    for parameter, value_key, limit_key in (
        ("bod", "bod_mg_l", "bod_max_mg_l"),
        ("tss", "tss_mg_l", "tss_max_mg_l"),
        ("ammonia", "ammonia_mg_l", "ammonia_max_mg_l"),
        ("chlorine", "chlorine_mg_l", "chlorine_max_mg_l"),
        ("temperature", "temperature_c", "temp_max_c"),
    ):
        value, limit = values[value_key], point[limit_key]
        if value is not None and limit is not None and value > limit:
            add(parameter, value, limit, exceedance_severity(value, limit))
    return found


def record_test(
    store: Store,
    actor: str,
    point_code: str,
    *,
    ph: float | None = None,
    bod_mg_l: float | None = None,
    tss_mg_l: float | None = None,
    ammonia_mg_l: float | None = None,
    chlorine_mg_l: float | None = None,
    temperature_c: float | None = None,
    tested_on: str | None = None,
    notes: str = "",
) -> Row:
    point = get_point(store, point_code)
    if point["status"] == "closed":
        raise ConflictError(
            f"discharge point {point['code']} is closed; tests are not recorded",
            code="point_closed",
        )
    raw = {
        "ph": ph,
        "bod_mg_l": bod_mg_l,
        "tss_mg_l": tss_mg_l,
        "ammonia_mg_l": ammonia_mg_l,
        "chlorine_mg_l": chlorine_mg_l,
        "temperature_c": temperature_c,
    }
    if all(v is None for v in raw.values()):
        raise ValidationError(
            "a test needs at least one measured value", code="test_empty"
        )
    values: Row = {}
    for field, value in raw.items():
        if value is None:
            values[field] = None
        elif field == "ph":
            values[field] = validate_float(value, field, minimum=0.0, maximum=14.0)
        elif field == "temperature_c":
            values[field] = validate_float(value, field, minimum=0.0, maximum=60.0)
        else:
            values[field] = validate_float(value, field, minimum=0.0)
    tested = _date_or_today(tested_on, "tested_on")
    exceedances = _test_exceedances(point, values)
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO effluent_tests (point_code, tested_on, ph, bod_mg_l,"
            " tss_mg_l, ammonia_mg_l, chlorine_mg_l, temperature_c, passed,"
            " tested_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                point["code"],
                tested,
                values["ph"],
                values["bod_mg_l"],
                values["tss_mg_l"],
                values["ammonia_mg_l"],
                values["chlorine_mg_l"],
                values["temperature_c"],
                0 if exceedances else 1,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        test_id = int(cur.lastrowid or 0)
        for item in exceedances:
            conn.execute(
                "INSERT INTO effluent_exceedances (test_id, point_code, parameter,"
                " value, limit_value, severity, message, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    test_id,
                    point["code"],
                    item["parameter"],
                    item["value"],
                    item["limit_value"],
                    item["severity"],
                    item["message"],
                    now,
                ),
            )
        store.audit(
            conn,
            actor,
            "test",
            "discharge_point",
            point["code"],
            f"{tested} exceedances={len(exceedances)}",
        )
    row = store.one("SELECT * FROM effluent_tests WHERE id = ?", (test_id,))
    assert row is not None  # noqa: S101 - just inserted
    row["exceedances"] = store.all(
        "SELECT * FROM effluent_exceedances WHERE test_id = ? ORDER BY id", (test_id,)
    )
    return row


def list_tests(
    store: Store, *, point_code: str | None = None, limit: int = 100
) -> list[Row]:
    sql = "SELECT * FROM effluent_tests WHERE 1 = 1"
    params: list[object] = []
    if point_code:
        sql += " AND point_code = ?"
        params.append(get_point(store, point_code)["code"])
    sql += " ORDER BY tested_on DESC, id DESC LIMIT ?"
    params.append(validate_int(limit, "limit", minimum=1, maximum=1000))
    return store.all(sql, tuple(params))


def list_exceedances(
    store: Store, *, point_code: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM effluent_exceedances WHERE 1 = 1"
    params: list[object] = []
    if point_code:
        sql += " AND point_code = ?"
        params.append(get_point(store, point_code)["code"])
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, EXCEEDANCE_STATUSES, "status"))
    sql += " ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, id DESC"
    return store.all(sql, tuple(params))


def _get_exceedance(store: Store, exceedance_id: int) -> Row:
    row = store.one("SELECT * FROM effluent_exceedances WHERE id = ?", (exceedance_id,))
    if row is None:
        raise NotFoundError(
            f"exceedance {exceedance_id} does not exist", code="exceedance_not_found"
        )
    return row


def acknowledge_exceedance(store: Store, actor: str, exceedance_id: int) -> Row:
    item = _get_exceedance(store, exceedance_id)
    if item["status"] != "open":
        raise ConflictError(
            f"exceedance {exceedance_id} is {item['status']}, not open",
            code="exceedance_not_open",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE effluent_exceedances SET status = 'acknowledged',"
            " acknowledged_by = ?, acknowledged_at = ? WHERE id = ?",
            (actor, now_iso(), exceedance_id),
        )
        store.audit(
            conn,
            actor,
            "acknowledge",
            "effluent_exceedance",
            str(exceedance_id),
            item["parameter"],
        )
    return _get_exceedance(store, exceedance_id)


def resolve_exceedance(
    store: Store, actor: str, exceedance_id: int, *, resolution: str
) -> Row:
    item = _get_exceedance(store, exceedance_id)
    if item["status"] == "resolved":
        raise ConflictError(
            f"exceedance {exceedance_id} is already resolved",
            code="exceedance_resolved",
        )
    resolution = validate_text(resolution, "resolution", max_len=500)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE effluent_exceedances SET status = 'resolved', resolved_by = ?,"
            " resolved_at = ?, resolution = ? WHERE id = ?",
            (actor, now_iso(), resolution, exceedance_id),
        )
        store.audit(
            conn,
            actor,
            "resolve",
            "effluent_exceedance",
            str(exceedance_id),
            resolution,
        )
    return _get_exceedance(store, exceedance_id)


# -- discharge events and compliance -----------------------------------------------


def record_discharge(
    store: Store,
    actor: str,
    point_code: str,
    *,
    volume_litres: float,
    kind: str = "water-change",
    tank_code: str | None = None,
    discharged_on: str | None = None,
    notes: str = "",
) -> Row:
    point = get_point(store, point_code)
    if point["status"] != "active":
        raise ConflictError(
            f"discharge point {point['code']} is {point['status']};"
            " discharge is not permitted",
            code="point_not_active",
        )
    kind = validate_choice(kind, EVENT_KINDS, "kind")
    volume = validate_float(volume_litres, "volume_litres", minimum=0.1)
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    if tank is not None and volume > tank["volume_litres"]:
        raise ValidationError(
            f"discharge {volume} L exceeds tank {tank['code']}"
            f" volume {tank['volume_litres']} L",
            code="discharge_exceeds_tank",
        )
    discharged = _date_or_today(discharged_on, "discharged_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO discharge_events (point_code, discharged_on, kind,"
            " volume_litres, tank_code, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                point["code"],
                discharged,
                kind,
                volume,
                tank["code"] if tank else None,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        event_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "discharge",
            "discharge_point",
            point["code"],
            f"{discharged} {kind} {volume}L",
        )
    row = store.one("SELECT * FROM discharge_events WHERE id = ?", (event_id,))
    assert row is not None  # noqa: S101 - just inserted
    day_total = store.scalar(
        "SELECT COALESCE(SUM(volume_litres), 0) FROM discharge_events"
        " WHERE point_code = ? AND discharged_on = ?",
        (point["code"], discharged),
    )
    row["day_total_litres"] = round(day_total, 1)
    row["over_daily_cap"] = bool(
        point["max_daily_litres"] and day_total > point["max_daily_litres"]
    )
    return row


def compliance_check(
    store: Store,
    point_code: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> Row:
    """Daily totals against the permit cap plus test pass rate."""
    point = get_point(store, point_code)
    end = _date_or_today(date_to, "to")
    start = (
        parse_date(date_from, "from")
        if date_from
        else (date.fromisoformat(end) - timedelta(days=29)).isoformat()
    )
    if start > end:
        raise ValidationError("from must not be after to", code="invalid_range")
    daily = store.all(
        "SELECT discharged_on AS day, SUM(volume_litres) AS litres,"
        " COUNT(*) AS events FROM discharge_events"
        " WHERE point_code = ? AND discharged_on BETWEEN ? AND ?"
        " GROUP BY discharged_on ORDER BY discharged_on",
        (point["code"], start, end),
    )
    for row in daily:
        row["litres"] = round(row["litres"], 1)
        row["over_cap"] = bool(
            point["max_daily_litres"] and row["litres"] > point["max_daily_litres"]
        )
    tests = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(passed), 0) AS passed"
        " FROM effluent_tests WHERE point_code = ? AND tested_on BETWEEN ? AND ?",
        (point["code"], start, end),
    )
    assert tests is not None  # noqa: S101 - aggregate always returns a row
    by_kind = store.all(
        "SELECT kind, SUM(volume_litres) AS litres, COUNT(*) AS events"
        " FROM discharge_events WHERE point_code = ?"
        " AND discharged_on BETWEEN ? AND ? GROUP BY kind ORDER BY litres DESC",
        (point["code"], start, end),
    )
    total = round(sum(r["litres"] for r in daily), 1)
    over_days = [r for r in daily if r["over_cap"]]
    return {
        "point_code": point["code"],
        "permit_ref": point["permit_ref"],
        "from": start,
        "to": end,
        "max_daily_litres": point["max_daily_litres"],
        "total_litres": total,
        "discharge_days": len(daily),
        "over_cap_days": over_days,
        "daily": daily,
        "by_kind": by_kind,
        "tests": tests["n"],
        "tests_passed": tests["passed"],
        "test_pass_percent": percent(tests["passed"], tests["n"]),
        "open_exceedances": point["open_exceedances"],
        "compliant": not over_days and point["open_exceedances"] == 0,
    }


# -- solid waste ---------------------------------------------------------------------


def get_batch(store: Store, code: str) -> Row:
    code = validate_code(code, "waste batch code")
    row = store.one("SELECT * FROM waste_batches WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"waste batch {code} does not exist", code="batch_not_found"
        )
    return row


def create_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    weight_kg: float,
    exhibit_code: str | None = None,
    generated_on: str | None = None,
    contractor: str = "",
    manifest_ref: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "waste batch code")
    kind = validate_choice(kind, WASTE_KINDS, "kind")
    weight = validate_float(weight_kg, "weight_kg", minimum=0.01)
    exhibit = exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
    generated = _date_or_today(generated_on, "generated_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM waste_batches WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"waste batch {code} already exists", code="batch_exists"
            )
        conn.execute(
            "INSERT INTO waste_batches (code, kind, weight_kg, exhibit_code,"
            " generated_on, contractor, manifest_ref, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                weight,
                exhibit["code"] if exhibit else None,
                generated,
                optional_text(contractor, "contractor", max_len=100),
                optional_text(manifest_ref, "manifest_ref", max_len=100),
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "waste_batch", code, kind)
    return get_batch(store, code)


def list_batches(
    store: Store, *, kind: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM waste_batches WHERE 1 = 1"
    params: list[object] = []
    if kind:
        sql += " AND kind = ?"
        params.append(validate_choice(kind, WASTE_KINDS, "kind"))
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, WASTE_STATUSES, "status"))
    sql += " ORDER BY generated_on, code"
    return store.all(sql, tuple(params))


def advance_batch(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    contractor: str | None = None,
    manifest_ref: str | None = None,
    cost: str | None = None,
) -> Row:
    """Move a batch one step: stored -> awaiting -> collected -> disposed."""
    batch = get_batch(store, code)
    if batch["status"] == "disposed":
        raise ConflictError(
            f"waste batch {batch['code']} is already disposed", code="batch_disposed"
        )
    next_status = WASTE_STATUSES[WASTE_STATUSES.index(batch["status"]) + 1]
    when = _date_or_today(on, "on")
    if when < batch["generated_on"]:
        raise ValidationError(
            "on is before the batch was generated", code="batch_date_order"
        )
    manifest = manifest_ref if manifest_ref is not None else batch["manifest_ref"]
    if next_status == "collected" and batch["kind"] in MANIFEST_KINDS and not manifest:
        raise ValidationError(
            f"{batch['kind']} waste cannot be collected without a manifest"
            " reference",
            code="manifest_required",
        )
    contractor_name = contractor if contractor is not None else batch["contractor"]
    if next_status == "collected" and not contractor_name:
        raise ValidationError(
            "collection needs a contractor name", code="contractor_required"
        )
    cost_cents = batch["cost_cents"]
    if cost is not None:
        cost_cents = parse_money_cents(cost, "cost")
        if cost_cents < 0:
            raise ValidationError("cost must not be negative", code="invalid_money")
    date_column = {
        "awaiting-collection": None,
        "collected": "collected_on",
        "disposed": "disposed_on",
    }[next_status]
    with store.mutate(actor) as conn:
        if date_column:
            conn.execute(
                f"UPDATE waste_batches SET status = ?, {date_column} = ?,"  # noqa: S608
                " contractor = ?, manifest_ref = ?, cost_cents = ?,"
                " updated_at = ? WHERE code = ?",
                (
                    next_status,
                    when,
                    contractor_name,
                    manifest,
                    cost_cents,
                    now_iso(),
                    batch["code"],
                ),
            )
        else:
            conn.execute(
                "UPDATE waste_batches SET status = ?, contractor = ?,"
                " manifest_ref = ?, cost_cents = ?, updated_at = ? WHERE code = ?",
                (
                    next_status,
                    contractor_name,
                    manifest,
                    cost_cents,
                    now_iso(),
                    batch["code"],
                ),
            )
        store.audit(
            conn,
            actor,
            "advance",
            "waste_batch",
            batch["code"],
            f"{batch['status']}->{next_status}",
        )
    return get_batch(store, batch["code"])


def stored_too_long(
    store: Store, *, as_of: str | None = None, max_days: int = 30
) -> list[Row]:
    """Batches still on site past the storage limit (hazardous: 90d law
    in many jurisdictions, but the site limit here is configurable)."""
    as_of = _date_or_today(as_of, "as_of")
    limit = validate_int(max_days, "max_days", minimum=1)
    rows = store.all(
        "SELECT * FROM waste_batches WHERE status IN ('stored', 'awaiting-collection')"
        " ORDER BY generated_on, code"
    )
    overdue: list[Row] = []
    for row in rows:
        age = (date.fromisoformat(as_of) - date.fromisoformat(row["generated_on"])).days
        if age > limit:
            row = dict(row)
            row["age_days"] = age
            overdue.append(row)
    return overdue


# -- report ---------------------------------------------------------------------------


def effluent_report(store: Store, *, as_of: str | None = None, days: int = 30) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=366)
    start = (date.fromisoformat(as_of) - timedelta(days=days - 1)).isoformat()
    points = list_points(store)
    compliance = [
        compliance_check(store, p["code"], date_from=start, date_to=as_of)
        for p in points
    ]
    collected = store.all(
        "SELECT * FROM waste_batches WHERE status IN ('collected', 'disposed')"
        " AND COALESCE(collected_on, generated_on) BETWEEN ? AND ?",
        (start, as_of),
    )
    by_kind: dict[str, Row] = {}
    for row in collected:
        entry = by_kind.setdefault(
            row["kind"],
            {"kind": row["kind"], "batches": 0, "weight_kg": 0.0, "cost_cents": 0},
        )
        entry["batches"] += 1
        entry["weight_kg"] = round(entry["weight_kg"] + row["weight_kg"], 2)
        entry["cost_cents"] += row["cost_cents"]
    return {
        "as_of": as_of,
        "days": days,
        "from": start,
        "point_count": len(points),
        "total_discharge_litres": round(sum(c["total_litres"] for c in compliance), 1),
        "non_compliant_points": [
            c["point_code"] for c in compliance if not c["compliant"]
        ],
        "open_exceedances": sum(p["open_exceedances"] for p in points),
        "compliance": compliance,
        "waste_collected_batches": len(collected),
        "waste_collected_kg": round(sum(r["weight_kg"] for r in collected), 2),
        "waste_by_kind": sorted(by_kind.values(), key=lambda r: r["kind"]),
        "diversion_percent": diversion_rate(collected),
        "waste_cost_cents": sum(r["cost_cents"] for r in collected),
        "stored_too_long": [r["code"] for r in stored_too_long(store, as_of=as_of)],
    }
