"""Fire and life safety: assets, inspections, defects, impairments.

Extinguishers, detectors, alarm panels, sprinklers, emergency
lights, fire doors, hydrants and defibrillators only protect
people and animals if they are inspected on schedule and their
failures are tracked to repair -- a red box on the wall is not a
control, a serviced red box with a gauge in the green is:

* **Every asset has an inspection interval by kind** (weekly alarm
  panel checks, monthly emergency-light flick tests, annual
  extinguisher service) and the due list names what is overdue,
  what consumable (AED pads, extinguisher charge) expires soon,
  and which exhibits have no in-service extinguisher, detector or
  emergency light at all.
* **Inspections judge readings, not just opinions.** An
  extinguisher gauge outside its pressure band, an emergency
  light that dies before sixty minutes, an AED battery under
  eighty percent -- each forces a fail verdict whatever the
  inspector ticked, and a fail impairs the asset and opens a
  defect that must be rectified.
* **Defects carry severity.** A critical defect takes the asset
  out of service; rectifying it is not enough on its own -- a
  passing re-inspection after the repair is what returns it,
  so "fixed" is verified, not asserted.
* **Impairments are declared, not discovered.** Taking a sprinkler
  zone, alarm panel or detector loop out of service records why,
  who stands the fire watch meanwhile, and when it was restored;
  an impairment left open past a day is escalated on the due list
  because buildings burn during maintenance, not despite it.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

KINDS = (
    "extinguisher",
    "detector",
    "alarm-panel",
    "sprinkler-zone",
    "emergency-light",
    "fire-door",
    "hose-reel",
    "hydrant",
    "smoke-vent",
    "aed",
)
STATUSES = ("in-service", "impaired", "out-of-service", "decommissioned")
SEVERITIES = ("minor", "major", "critical")
#: Default inspection interval in days, by asset kind.
DEFAULT_INTERVAL_DAYS = {
    "extinguisher": 30,
    "detector": 90,
    "alarm-panel": 7,
    "sprinkler-zone": 90,
    "emergency-light": 30,
    "fire-door": 90,
    "hose-reel": 180,
    "hydrant": 180,
    "smoke-vent": 180,
    "aed": 30,
}
#: (label, low, high) for the numeric reading an inspection may carry.
READING_BANDS: dict[str, tuple[str, float, float]] = {
    "extinguisher": ("gauge pressure bar", 9.0, 15.0),
    "emergency-light": ("minutes lit on battery", 60.0, 600.0),
    "aed": ("battery percent", 80.0, 100.0),
    "hydrant": ("static pressure bar", 2.0, 12.0),
    "sprinkler-zone": ("gauge pressure bar", 3.0, 12.0),
}
#: Kinds whose impairment demands a named fire watch.
FIRE_WATCH_KINDS = ("alarm-panel", "sprinkler-zone", "detector")
#: Kinds every public exhibit is expected to have in service.
COVERAGE_KINDS = ("extinguisher", "detector", "emergency-light")
CONSUMABLE_WARNING_DAYS = 60
IMPAIRMENT_ESCALATION_DAYS = 1


def reading_in_band(kind: str, reading: float | None) -> bool | None:
    """True/False against the kind's band; None when unmeasured."""
    band = READING_BANDS.get(kind)
    if band is None or reading is None:
        return None
    _label, low, high = band
    return low <= reading <= high


def inspection_verdict(
    kind: str, inspector_result: str, reading: float | None, defects: int
) -> str:
    """Fail if the inspector, the reading, or a defect says so."""
    if inspector_result == "fail" or defects > 0:
        return "fail"
    if reading_in_band(kind, reading) is False:
        return "fail"
    return "pass"


def _asset_row(store: Store, code: str) -> Row:
    code = validate_code(code, "asset code")
    row = store.one("SELECT * FROM fire_assets WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"fire asset {code} does not exist", code="fire_asset_not_found"
        )
    return row


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["next_inspection_due_on"] = add_days(
        str(row["last_inspected_on"]), int(row["interval_days"])
    )
    row["inspection_overdue_days"] = max(
        0, days_between(str(row["next_inspection_due_on"]), day)
    )
    row["open_defects"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM fire_defects"
            " WHERE asset_code = ? AND status = 'open'",
            (row["code"],),
        )
        or 0
    )
    row["open_critical_defects"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM fire_defects WHERE asset_code = ?"
            " AND status = 'open' AND severity = 'critical'",
            (row["code"],),
        )
        or 0
    )
    row["open_impairment"] = store.one(
        "SELECT id, started_on, reason, fire_watch_by"
        " FROM fire_impairments WHERE asset_code = ?"
        " AND restored_on IS NULL",
        (row["code"],),
    )
    latest = store.one(
        "SELECT inspected_on, verdict FROM fire_inspections"
        " WHERE asset_code = ? ORDER BY inspected_on DESC, id DESC"
        " LIMIT 1",
        (row["code"],),
    )
    row["last_verdict"] = latest["verdict"] if latest else None
    return row


def get_asset(store: Store, code: str, *, as_of: str | None = None) -> Row:
    result = _decorate(store, _asset_row(store, code), as_of=as_of)
    result["inspections"] = list_inspections(store, code)
    result["defects"] = list_defects(store, asset_code=code)
    result["impairments"] = list_impairments(store, asset_code=code)
    return result


def create_asset(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    exhibit_code: str | None = None,
    location: str = "",
    spec: str = "",
    installed_on: str | None = None,
    last_inspected_on: str | None = None,
    interval_days: int | None = None,
    consumable_expires_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "asset code")
    kind = validate_choice(kind, KINDS, "kind")
    location = validate_text(location, "location") if location else ""
    spec = optional_text(spec, "spec")
    installed = date_or_today(installed_on, "installed_on")
    inspected = date_or_today(last_inspected_on or installed, "last_inspected_on")
    for label, day in (
        ("installed_on", installed),
        ("last_inspected_on", inspected),
    ):
        if day > today_iso():
            raise ValidationError(
                f"{label} cannot be in the future", code="date_in_future"
            )
    interval = validate_int(
        interval_days if interval_days is not None else DEFAULT_INTERVAL_DAYS[kind],
        "interval_days",
        minimum=1,
        maximum=3650,
    )
    consumable = (
        date_or_today(consumable_expires_on, "consumable_expires_on")
        if consumable_expires_on
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM fire_assets WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"fire asset {code} already exists",
                code="fire_asset_exists",
            )
        exhibit = None
        if exhibit_code is not None:
            exhibit = validate_code(exhibit_code, "exhibit code")
            if not conn.execute(
                "SELECT code FROM exhibits WHERE code = ?", (exhibit,)
            ).fetchone():
                raise NotFoundError(
                    f"exhibit {exhibit} does not exist",
                    code="exhibit_not_found",
                )
        conn.execute(
            "INSERT INTO fire_assets (code, kind, exhibit_code,"
            " location, spec, status, installed_on, last_inspected_on,"
            " interval_days, consumable_expires_on, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, 'in-service', ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                exhibit,
                location,
                spec,
                installed,
                inspected,
                interval,
                consumable,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "fire_asset_registered",
            "fire-asset",
            code,
            f"{kind} at {location or exhibit or 'site'}"
            f" inspected every {interval} days",
        )
    return get_asset(store, code)


def list_assets(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM fire_assets{where} ORDER BY kind, code",  # noqa: S608
        tuple(params),
    )
    return [_decorate(store, row, as_of=as_of) for row in rows]


def decommission_asset(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        asset = _asset_row(store, code)
        if asset["status"] == "decommissioned":
            raise ConflictError(
                f"fire asset {asset['code']} is already decommissioned",
                code="status_unchanged",
            )
        open_items = int(
            conn.execute(
                "SELECT (SELECT COUNT(*) FROM fire_defects"
                " WHERE asset_code = ? AND status = 'open')"
                " + (SELECT COUNT(*) FROM fire_impairments"
                " WHERE asset_code = ? AND restored_on IS NULL)",
                (asset["code"], asset["code"]),
            ).fetchone()[0]
        )
        if open_items:
            raise ConflictError(
                f"fire asset {asset['code']} has open defects or an"
                " impairment; close those before decommissioning",
                code="open_items_block_decommission",
            )
        conn.execute(
            "UPDATE fire_assets SET status = 'decommissioned',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), asset["code"]),
        )
        store.audit(
            conn,
            actor,
            "fire_asset_decommissioned",
            "fire-asset",
            str(asset["code"]),
            reason,
        )
    return get_asset(store, code)


def record_inspection(
    store: Store,
    actor: str,
    asset_code: str,
    *,
    inspector: str,
    result: str = "pass",
    reading: float | None = None,
    defects_found: int = 0,
    defect_severity: str = "major",
    defect_description: str = "",
    on: str | None = None,
    notes: str = "",
) -> Row:
    inspector = validate_text(inspector, "inspector", max_len=100)
    result = validate_choice(result, ("pass", "fail"), "result")
    reading_value = (
        validate_float(reading, "reading", minimum=0, maximum=100_000)
        if reading is not None
        else None
    )
    defects = validate_int(defects_found, "defects_found", minimum=0, maximum=100)
    severity = validate_choice(defect_severity, SEVERITIES, "defect_severity")
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        asset = _asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise ConflictError(
                f"fire asset {asset['code']} is decommissioned;"
                " it cannot be inspected back into service",
                code="asset_decommissioned",
            )
        if day < str(asset["installed_on"]):
            raise ValidationError(
                "inspection predates installation",
                code="date_before_install",
            )
        verdict = inspection_verdict(str(asset["kind"]), result, reading_value, defects)
        cursor = conn.execute(
            "INSERT INTO fire_inspections (asset_code, inspected_on,"
            " inspector, inspector_result, reading, defects_found,"
            " verdict, notes, created_at) VALUES (?, ?, ?, ?, ?, ?,"
            " ?, ?, ?)",
            (
                asset["code"],
                day,
                inspector,
                result,
                reading_value,
                defects,
                verdict,
                notes,
                now_iso(),
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        defect_id = None
        if verdict == "fail":
            description = defect_description.strip() or (
                f"failed inspection on {day}"
                + (
                    f": reading {reading_value:g} outside"
                    f" {READING_BANDS[str(asset['kind'])][0]} band"
                    if reading_in_band(str(asset["kind"]), reading_value) is False
                    else ""
                )
            )
            cursor = conn.execute(
                "INSERT INTO fire_defects (asset_code, inspection_id,"
                " opened_on, severity, description, status,"
                " rectified_on, rectified_by, rectification, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, 'open', NULL,"
                " NULL, '', ?, ?)",
                (
                    asset["code"],
                    inspection_id,
                    day,
                    severity,
                    description,
                    now_iso(),
                    now_iso(),
                ),
            )
            defect_id = int(cursor.lastrowid or 0)
            new_status = "out-of-service" if severity == "critical" else "impaired"
            if asset["status"] == "out-of-service":
                new_status = "out-of-service"
            conn.execute(
                "UPDATE fire_assets SET status = ?,"
                " last_inspected_on = ?, updated_at = ? WHERE code = ?",
                (new_status, day, now_iso(), asset["code"]),
            )
        else:
            # A pass returns an impaired/out-of-service asset only
            # when no open defect remains against it.
            open_defects = int(
                conn.execute(
                    "SELECT COUNT(*) FROM fire_defects"
                    " WHERE asset_code = ? AND status = 'open'",
                    (asset["code"],),
                ).fetchone()[0]
            )
            open_impairment = conn.execute(
                "SELECT id FROM fire_impairments WHERE asset_code = ?"
                " AND restored_on IS NULL",
                (asset["code"],),
            ).fetchone()
            new_status = str(asset["status"])
            if open_defects == 0 and open_impairment is None:
                new_status = "in-service"
            elif open_impairment is not None and new_status == "in-service":
                new_status = "impaired"
            conn.execute(
                "UPDATE fire_assets SET status = ?,"
                " last_inspected_on = ?, updated_at = ? WHERE code = ?",
                (new_status, day, now_iso(), asset["code"]),
            )
        store.audit(
            conn,
            actor,
            "fire_inspection",
            "fire-asset",
            str(asset["code"]),
            f"inspection {verdict} by {inspector}"
            + (f", defect {defect_id} opened" if defect_id else ""),
        )
    row = store.one("SELECT * FROM fire_inspections WHERE id = ?", (inspection_id,))
    result_row = dict(row) if row else {}
    result_row["defect_id"] = defect_id
    result_row["asset_status"] = _asset_row(store, asset_code)["status"]
    return result_row


def list_inspections(store: Store, asset_code: str, *, limit: int = 50) -> list[Row]:
    asset = _asset_row(store, asset_code)
    return store.all(
        "SELECT * FROM fire_inspections WHERE asset_code = ?"
        " ORDER BY inspected_on DESC, id DESC LIMIT ?",
        (asset["code"], validate_int(limit, "limit", minimum=1, maximum=1000)),
    )


def list_defects(
    store: Store,
    *,
    asset_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if asset_code is not None:
        clauses.append("asset_code = ?")
        params.append(validate_code(asset_code, "asset code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ("open", "rectified"), "status"))
    if severity is not None:
        clauses.append("severity = ?")
        params.append(validate_choice(severity, SEVERITIES, "severity"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM fire_defects{where}"  # noqa: S608
        " ORDER BY opened_on, id",
        tuple(params),
    )


def rectify_defect(
    store: Store,
    actor: str,
    defect_id: int,
    *,
    rectified_by: str,
    rectification: str,
    on: str | None = None,
) -> Row:
    rectified_by = validate_text(rectified_by, "rectified_by", max_len=100)
    rectification = validate_text(rectification, "rectification")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM fire_defects WHERE id = ?",
            (validate_int(defect_id, "defect_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"defect {defect_id} does not exist",
                code="defect_not_found",
            )
        if row["status"] != "open":
            raise ConflictError(
                f"defect {defect_id} is already rectified",
                code="defect_already_rectified",
            )
        if day < str(row["opened_on"]):
            raise ValidationError(
                "rectification predates the defect",
                code="date_before_defect",
            )
        conn.execute(
            "UPDATE fire_defects SET status = 'rectified',"
            " rectified_on = ?, rectified_by = ?, rectification = ?,"
            " updated_at = ? WHERE id = ?",
            (day, rectified_by, rectification, now_iso(), defect_id),
        )
        store.audit(
            conn,
            actor,
            "fire_defect_rectified",
            "fire-asset",
            str(row["asset_code"]),
            f"defect {defect_id} ({row['severity']}) rectified:"
            f" {rectification}"
            + (
                "; re-inspection required before return to service"
                if row["severity"] == "critical"
                else ""
            ),
        )
    result = store.one("SELECT * FROM fire_defects WHERE id = ?", (defect_id,))
    return dict(result) if result else {}


def impair_asset(
    store: Store,
    actor: str,
    asset_code: str,
    *,
    reason: str,
    fire_watch_by: str = "",
    on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason")
    fire_watch_by = optional_text(fire_watch_by, "fire_watch_by", max_len=100)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        asset = _asset_row(store, asset_code)
        if asset["status"] in ("decommissioned", "out-of-service"):
            raise ConflictError(
                f"fire asset {asset['code']} is {asset['status']};"
                " it cannot be impaired",
                code="asset_not_impairable",
            )
        if conn.execute(
            "SELECT id FROM fire_impairments WHERE asset_code = ?"
            " AND restored_on IS NULL",
            (asset["code"],),
        ).fetchone():
            raise ConflictError(
                f"fire asset {asset['code']} is already impaired",
                code="already_impaired",
            )
        if asset["kind"] in FIRE_WATCH_KINDS and not fire_watch_by:
            raise ValidationError(
                f"impairing a {asset['kind']} needs a named fire"
                " watch for the duration",
                code="fire_watch_required",
            )
        cursor = conn.execute(
            "INSERT INTO fire_impairments (asset_code, started_on,"
            " reason, fire_watch_by, restored_on, restored_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, NULL, NULL, '', ?)",
            (asset["code"], day, reason, fire_watch_by, now_iso()),
        )
        impairment_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE fire_assets SET status = 'impaired',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), asset["code"]),
        )
        store.audit(
            conn,
            actor,
            "fire_asset_impaired",
            "fire-asset",
            str(asset["code"]),
            f"impaired: {reason}"
            + (f"; fire watch {fire_watch_by}" if fire_watch_by else ""),
        )
    row = store.one("SELECT * FROM fire_impairments WHERE id = ?", (impairment_id,))
    return dict(row) if row else {}


def restore_asset(
    store: Store,
    actor: str,
    asset_code: str,
    *,
    restored_by: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    restored_by = validate_text(restored_by, "restored_by", max_len=100)
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        asset = _asset_row(store, asset_code)
        impairment = conn.execute(
            "SELECT * FROM fire_impairments WHERE asset_code = ?"
            " AND restored_on IS NULL",
            (asset["code"],),
        ).fetchone()
        if impairment is None:
            raise ConflictError(
                f"fire asset {asset['code']} has no open impairment",
                code="not_impaired",
            )
        if day < str(impairment["started_on"]):
            raise ValidationError(
                "restoration predates the impairment",
                code="date_before_impairment",
            )
        conn.execute(
            "UPDATE fire_impairments SET restored_on = ?,"
            " restored_by = ?, notes = ? WHERE id = ?",
            (day, restored_by, notes, impairment["id"]),
        )
        open_defects = int(
            conn.execute(
                "SELECT COUNT(*) FROM fire_defects WHERE asset_code = ?"
                " AND status = 'open'",
                (asset["code"],),
            ).fetchone()[0]
        )
        critical = int(
            conn.execute(
                "SELECT COUNT(*) FROM fire_defects WHERE asset_code = ?"
                " AND status = 'open' AND severity = 'critical'",
                (asset["code"],),
            ).fetchone()[0]
        )
        new_status = (
            "out-of-service"
            if critical
            else "impaired"
            if open_defects
            else "in-service"
        )
        conn.execute(
            "UPDATE fire_assets SET status = ?, updated_at = ?" " WHERE code = ?",
            (new_status, now_iso(), asset["code"]),
        )
        store.audit(
            conn,
            actor,
            "fire_asset_restored",
            "fire-asset",
            str(asset["code"]),
            f"impairment restored by {restored_by} after"
            f" {days_between(str(impairment['started_on']), day)}"
            " day(s)",
        )
    return get_asset(store, asset_code)


def list_impairments(
    store: Store, *, asset_code: str | None = None, open_only: bool = False
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if asset_code is not None:
        clauses.append("asset_code = ?")
        params.append(validate_code(asset_code, "asset code"))
    if open_only:
        clauses.append("restored_on IS NULL")
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return store.all(
        f"SELECT * FROM fire_impairments{where}"  # noqa: S608
        " ORDER BY started_on, id",
        tuple(params),
    )


def coverage(store: Store) -> list[Row]:
    """Per-exhibit in-service counts and missing coverage kinds."""
    exhibits = store.all("SELECT code, name FROM exhibits ORDER BY code")
    result: list[Row] = []
    for exhibit in exhibits:
        counts = {
            kind: int(
                store.scalar(
                    "SELECT COUNT(*) FROM fire_assets"
                    " WHERE exhibit_code = ? AND kind = ?"
                    " AND status = 'in-service'",
                    (exhibit["code"], kind),
                )
                or 0
            )
            for kind in KINDS
        }
        missing = [kind for kind in COVERAGE_KINDS if counts[kind] == 0]
        result.append(
            {
                "exhibit_code": exhibit["code"],
                "exhibit_name": exhibit["name"],
                "in_service_by_kind": {kind: n for kind, n in counts.items() if n},
                "missing_coverage": missing,
            }
        )
    return result


def fire_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    assets = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM fire_assets WHERE status != 'decommissioned'"
            " ORDER BY code"
        )
    ]
    overdue = [a for a in assets if int(a["inspection_overdue_days"]) > 0]
    due_soon = [
        a
        for a in assets
        if 0 <= days_between(day, str(a["next_inspection_due_on"])) <= 7
    ]
    consumables = [
        a
        for a in assets
        if a["consumable_expires_on"]
        and days_between(day, str(a["consumable_expires_on"]))
        <= CONSUMABLE_WARNING_DAYS
    ]
    impairments = []
    for row in list_impairments(store, open_only=True):
        entry = dict(row)
        entry["days_open"] = days_between(str(row["started_on"]), day)
        entry["escalated"] = entry["days_open"] > IMPAIRMENT_ESCALATION_DAYS
        impairments.append(entry)
    return {
        "as_of": day,
        "overdue_inspections": overdue,
        "due_within_week": due_soon,
        "consumables_expiring": consumables,
        "open_critical_defects": list_defects(
            store, status="open", severity="critical"
        ),
        "open_impairments": impairments,
        "coverage_gaps": [
            entry for entry in coverage(store) if entry["missing_coverage"]
        ],
    }


def fire_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_status = {
        str(row["status"]): int(row["n"])
        for row in store.all(
            "SELECT status, COUNT(*) AS n FROM fire_assets GROUP BY status"
        )
    }
    inspections = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(verdict = 'fail'), 0) AS failures"
        " FROM fire_inspections"
    )
    rectified = store.all(
        "SELECT opened_on, rectified_on FROM fire_defects" " WHERE status = 'rectified'"
    )
    mean_days = (
        round(
            sum(
                days_between(str(r["opened_on"]), str(r["rectified_on"]))
                for r in rectified
            )
            / len(rectified),
            2,
        )
        if rectified
        else None
    )
    due = fire_due(store, as_of=day)
    total = int(inspections["total"]) if inspections else 0
    failures = int(inspections["failures"]) if inspections else 0
    return {
        "as_of": day,
        "assets_by_status": by_status,
        "inspections": total,
        "inspection_failures": failures,
        "inspection_pass_rate_percent": (
            round((total - failures) / total * 100.0, 2) if total else None
        ),
        "open_defects": len(list_defects(store, status="open")),
        "mean_days_to_rectify": mean_days,
        "overdue_inspections": len(due["overdue_inspections"]),
        "open_impairments": len(due["open_impairments"]),
        "coverage_gaps": len(due["coverage_gaps"]),
    }
