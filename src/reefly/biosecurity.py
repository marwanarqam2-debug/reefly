"""Biosecurity: pests, pathogens, outbreaks and fallow periods.

One aiptasia or one marine-ich tomont can undo a gallery, so threats
are managed as tracked outbreaks rather than keeper folklore:

* The threat register names what the aquarium defends against --
  parasites, bacteria, viruses, fungi, pest invertebrates and nuisance
  algae -- with host scope, severity and the fishless fallow period
  that starves the organism out.
* An outbreak is one threat in one tank, moving suspected ->
  confirmed -> contained -> eradicated (or dismissed if the suspicion
  was wrong). Containment requires a recorded treatment; eradication
  requires a negative-observation streak at least as long as the
  threat's fallow period since the last positive sighting, so
  "looks fine today" never closes an outbreak.
* Observations record positive and negative inspections, optionally
  against a specimen in the tank; treatments record dips, medication,
  UV, manual removal and water changes with withdrawal periods.
* A tank with a confirmed or contained outbreak is restricted:
  specimen transfers into or out of it are refused by the specimens
  module until eradication, which is how an outbreak stays in one
  tank instead of touring the building on a net.
* Fallow periods formalise the fishless cure: a tank may only enter
  fallow empty of live animals, and may only leave it once the
  threat's required days have elapsed.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    date_or_today,
    now_iso,
    optional_text,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

THREAT_KINDS = ("parasite", "bacteria", "virus", "fungus", "pest", "algae")
HOST_SCOPES = ("fish", "coral", "invertebrate", "all")
SEVERITIES = ("low", "moderate", "high", "critical")
OUTBREAK_STATUSES = (
    "suspected",
    "confirmed",
    "contained",
    "eradicated",
    "dismissed",
)
OUTBREAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "suspected": ("confirmed", "dismissed"),
    "confirmed": ("contained", "dismissed"),
    "contained": ("eradicated", "confirmed"),
    "eradicated": (),
    "dismissed": (),
}
LIVE_OUTBREAK_STATUSES = ("suspected", "confirmed", "contained")
RESTRICTING_STATUSES = ("confirmed", "contained")
OBSERVATION_RESULTS = ("positive", "negative")
TREATMENT_KINDS = (
    "dip",
    "medication",
    "uv",
    "manual-removal",
    "water-change",
    "fallow",
    "other",
)
FALLOW_STATUSES = ("active", "completed", "abandoned")


# -- threat register ------------------------------------------------------------------


def create_threat(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    host_scope: str = "all",
    severity: str = "moderate",
    fallow_days: int = 30,
    treatment_notes: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "threat code")
    kind = validate_choice(kind, THREAT_KINDS, "kind")
    host_scope = validate_choice(host_scope, HOST_SCOPES, "host_scope")
    severity = validate_choice(severity, SEVERITIES, "severity")
    fallow_days = validate_int(fallow_days, "fallow_days", minimum=0, maximum=365)
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM biosecurity_threats WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"threat {code} already exists", code="threat_exists")
        conn.execute(
            "INSERT INTO biosecurity_threats (code, name, kind, host_scope,"
            " severity, fallow_days, treatment_notes, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                host_scope,
                severity,
                fallow_days,
                optional_text(treatment_notes, "treatment_notes"),
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "biosecurity_threat", code, kind)
    return get_threat(store, code)


def get_threat(store: Store, code: str) -> Row:
    code = validate_code(code, "threat code")
    row = store.one("SELECT * FROM biosecurity_threats WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"threat {code} does not exist", code="threat_not_found")
    row = dict(row)
    row["live_outbreaks"] = store.scalar(
        "SELECT COUNT(*) FROM outbreaks WHERE threat_code = ?"
        " AND status IN ('suspected', 'confirmed', 'contained')",
        (code,),
    )
    row["total_outbreaks"] = store.scalar(
        "SELECT COUNT(*) FROM outbreaks WHERE threat_code = ?", (code,)
    )
    return row


def list_threats(store: Store, *, kind: str | None = None) -> list[Row]:
    # Aggregate counts in one query instead of get_threat per row.
    sql = (
        "SELECT t.*, COALESCE(SUM(o.status IN ('suspected', 'confirmed',"
        " 'contained')), 0) AS live_outbreaks,"
        " COUNT(o.code) AS total_outbreaks"
        " FROM biosecurity_threats t"
        " LEFT JOIN outbreaks o ON o.threat_code = t.code WHERE 1 = 1"
    )
    params: list[object] = []
    if kind:
        sql += " AND t.kind = ?"
        params.append(validate_choice(kind, THREAT_KINDS, "kind"))
    sql += " GROUP BY t.code ORDER BY t.code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["live_outbreaks"] = int(row["live_outbreaks"])
        row["total_outbreaks"] = int(row["total_outbreaks"])
    return rows


# -- outbreaks -------------------------------------------------------------------------


def report_outbreak(
    store: Store,
    actor: str,
    *,
    code: str,
    threat_code: str,
    tank_code: str,
    detected_on: str | None = None,
    source: str = "",
    severity: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "outbreak code")
    threat = get_threat(store, threat_code)
    tank = tanks_mod.get_tank(store, tank_code)
    if tank["status"] == "decommissioned":
        raise ConflictError(
            f"tank {tank['code']} is decommissioned", code="tank_decommissioned"
        )
    severity = (
        validate_choice(severity, SEVERITIES, "severity")
        if severity
        else str(threat["severity"])
    )
    detected = date_or_today(detected_on, "detected_on")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM outbreaks WHERE code = ?", (code,)).fetchone():
            raise ConflictError(
                f"outbreak {code} already exists", code="outbreak_exists"
            )
        live = conn.execute(
            "SELECT code FROM outbreaks WHERE threat_code = ?"
            " AND tank_code = ? AND status IN"
            " ('suspected', 'confirmed', 'contained')",
            (threat["code"], tank["code"]),
        ).fetchone()
        if live:
            raise ConflictError(
                f"{threat['code']} already has live outbreak {live[0]}"
                f" in tank {tank['code']}",
                code="outbreak_duplicate",
            )
        conn.execute(
            "INSERT INTO outbreaks (code, threat_code, tank_code, status,"
            " severity, detected_on, source, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'suspected', ?, ?, ?, ?, ?, ?)",
            (
                code,
                threat["code"],
                tank["code"],
                severity,
                detected,
                optional_text(source, "source", max_len=200),
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "outbreak",
            "outbreak",
            code,
            f"{threat['code']} suspected in {tank['code']}",
        )
    return get_outbreak(store, code)


def _outbreak_extras(store: Store, row: Row) -> Row:
    row = dict(row)
    threat = store.one(
        "SELECT fallow_days FROM biosecurity_threats WHERE code = ?",
        (row["threat_code"],),
    )
    fallow_days = int(threat["fallow_days"]) if threat else 0
    row["fallow_days"] = fallow_days
    last_positive = store.one(
        "SELECT MAX(observed_on) AS on_date FROM outbreak_observations"
        " WHERE outbreak_code = ? AND result = 'positive'",
        (row["code"],),
    )
    row["last_positive_on"] = last_positive["on_date"] if last_positive else None
    row["positive_observations"] = store.scalar(
        "SELECT COUNT(*) FROM outbreak_observations"
        " WHERE outbreak_code = ? AND result = 'positive'",
        (row["code"],),
    )
    row["negative_observations"] = store.scalar(
        "SELECT COUNT(*) FROM outbreak_observations"
        " WHERE outbreak_code = ? AND result = 'negative'",
        (row["code"],),
    )
    row["treatment_count"] = store.scalar(
        "SELECT COUNT(*) FROM outbreak_treatments WHERE outbreak_code = ?",
        (row["code"],),
    )
    return _finish_outbreak(row)


def _finish_outbreak(row: Row) -> Row:
    """Derived fields shared by the single-row and list paths."""
    reference = row["last_positive_on"] or row["detected_on"]
    row["eradication_eligible_on"] = (
        date.fromisoformat(reference) + timedelta(days=int(row["fallow_days"]))
    ).isoformat()
    row["restricted"] = row["status"] in RESTRICTING_STATUSES
    return row


def get_outbreak(store: Store, code: str) -> Row:
    code = validate_code(code, "outbreak code")
    row = store.one("SELECT * FROM outbreaks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"outbreak {code} does not exist", code="outbreak_not_found"
        )
    return _outbreak_extras(store, row)


def list_outbreaks(
    store: Store,
    *,
    status: str | None = None,
    tank_code: str | None = None,
    threat_code: str | None = None,
) -> list[Row]:
    # One joined aggregate query for the whole list; _outbreak_extras
    # (five queries per row) is now only the single-row path.
    sql = (
        "SELECT o.*, t.fallow_days AS fallow_days,"
        " obs.last_positive_on AS last_positive_on,"
        " COALESCE(obs.positive_count, 0) AS positive_observations,"
        " COALESCE(obs.negative_count, 0) AS negative_observations,"
        " COALESCE(tr.treatment_count, 0) AS treatment_count"
        " FROM outbreaks o"
        " JOIN biosecurity_threats t ON t.code = o.threat_code"
        " LEFT JOIN (SELECT outbreak_code,"
        "   MAX(CASE WHEN result = 'positive' THEN observed_on END)"
        "     AS last_positive_on,"
        "   SUM(result = 'positive') AS positive_count,"
        "   SUM(result = 'negative') AS negative_count"
        "   FROM outbreak_observations GROUP BY outbreak_code) obs"
        "   ON obs.outbreak_code = o.code"
        " LEFT JOIN (SELECT outbreak_code, COUNT(*) AS treatment_count"
        "   FROM outbreak_treatments GROUP BY outbreak_code) tr"
        "   ON tr.outbreak_code = o.code"
        " WHERE 1 = 1"
    )
    params: list[object] = []
    if status:
        sql += " AND o.status = ?"
        params.append(validate_choice(status, OUTBREAK_STATUSES, "status"))
    if tank_code:
        sql += " AND o.tank_code = ?"
        params.append(tanks_mod.get_tank(store, tank_code)["code"])
    if threat_code:
        sql += " AND o.threat_code = ?"
        params.append(get_threat(store, threat_code)["code"])
    sql += " ORDER BY o.detected_on DESC, o.code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["fallow_days"] = int(row["fallow_days"])
        row["positive_observations"] = int(row["positive_observations"])
        row["negative_observations"] = int(row["negative_observations"])
        row["treatment_count"] = int(row["treatment_count"])
        _finish_outbreak(row)
    return rows


def set_outbreak_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> Row:
    outbreak = get_outbreak(store, code)
    status = validate_choice(status, OUTBREAK_STATUSES, "status")
    allowed = OUTBREAK_TRANSITIONS[outbreak["status"]]
    if status not in allowed:
        raise ConflictError(
            f"outbreak {outbreak['code']} cannot move from"
            f" {outbreak['status']} to {status}"
            + (f"; allowed: {', '.join(allowed)}" if allowed else "; it is final"),
            code="outbreak_transition",
        )
    when = date_or_today(on, "on")
    if status == "confirmed" and not outbreak["positive_observations"]:
        raise ConflictError(
            f"outbreak {outbreak['code']} has no positive observation;"
            " record one before confirming",
            code="positive_observation_required",
        )
    if status == "contained" and not outbreak["treatment_count"]:
        raise ConflictError(
            f"outbreak {outbreak['code']} has no recorded treatment;"
            " containment must be earned",
            code="treatment_required",
        )
    if status == "dismissed" and not reason.strip():
        raise ValidationError(
            "dismissing an outbreak needs a reason", code="reason_required"
        )
    if status == "eradicated":
        if when < outbreak["eradication_eligible_on"]:
            raise ConflictError(
                f"outbreak {outbreak['code']} is not eligible for"
                f" eradication until {outbreak['eradication_eligible_on']}"
                f" ({outbreak['fallow_days']} days after the last"
                " positive observation)",
                code="eradication_too_early",
            )
        negatives_since = store.scalar(
            "SELECT COUNT(*) FROM outbreak_observations"
            " WHERE outbreak_code = ? AND result = 'negative'"
            " AND observed_on > ?",
            (
                outbreak["code"],
                outbreak["last_positive_on"] or outbreak["detected_on"],
            ),
        )
        if not negatives_since:
            raise ConflictError(
                f"outbreak {outbreak['code']} has no negative observation"
                " since the last positive; inspect before eradicating",
                code="negative_observation_required",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE outbreaks SET status = ?,"
            " closed_on = CASE WHEN ? IN ('eradicated', 'dismissed')"
            " THEN ? ELSE closed_on END, updated_at = ? WHERE code = ?",
            (status, status, when, now_iso(), outbreak["code"]),
        )
        store.audit(
            conn,
            actor,
            "outbreak-status",
            "outbreak",
            outbreak["code"],
            f"{outbreak['status']}->{status} {reason}".strip(),
        )
    return get_outbreak(store, outbreak["code"])


# -- observations and treatments -------------------------------------------------------


def record_observation(
    store: Store,
    actor: str,
    outbreak_code: str,
    *,
    result: str,
    observed_on: str | None = None,
    affected_count: int = 0,
    specimen_code: str | None = None,
    notes: str = "",
) -> Row:
    outbreak = get_outbreak(store, outbreak_code)
    if outbreak["status"] in ("eradicated", "dismissed"):
        raise ConflictError(
            f"outbreak {outbreak['code']} is {outbreak['status']};"
            " observations are closed",
            code="outbreak_final",
        )
    result = validate_choice(result, OBSERVATION_RESULTS, "result")
    affected = validate_int(affected_count, "affected_count", minimum=0)
    if result == "positive" and affected == 0:
        affected = 1
    if result == "negative" and affected:
        raise ValidationError(
            "a negative observation cannot have affected animals",
            code="invalid_observation",
        )
    specimen = None
    if specimen_code:
        specimen = store.one(
            "SELECT code, tank_code, status FROM specimens WHERE code = ?",
            (validate_code(specimen_code, "specimen code"),),
        )
        if specimen is None:
            raise NotFoundError(
                f"specimen {specimen_code} does not exist",
                code="specimen_not_found",
            )
        if specimen["tank_code"] != outbreak["tank_code"]:
            raise ConflictError(
                f"specimen {specimen['code']} is in"
                f" {specimen['tank_code']}, not outbreak tank"
                f" {outbreak['tank_code']}",
                code="specimen_not_in_tank",
            )
    observed = date_or_today(observed_on, "observed_on")
    if observed < outbreak["detected_on"]:
        raise ValidationError(
            "observation predates the outbreak detection",
            code="invalid_range",
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO outbreak_observations (outbreak_code,"
            " observed_on, result, affected_count, specimen_code,"
            " observer, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                outbreak["code"],
                observed,
                result,
                affected,
                specimen["code"] if specimen else None,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        observation_id = int(cur.lastrowid or 0)
        # A fresh positive in a contained outbreak breaks containment.
        if result == "positive" and outbreak["status"] == "contained":
            conn.execute(
                "UPDATE outbreaks SET status = 'confirmed',"
                " updated_at = ? WHERE code = ?",
                (now, outbreak["code"]),
            )
        store.audit(
            conn,
            actor,
            "observation",
            "outbreak",
            outbreak["code"],
            f"{result} affected={affected}",
        )
    row = store.one(
        "SELECT * FROM outbreak_observations WHERE id = ?",
        (observation_id,),
    )
    row = require_row(row)
    row["outbreak_status"] = get_outbreak(store, outbreak["code"])["status"]
    return row


def list_observations(store: Store, outbreak_code: str) -> list[Row]:
    outbreak = get_outbreak(store, outbreak_code)
    return store.all(
        "SELECT * FROM outbreak_observations WHERE outbreak_code = ?"
        " ORDER BY observed_on, id",
        (outbreak["code"],),
    )


def record_treatment(
    store: Store,
    actor: str,
    outbreak_code: str,
    *,
    kind: str,
    product: str = "",
    dose: str = "",
    applied_on: str | None = None,
    withdrawal_days: int = 0,
    notes: str = "",
) -> Row:
    outbreak = get_outbreak(store, outbreak_code)
    if outbreak["status"] in ("eradicated", "dismissed"):
        raise ConflictError(
            f"outbreak {outbreak['code']} is {outbreak['status']};"
            " treatments are closed",
            code="outbreak_final",
        )
    kind = validate_choice(kind, TREATMENT_KINDS, "kind")
    withdrawal = validate_int(
        withdrawal_days, "withdrawal_days", minimum=0, maximum=365
    )
    applied = date_or_today(applied_on, "applied_on")
    withdrawal_until = (
        date.fromisoformat(applied) + timedelta(days=withdrawal)
    ).isoformat()
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO outbreak_treatments (outbreak_code, kind,"
            " product, dose, applied_on, applied_by, withdrawal_days,"
            " withdrawal_until, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                outbreak["code"],
                kind,
                optional_text(product, "product", max_len=120),
                optional_text(dose, "dose", max_len=120),
                applied,
                actor,
                withdrawal,
                withdrawal_until,
                optional_text(notes, "notes"),
                now,
            ),
        )
        treatment_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "treatment",
            "outbreak",
            outbreak["code"],
            f"{kind} {product}".strip(),
        )
    row = store.one("SELECT * FROM outbreak_treatments WHERE id = ?", (treatment_id,))
    row = require_row(row)
    return row


def list_treatments(store: Store, outbreak_code: str) -> list[Row]:
    outbreak = get_outbreak(store, outbreak_code)
    return store.all(
        "SELECT * FROM outbreak_treatments WHERE outbreak_code = ?"
        " ORDER BY applied_on, id",
        (outbreak["code"],),
    )


# -- tank restriction (used by specimen transfers) -------------------------------------


def tank_restrictions(store: Store, tank_code: str) -> list[Row]:
    """Live outbreaks restricting a tank (confirmed or contained)."""
    return store.all(
        "SELECT o.code, o.threat_code, o.status, o.severity"
        " FROM outbreaks o WHERE o.tank_code = ?"
        " AND o.status IN ('confirmed', 'contained') ORDER BY o.code",
        (tank_code,),
    )


def check_tank(store: Store, tank_code: str) -> Row:
    tank = tanks_mod.get_tank(store, tank_code)
    outbreaks = list_outbreaks(store, tank_code=tank["code"])
    live = [o for o in outbreaks if o["status"] in LIVE_OUTBREAK_STATUSES]
    restricting = [o for o in live if o["status"] in RESTRICTING_STATUSES]
    fallow = store.one(
        "SELECT * FROM fallow_periods WHERE tank_code = ?"
        " AND status = 'active' ORDER BY started_on DESC LIMIT 1",
        (tank["code"],),
    )
    return {
        "tank_code": tank["code"],
        "verdict": "restricted" if restricting else "clear",
        "restricting_outbreaks": [o["code"] for o in restricting],
        "live_outbreaks": live,
        "active_fallow": fallow,
        "transfers_allowed": not restricting,
    }


def assert_transfer_allowed(store: Store, from_tank: str | None, to_tank: str) -> None:
    """Raise if either end of a transfer is biosecurity-restricted."""
    for label, tank_code in (("source", from_tank), ("destination", to_tank)):
        if not tank_code:
            continue
        restrictions = tank_restrictions(store, tank_code)
        if restrictions:
            codes = ", ".join(
                f"{r['code']} ({r['threat_code']}, {r['status']})" for r in restrictions
            )
            raise ConflictError(
                f"{label} tank {tank_code} is biosecurity-restricted by"
                f" {codes}; transfers wait for eradication",
                code="tank_restricted",
            )


# -- fallow periods --------------------------------------------------------------------


def start_fallow(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    threat_code: str,
    started_on: str | None = None,
    required_days: int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "fallow code")
    tank = tanks_mod.get_tank(store, tank_code)
    threat = get_threat(store, threat_code)
    residents = store.scalar(
        "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
        " WHERE tank_code = ? AND status IN ('resident', 'quarantine')",
        (tank["code"],),
    )
    if residents:
        raise ConflictError(
            f"tank {tank['code']} still holds {residents} live animal(s);"
            " fallow is fishless by definition",
            code="tank_not_empty",
        )
    days = (
        validate_int(required_days, "required_days", minimum=1, maximum=365)
        if required_days is not None
        else int(threat["fallow_days"])
    )
    if days < 1:
        raise ValidationError(
            f"threat {threat['code']} has no fallow period; pass"
            " --required-days to impose one",
            code="fallow_not_required",
        )
    started = date_or_today(started_on, "started_on")
    eligible = (date.fromisoformat(started) + timedelta(days=days)).isoformat()
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM fallow_periods WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"fallow {code} already exists", code="fallow_exists")
        active = conn.execute(
            "SELECT code FROM fallow_periods WHERE tank_code = ?"
            " AND status = 'active'",
            (tank["code"],),
        ).fetchone()
        if active:
            raise ConflictError(
                f"tank {tank['code']} is already in fallow {active[0]}",
                code="fallow_active",
            )
        conn.execute(
            "INSERT INTO fallow_periods (code, tank_code, threat_code,"
            " status, started_on, required_days, eligible_on, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
            (
                code,
                tank["code"],
                threat["code"],
                started,
                days,
                eligible,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "fallow-start",
            "tank",
            tank["code"],
            f"{threat['code']} {days}d until {eligible}",
        )
    return get_fallow(store, code)


def get_fallow(store: Store, code: str) -> Row:
    code = validate_code(code, "fallow code")
    row = store.one("SELECT * FROM fallow_periods WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"fallow {code} does not exist", code="fallow_not_found")
    row = dict(row)
    row["days_elapsed"] = (
        date.fromisoformat(today_iso()) - date.fromisoformat(row["started_on"])
    ).days
    row["days_remaining"] = max(
        0,
        (date.fromisoformat(row["eligible_on"]) - date.fromisoformat(today_iso())).days,
    )
    return row


def list_fallows(
    store: Store, *, status: str | None = None, tank_code: str | None = None
) -> list[Row]:
    sql = "SELECT code FROM fallow_periods WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, FALLOW_STATUSES, "status"))
    if tank_code:
        sql += " AND tank_code = ?"
        params.append(tanks_mod.get_tank(store, tank_code)["code"])
    sql += " ORDER BY started_on DESC, code"
    return [get_fallow(store, row["code"]) for row in store.all(sql, tuple(params))]


def complete_fallow(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    abandon: bool = False,
    reason: str = "",
) -> Row:
    fallow = get_fallow(store, code)
    if fallow["status"] != "active":
        raise ConflictError(
            f"fallow {fallow['code']} is {fallow['status']}",
            code="fallow_final",
        )
    when = date_or_today(on, "on")
    if abandon:
        if not reason.strip():
            raise ValidationError(
                "abandoning a fallow needs a reason", code="reason_required"
            )
        status = "abandoned"
    else:
        if when < fallow["eligible_on"]:
            raise ConflictError(
                f"fallow {fallow['code']} runs until"
                f" {fallow['eligible_on']}; completing on {when} would"
                " restock into a live threat",
                code="fallow_too_early",
            )
        status = "completed"
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE fallow_periods SET status = ?, completed_on = ?,"
            " updated_at = ? WHERE code = ?",
            (status, when, now_iso(), fallow["code"]),
        )
        store.audit(
            conn,
            actor,
            "fallow-end",
            "tank",
            fallow["tank_code"],
            f"{fallow['code']} {status} {reason}".strip(),
        )
    return get_fallow(store, fallow["code"])


# -- report ----------------------------------------------------------------------------


def biosecurity_report(store: Store, *, as_of: str | None = None) -> Row:
    as_of = date_or_today(as_of, "as_of")
    outbreaks = list_outbreaks(store)
    live = [o for o in outbreaks if o["status"] in LIVE_OUTBREAK_STATUSES]
    restricted_tanks = sorted(
        {o["tank_code"] for o in live if o["status"] in RESTRICTING_STATUSES}
    )
    candidates = [
        o["code"]
        for o in live
        if o["status"] == "contained"
        and as_of >= o["eradication_eligible_on"]
        and o["negative_observations"]
    ]
    repeat_tanks = store.all(
        "SELECT tank_code, COUNT(*) AS outbreaks FROM outbreaks"
        " GROUP BY tank_code HAVING COUNT(*) > 1"
        " ORDER BY outbreaks DESC, tank_code"
    )
    withdrawals = store.all(
        "SELECT t.*, o.tank_code FROM outbreak_treatments t"
        " JOIN outbreaks o ON o.code = t.outbreak_code"
        " WHERE t.withdrawal_until >= ? ORDER BY t.withdrawal_until",
        (as_of,),
    )
    return {
        "as_of": as_of,
        "threats_registered": store.scalar("SELECT COUNT(*) FROM biosecurity_threats"),
        "live_outbreaks": live,
        "outbreaks_by_status": {
            status: sum(1 for o in outbreaks if o["status"] == status)
            for status in OUTBREAK_STATUSES
            if any(o["status"] == status for o in outbreaks)
        },
        "restricted_tanks": restricted_tanks,
        "eradication_candidates": candidates,
        "active_fallows": list_fallows(store, status="active"),
        "repeat_tanks": repeat_tanks,
        "active_withdrawals": withdrawals,
    }
