"""Animal census: physical counts reconciled against the records.

A public aquarium's specimen register is only worth what the last
head-count proved. A census session snapshots what the records say
lives in one tank, a keeper counts what is actually there, and every
difference has to be explained before the session can be signed off:

* The snapshot is taken at session creation: one line per live
  specimen (resident or in quarantine) in the tank, with the expected
  quantity frozen. Animals that move, die or arrive while counting
  make the line *stale* -- adjustments against a stale line are
  refused, because reconciling against a moving target would
  silently overwrite the newer record.
* Counting is repeatable and attributed: every count attempt is kept
  (who, when, by what method), the latest attempt is the line's
  counted quantity, and a recount that finds the animals simply
  turns a variance line back into a match.
* Animals found that the records do not know are first-class lines
  with an expected quantity of zero; resolving one can register the
  specimen it turned out to be, through the same placement checks
  (tank fit, incompatibility, bioload) as any other intake.
* Variances are investigated, not edited away. Resolution needs a
  named keeper who is not the counter (four eyes), a resolution kind
  and a note. Mortality, escape, theft and unrecorded births apply
  their adjustment to the specimen record in the same transaction;
  a variance inside the session tolerance may be accepted without
  adjustment -- but never for a threatened species, where one animal
  is always material.
* Sign-off is a third pair of eyes where possible: the verifier who
  reconciles a submitted session may not be the counter, and every
  line must be matched or resolved first. A session with applied
  adjustments cannot be cancelled -- the records already moved.
* Tanks go stale: :func:`due_census` lists tanks whose last
  reconciled census is older than the interval (quarantine tanks
  sooner), or that have never been counted at all.
"""

from __future__ import annotations

import sqlite3

from reefly import keepers, specimens, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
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

SESSION_KINDS = ("routine", "annual", "spot", "post-incident", "pre-transfer")
SESSION_STATUSES = ("open", "submitted", "reconciled", "cancelled")
COUNT_METHODS = ("visual", "photo", "video", "net", "dive")
LINE_STATUSES = ("pending", "matched", "variance", "resolved")
RESOLUTIONS = (
    "mortality",
    "unrecorded-birth",
    "transfer-error",
    "escape",
    "theft-suspected",
    "data-error",
    "accepted-variance",
)
# Resolutions that must move the specimen record to match reality.
ADJUSTING_RESOLUTIONS = (
    "mortality",
    "unrecorded-birth",
    "escape",
    "theft-suspected",
)
THREATENED = ("vulnerable", "endangered", "critically-endangered", "extinct-in-wild")
# Default days between reconciled censuses before a tank is due again.
DEFAULT_INTERVAL_DAYS = 90
QUARANTINE_INTERVAL_DAYS = 30


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _session_row(store: Store, code: str) -> Row:
    code = validate_code(code, "census code")
    row = store.one("SELECT * FROM census_sessions WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"census session {code} does not exist", code="census_not_found"
        )
    return row


def _lines(store: Store, session_code: str) -> list[Row]:
    rows = store.all(
        "SELECT l.*, s.common_name, s.conservation_status,"
        " sp.quantity AS current_quantity, sp.status AS current_status,"
        " sp.tank_code AS current_tank_code"
        " FROM census_lines l"
        " JOIN species s ON s.code = l.species_code"
        " LEFT JOIN specimens sp ON sp.code = l.specimen_code"
        " WHERE l.session_code = ? ORDER BY l.id",
        (session_code,),
    )
    for row in rows:
        row["variance"] = (
            None
            if row["counted_quantity"] is None
            else int(row["counted_quantity"]) - int(row["expected_quantity"])
        )
        row["threatened"] = row["conservation_status"] in THREATENED
        # A line is stale when the live record no longer matches the
        # snapshot the count was taken against.
        row["stale"] = bool(
            row["specimen_code"]
            and not row["adjustment_applied"]
            and (
                row["current_quantity"] != row["expected_quantity"]
                or row["current_status"] not in specimens.LIVE_STATUSES
            )
        )
        row["attempts"] = int(
            store.scalar(
                "SELECT COUNT(*) FROM census_counts WHERE line_id = ?",
                (row["id"],),
            )
            or 0
        )
    return rows


def _enrich(store: Store, session: Row, *, with_lines: bool = False) -> Row:
    lines = _lines(store, str(session["code"]))
    counted = [line for line in lines if line["counted_quantity"] is not None]
    session["line_count"] = len(lines)
    session["counted_lines"] = len(counted)
    session["matched_lines"] = sum(1 for line in lines if line["status"] == "matched")
    session["variance_lines"] = sum(1 for line in lines if line["status"] == "variance")
    session["resolved_lines"] = sum(1 for line in lines if line["status"] == "resolved")
    session["expected_animals"] = sum(int(line["expected_quantity"]) for line in lines)
    session["counted_animals"] = sum(int(line["counted_quantity"]) for line in counted)
    session["net_variance"] = session["counted_animals"] - sum(
        int(line["expected_quantity"]) for line in counted
    )
    session["accuracy_percent"] = (
        percent(session["matched_lines"], len(counted)) if counted else None
    )
    session["stale_lines"] = sum(1 for line in lines if line["stale"])
    if with_lines:
        session["lines"] = lines
    return session


# -- sessions -----------------------------------------------------------------


def create_session(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    counter_code: str,
    kind: str = "routine",
    scheduled_on: str | None = None,
    tolerance_percent: float = 0.0,
    notes: str = "",
) -> Row:
    """Open a census on one tank, snapshotting its live specimens."""
    code = validate_code(code, "census code")
    kind = validate_choice(kind, SESSION_KINDS, "kind")
    scheduled = date_or_today(scheduled_on, "scheduled_on")
    tolerance_percent = validate_float(
        tolerance_percent, "tolerance_percent", minimum=0, maximum=25
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        tank = tanks.get_tank(store, tank_code)
        if tank["status"] == "decommissioned":
            raise ConflictError(
                f"tank {tank['code']} is decommissioned; there is nothing" " to count",
                code="tank_decommissioned",
            )
        counter = _require_active_keeper(store, counter_code, "count animals")
        if conn.execute(
            "SELECT 1 FROM census_sessions WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"census session {code} already exists", code="duplicate"
            )
        live = conn.execute(
            "SELECT 1 FROM census_sessions WHERE tank_code = ?"
            " AND status IN ('open', 'submitted')",
            (tank["code"],),
        ).fetchone()
        if live:
            raise ConflictError(
                f"tank {tank['code']} already has a live census session;"
                " finish or cancel it before starting another",
                code="census_already_open",
            )
        residents = store.all(
            "SELECT code, species_code, quantity FROM specimens"
            " WHERE tank_code = ? AND status IN ('resident', 'quarantine')"
            " ORDER BY code",
            (tank["code"],),
        )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO census_sessions (code, tank_code, counter_code,"
            " kind, status, scheduled_on, tolerance_percent, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, 'open', ?, ?,"
            " ?, ?, ?)",
            (
                code,
                tank["code"],
                counter["code"],
                kind,
                scheduled,
                tolerance_percent,
                notes,
                stamp,
                stamp,
            ),
        )
        for resident in residents:
            conn.execute(
                "INSERT INTO census_lines (session_code, specimen_code,"
                " species_code, expected_quantity, status, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                (
                    code,
                    resident["code"],
                    resident["species_code"],
                    resident["quantity"],
                    stamp,
                    stamp,
                ),
            )
        store.audit(
            conn,
            actor,
            "create",
            "census",
            code,
            f"{kind} census of {tank['code']} by {counter['code']}:"
            f" {len(residents)} specimen record(s),"
            f" {sum(int(r['quantity']) for r in residents)} animal(s)"
            " expected",
        )
    return get_session(store, code)


def get_session(store: Store, code: str) -> Row:
    return _enrich(store, _session_row(store, code), with_lines=True)


def list_sessions(
    store: Store,
    *,
    status: str | None = None,
    tank_code: str | None = None,
    counter_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SESSION_STATUSES, "status"))
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if counter_code is not None:
        clauses.append("counter_code = ?")
        params.append(validate_code(counter_code, "counter code"))
    sql = "SELECT * FROM census_sessions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY scheduled_on DESC, code"
    return [_enrich(store, row) for row in store.all(sql, tuple(params))]


def _require_open(session: Row) -> None:
    if session["status"] != "open":
        raise ConflictError(
            f"census {session['code']} is {session['status']}; counts"
            " are only recorded while it is open",
            code="census_not_open",
        )


def _line_for(
    store: Store, session_code: str, specimen_code: str | None, line_id: int | None
) -> Row:
    if line_id is not None:
        line_id = validate_int(line_id, "line_id", minimum=1)
        row = store.one(
            "SELECT * FROM census_lines WHERE id = ? AND session_code = ?",
            (line_id, session_code),
        )
    elif specimen_code is not None:
        row = store.one(
            "SELECT * FROM census_lines WHERE session_code = ?"
            " AND specimen_code = ?",
            (session_code, validate_code(specimen_code, "specimen code")),
        )
    else:
        raise ValidationError(
            "name the line by specimen code or line id", code="line_required"
        )
    if row is None:
        raise NotFoundError(
            f"census {session_code} has no such line", code="census_line_not_found"
        )
    return row


def _apply_count(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    session: Row,
    line: Row,
    *,
    counted: int,
    counted_by: str,
    method: str,
    counted_on: str,
    notes: str,
) -> Row:
    conn.execute(
        "INSERT INTO census_counts (line_id, counted_quantity,"
        " counted_by, method, counted_on, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (line["id"], counted, counted_by, method, counted_on, notes, now_iso()),
    )
    status = "matched" if counted == int(line["expected_quantity"]) else "variance"
    conn.execute(
        "UPDATE census_lines SET counted_quantity = ?, status = ?,"
        " resolution = '', resolution_note = '', resolved_by = NULL,"
        " resolved_on = NULL, updated_at = ? WHERE id = ?",
        (counted, status, now_iso(), line["id"]),
    )
    label = line["specimen_code"] or f"found {line['species_code']}"
    store.audit(
        conn,
        actor,
        "count",
        "census",
        str(session["code"]),
        f"{label}: counted {counted} of {line['expected_quantity']}"
        f" expected by {counted_by} ({method})"
        + ("" if status == "matched" else " -- variance"),
    )
    return require_row(
        store.one("SELECT * FROM census_lines WHERE id = ?", (line["id"],)),
        "census line",
    )


def record_count(
    store: Store,
    actor: str,
    code: str,
    *,
    specimen_code: str | None = None,
    line_id: int | None = None,
    counted_quantity: int,
    counted_by: str | None = None,
    method: str = "visual",
    counted_on: str | None = None,
    notes: str = "",
) -> Row:
    """Record one count attempt against a snapshot line.

    Recounts are expected husbandry, not an embarrassment: every
    attempt is kept and the latest one decides the line.
    """
    counted_quantity = validate_int(
        counted_quantity, "counted_quantity", minimum=0, maximum=1_000_000
    )
    method = validate_choice(method, COUNT_METHODS, "method")
    day = date_or_today(counted_on, "counted_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        _require_open(session)
        require_not_before(
            day, str(session["scheduled_on"]), "counted_on", "scheduled_on"
        )
        counter = _require_active_keeper(
            store, counted_by or str(session["counter_code"]), "count animals"
        )
        line = _line_for(store, str(session["code"]), specimen_code, line_id)
        if line["adjustment_applied"]:
            raise ConflictError(
                "this line already adjusted the specimen record; it"
                " cannot be recounted in the same session",
                code="line_adjusted",
            )
        result = _apply_count(
            store,
            conn,
            actor,
            session,
            line,
            counted=counted_quantity,
            counted_by=str(counter["code"]),
            method=method,
            counted_on=day,
            notes=notes,
        )
    return result


def record_found(
    store: Store,
    actor: str,
    code: str,
    *,
    species_code: str,
    counted_quantity: int,
    counted_by: str | None = None,
    method: str = "visual",
    counted_on: str | None = None,
    notes: str = "",
) -> Row:
    """Record animals present that the register does not know about."""
    counted_quantity = validate_int(
        counted_quantity, "counted_quantity", minimum=1, maximum=1_000_000
    )
    method = validate_choice(method, COUNT_METHODS, "method")
    day = date_or_today(counted_on, "counted_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        _require_open(session)
        require_not_before(
            day, str(session["scheduled_on"]), "counted_on", "scheduled_on"
        )
        counter = _require_active_keeper(
            store, counted_by or str(session["counter_code"]), "count animals"
        )
        from reefly import species as species_mod

        species = species_mod.get_species(store, species_code)
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO census_lines (session_code, specimen_code,"
            " species_code, expected_quantity, status, created_at,"
            " updated_at) VALUES (?, NULL, ?, 0, 'pending', ?, ?)",
            (session["code"], species["code"], stamp, stamp),
        )
        line = require_row(
            store.one("SELECT * FROM census_lines WHERE id = ?", (cursor.lastrowid,)),
            "census line",
        )
        result = _apply_count(
            store,
            conn,
            actor,
            session,
            line,
            counted=counted_quantity,
            counted_by=str(counter["code"]),
            method=method,
            counted_on=day,
            notes=notes,
        )
    return result


def submit_session(
    store: Store, actor: str, code: str, *, submitted_on: str | None = None
) -> Row:
    """Hand a fully counted session over for variance investigation."""
    day = date_or_today(submitted_on, "submitted_on")
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        _require_open(session)
        require_not_before(
            day, str(session["scheduled_on"]), "submitted_on", "scheduled_on"
        )
        lines = _lines(store, str(session["code"]))
        pending = [line for line in lines if line["status"] == "pending"]
        if pending:
            names = ", ".join(
                str(line["specimen_code"] or line["species_code"])
                for line in pending[:5]
            )
            raise ConflictError(
                f"{len(pending)} line(s) still uncounted ({names});"
                " count everything before submitting",
                code="census_incomplete",
            )
        conn.execute(
            "UPDATE census_sessions SET status = 'submitted',"
            " submitted_on = ?, updated_at = ? WHERE code = ?",
            (day, now_iso(), session["code"]),
        )
        variances = sum(1 for line in lines if line["status"] == "variance")
        store.audit(
            conn,
            actor,
            "submit",
            "census",
            str(session["code"]),
            f"submitted on {day}: {len(lines)} line(s),"
            f" {variances} variance(s) to investigate",
        )
    return get_session(store, code)


def reopen_session(store: Store, actor: str, code: str, *, reason: str = "") -> Row:
    """Send a submitted session back for recounts."""
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        if session["status"] != "submitted":
            raise ConflictError(
                f"census {session['code']} is {session['status']}; only a"
                " submitted session can be reopened",
                code="census_not_submitted",
            )
        adjusted = store.scalar(
            "SELECT COUNT(*) FROM census_lines WHERE session_code = ?"
            " AND adjustment_applied = 1",
            (session["code"],),
        )
        if adjusted:
            raise ConflictError(
                "adjustments have already been applied from this"
                " session; finish resolving it instead of recounting",
                code="census_adjusted",
            )
        conn.execute(
            "UPDATE census_sessions SET status = 'open',"
            " submitted_on = NULL, updated_at = ? WHERE code = ?",
            (now_iso(), session["code"]),
        )
        store.audit(
            conn,
            actor,
            "reopen",
            "census",
            str(session["code"]),
            "reopened for recount" + (f": {reason}" if reason else ""),
        )
    return get_session(store, code)


def _within_tolerance(session: Row, line: Row) -> bool:
    expected = int(line["expected_quantity"])
    counted = int(line["counted_quantity"] or 0)
    if expected == 0:
        return False
    return (
        abs(counted - expected) * 100.0
        <= float(session["tolerance_percent"]) * expected
    )


def resolve_line(
    store: Store,
    actor: str,
    code: str,
    *,
    specimen_code: str | None = None,
    line_id: int | None = None,
    resolution: str,
    resolved_by: str,
    note: str,
    resolved_on: str | None = None,
    new_specimen_code: str | None = None,
) -> Row:
    """Explain one variance, applying its adjustment where required.

    The resolver may not be the counter. Mortality, escape, theft and
    unrecorded births move the specimen record in this transaction;
    an accepted variance moves nothing and is only allowed inside
    the session tolerance for non-threatened species.
    """
    resolution = validate_choice(resolution, RESOLUTIONS, "resolution")
    note = validate_text(note, "note", max_len=500)
    day = date_or_today(resolved_on, "resolved_on")
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        if session["status"] != "submitted":
            raise ConflictError(
                f"census {session['code']} is {session['status']};"
                " variances are resolved after submission",
                code="census_not_submitted",
            )
        require_not_before(
            day, str(session["submitted_on"]), "resolved_on", "submitted_on"
        )
        resolver = _require_active_keeper(store, resolved_by, "resolve variances")
        if resolver["code"] == session["counter_code"]:
            raise ConflictError(
                "the counter cannot resolve their own variances;"
                " a second keeper must investigate",
                code="separation_of_duties",
            )
        line = _line_for(store, str(session["code"]), specimen_code, line_id)
        if line["status"] != "variance":
            raise ConflictError(
                f"line is {line['status']}; only a variance needs" " resolution",
                code="line_not_variance",
            )
        enriched = next(
            item
            for item in _lines(store, str(session["code"]))
            if item["id"] == line["id"]
        )
        if enriched["stale"]:
            raise ConflictError(
                "the specimen record changed after the snapshot"
                f" (now {enriched['current_quantity']} x"
                f" {enriched['current_status']}, snapshot expected"
                f" {line['expected_quantity']}); cancel and recount"
                " against current records",
                code="census_stale",
            )
        expected = int(line["expected_quantity"])
        counted = int(line["counted_quantity"] or 0)
        variance = counted - expected
        threatened = bool(enriched["threatened"])
        if resolution == "accepted-variance":
            if threatened:
                raise ConflictError(
                    f"{line['species_code']} is threatened"
                    f" ({enriched['conservation_status']}); a variance"
                    " is never accepted without explanation",
                    code="threatened_variance",
                )
            if not _within_tolerance(session, line):
                raise ConflictError(
                    f"variance of {variance:+d} on {expected} expected"
                    f" is outside the session tolerance of"
                    f" {session['tolerance_percent']}%",
                    code="variance_over_tolerance",
                )
        if resolution == "mortality" and variance >= 0:
            raise ConflictError(
                "mortality explains missing animals, not extra ones",
                code="resolution_mismatch",
            )
        if resolution == "unrecorded-birth" and variance <= 0:
            raise ConflictError(
                "an unrecorded birth explains extra animals, not" " missing ones",
                code="resolution_mismatch",
            )
        if resolution in ("escape", "theft-suspected") and variance >= 0:
            raise ConflictError(
                f"{resolution} explains missing animals, not extra ones",
                code="resolution_mismatch",
            )
        applied = 0
        created_code = ""
        if resolution in ADJUSTING_RESOLUTIONS or (
            resolution in ("transfer-error", "data-error") and line["specimen_code"]
        ):
            applied, created_code = _apply_adjustment(
                store,
                conn,
                session,
                line,
                resolution=resolution,
                counted=counted,
                day=day,
                note=note,
                actor=actor,
                new_specimen_code=new_specimen_code,
            )
        elif line["specimen_code"] is None and resolution in (
            "transfer-error",
            "data-error",
        ):
            # Found animals explained as a recording error still need
            # a record to live in, or the next census finds them again.
            applied, created_code = _apply_adjustment(
                store,
                conn,
                session,
                line,
                resolution=resolution,
                counted=counted,
                day=day,
                note=note,
                actor=actor,
                new_specimen_code=new_specimen_code,
            )
        conn.execute(
            "UPDATE census_lines SET status = 'resolved', resolution = ?,"
            " resolution_note = ?, resolved_by = ?, resolved_on = ?,"
            " adjustment_applied = ?, created_specimen_code = ?,"
            " updated_at = ? WHERE id = ?",
            (
                resolution,
                note,
                resolver["code"],
                day,
                applied,
                created_code,
                now_iso(),
                line["id"],
            ),
        )
        label = line["specimen_code"] or f"found {line['species_code']}"
        store.audit(
            conn,
            actor,
            "resolve",
            "census",
            str(session["code"]),
            f"{label}: variance {variance:+d} resolved as {resolution}"
            f" by {resolver['code']}"
            + (" (record adjusted)" if applied else "")
            + f": {note}",
        )
        result = require_row(
            store.one("SELECT * FROM census_lines WHERE id = ?", (line["id"],)),
            "census line",
        )
    return result


def _apply_adjustment(
    store: Store,
    conn: sqlite3.Connection,
    session: Row,
    line: Row,
    *,
    resolution: str,
    counted: int,
    day: str,
    note: str,
    actor: str,
    new_specimen_code: str | None,
) -> tuple[int, str]:
    """Move the specimen record to the counted reality."""
    stamp = now_iso()
    if line["specimen_code"] is None:
        # Animals with no record: register them, placement-checked.
        if not new_specimen_code:
            raise ValidationError(
                "found animals need --new-specimen CODE so the record"
                " they were missing from can be created",
                code="new_specimen_required",
            )
        new_code = validate_code(new_specimen_code, "new specimen code")
        if conn.execute(
            "SELECT 1 FROM specimens WHERE code = ?", (new_code,)
        ).fetchone():
            raise ConflictError(f"specimen {new_code} already exists", code="duplicate")
        from reefly import species as species_mod

        species = species_mod.get_species(store, str(line["species_code"]))
        tank = tanks.get_tank(store, str(session["tank_code"]))
        specimens.check_placement(
            store, species, tank, counted, quarantine=tank["status"] == "quarantine"
        )
        status = "quarantine" if tank["status"] == "quarantine" else "resident"
        conn.execute(
            "INSERT INTO specimens (code, species_code, tank_code, name,"
            " quantity, sex, life_stage, status, acquired_on, source,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, '', ?,"
            " 'unknown', 'adult', ?, ?, ?, ?, ?, ?)",
            (
                new_code,
                species["code"],
                tank["code"],
                counted,
                status,
                day,
                f"census {session['code']}",
                note,
                stamp,
                stamp,
            ),
        )
        if status == "quarantine":
            conn.execute(
                "INSERT INTO quarantine_cases (specimen_code, tank_code,"
                " intake_on, observation_days, status, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 'observing', ?, ?)",
                (
                    new_code,
                    tank["code"],
                    day,
                    specimens.default_observation_days(species),
                    stamp,
                    stamp,
                ),
            )
        store.audit(
            conn,
            actor,
            "create",
            "specimen",
            new_code,
            f"{counted} x {species['code']} registered from census"
            f" {session['code']} ({resolution})",
        )
        return 1, new_code

    specimen = specimens.get_specimen(store, str(line["specimen_code"]))
    expected = int(line["expected_quantity"])
    if counted == 0:
        if resolution == "mortality":
            conn.execute(
                "INSERT INTO mortality_records (specimen_code, quantity,"
                " died_on, cause, necropsy, actor, at)"
                " VALUES (?, ?, ?, ?, '', ?, ?)",
                (specimen["code"], expected, day, note, actor, stamp),
            )
            new_status = "deceased"
        elif resolution in ("escape", "theft-suspected"):
            new_status = "transferred-out"
        else:
            # A data/transfer error that empties a record: the animals
            # were never here, so the record leaves the collection.
            new_status = "transferred-out"
        conn.execute(
            "UPDATE specimens SET status = ?, tank_code = NULL,"
            " updated_at = ? WHERE code = ?",
            (new_status, stamp, specimen["code"]),
        )
    else:
        if counted > expected:
            # More animals than the tank was planned for: the extra
            # mass still has to fit the bioload capacity.
            from reefly import species as species_mod

            species = species_mod.get_species(store, str(line["species_code"]))
            tank = tanks.get_tank(store, str(session["tank_code"]))
            specimens.check_placement(
                store,
                species,
                tank,
                counted,
                exclude_specimen=str(specimen["code"]),
                quarantine=tank["status"] == "quarantine",
            )
        if resolution == "mortality":
            conn.execute(
                "INSERT INTO mortality_records (specimen_code, quantity,"
                " died_on, cause, necropsy, actor, at)"
                " VALUES (?, ?, ?, ?, '', ?, ?)",
                (specimen["code"], expected - counted, day, note, actor, stamp),
            )
        conn.execute(
            "UPDATE specimens SET quantity = ?, updated_at = ?" " WHERE code = ?",
            (counted, stamp, specimen["code"]),
        )
    store.audit(
        conn,
        actor,
        "adjust",
        "specimen",
        str(specimen["code"]),
        f"census {session['code']}: {expected} -> {counted}" f" ({resolution})",
    )
    return 1, ""


def reconcile_session(
    store: Store,
    actor: str,
    code: str,
    *,
    verifier_code: str,
    reconciled_on: str | None = None,
) -> Row:
    """Sign off a submitted session whose lines all check out."""
    day = date_or_today(reconciled_on, "reconciled_on")
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        if session["status"] != "submitted":
            raise ConflictError(
                f"census {session['code']} is {session['status']}; only"
                " a submitted session can be reconciled",
                code="census_not_submitted",
            )
        require_not_before(
            day, str(session["submitted_on"]), "reconciled_on", "submitted_on"
        )
        verifier = _require_active_keeper(store, verifier_code, "verify a census")
        if verifier["code"] == session["counter_code"]:
            raise ConflictError(
                "the counter cannot sign off their own census;"
                " verification needs a second keeper",
                code="separation_of_duties",
            )
        lines = _lines(store, str(session["code"]))
        open_lines = [
            line for line in lines if line["status"] in ("pending", "variance")
        ]
        if open_lines:
            raise ConflictError(
                f"{len(open_lines)} line(s) are still"
                f" {open_lines[0]['status']}; resolve every variance"
                " before sign-off",
                code="census_unresolved",
            )
        conn.execute(
            "UPDATE census_sessions SET status = 'reconciled',"
            " verifier_code = ?, reconciled_on = ?, updated_at = ?"
            " WHERE code = ?",
            (verifier["code"], day, now_iso(), session["code"]),
        )
        enriched = _enrich(store, dict(session))
        store.audit(
            conn,
            actor,
            "reconcile",
            "census",
            str(session["code"]),
            f"reconciled by {verifier['code']} on {day}:"
            f" {enriched['counted_animals']} animal(s) counted,"
            f" accuracy {enriched['accuracy_percent']}%",
        )
    return get_session(store, code)


def cancel_session(store: Store, actor: str, code: str, *, reason: str) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        session = _session_row(store, code)
        if session["status"] in ("reconciled", "cancelled"):
            raise ConflictError(
                f"census {session['code']} is already {session['status']}",
                code="census_closed",
            )
        adjusted = store.scalar(
            "SELECT COUNT(*) FROM census_lines WHERE session_code = ?"
            " AND adjustment_applied = 1",
            (session["code"],),
        )
        if adjusted:
            raise ConflictError(
                "adjustments have already been applied from this"
                " session; it must be resolved and reconciled, not"
                " cancelled",
                code="census_adjusted",
            )
        conn.execute(
            "UPDATE census_sessions SET status = 'cancelled',"
            " cancel_reason = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), session["code"]),
        )
        store.audit(conn, actor, "cancel", "census", str(session["code"]), reason)
    return get_session(store, code)


# -- reporting ------------------------------------------------------------------


def list_variances(
    store: Store, *, as_of: str | None = None, threatened_only: bool = False
) -> list[Row]:
    """Unresolved variance lines across live sessions, oldest first."""
    day = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT l.*, s.code AS session_code, s.tank_code,"
        " s.counter_code, s.scheduled_on, s.submitted_on,"
        " s.status AS session_status, sp2.common_name,"
        " sp2.conservation_status"
        " FROM census_lines l"
        " JOIN census_sessions s ON s.code = l.session_code"
        " JOIN species sp2 ON sp2.code = l.species_code"
        " WHERE l.status = 'variance'"
        " AND s.status IN ('open', 'submitted')"
        " ORDER BY s.scheduled_on, l.id"
    )
    result: list[Row] = []
    for row in rows:
        row["variance"] = int(row["counted_quantity"]) - int(row["expected_quantity"])
        row["threatened"] = row["conservation_status"] in THREATENED
        row["age_days"] = days_between(str(row["scheduled_on"]), day)
        if threatened_only and not row["threatened"]:
            continue
        result.append(row)
    return result


def due_census(
    store: Store,
    *,
    as_of: str | None = None,
    interval_days: int = DEFAULT_INTERVAL_DAYS,
) -> list[Row]:
    """Tanks whose last reconciled census is stale or missing."""
    day = date_or_today(as_of, "as_of")
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=730)
    rows = store.all(
        "SELECT t.code AS tank_code, t.name, t.status,"
        " (SELECT MAX(reconciled_on) FROM census_sessions"
        "   WHERE tank_code = t.code AND status = 'reconciled')"
        "   AS last_reconciled_on,"
        " (SELECT COUNT(*) FROM census_sessions"
        "   WHERE tank_code = t.code"
        "   AND status IN ('open', 'submitted')) AS live_sessions,"
        " COALESCE((SELECT SUM(quantity) FROM specimens"
        "   WHERE tank_code = t.code"
        "   AND status IN ('resident', 'quarantine')), 0) AS animals,"
        " COALESCE((SELECT SUM(sp.quantity) FROM specimens sp"
        "   JOIN species s ON s.code = sp.species_code"
        "   WHERE sp.tank_code = t.code"
        "   AND sp.status IN ('resident', 'quarantine')"
        "   AND s.conservation_status IN"
        "     ('vulnerable', 'endangered', 'critically-endangered',"
        "      'extinct-in-wild')), 0) AS threatened_animals"
        " FROM tanks t WHERE t.status != 'decommissioned'"
        " ORDER BY t.code"
    )
    due: list[Row] = []
    for row in rows:
        limit = (
            QUARANTINE_INTERVAL_DAYS if row["status"] == "quarantine" else interval_days
        )
        row["interval_days"] = limit
        if row["last_reconciled_on"] is None:
            row["days_since"] = None
            row["overdue_days"] = None
            row["reason"] = "never counted"
            due.append(row)
            continue
        since = days_between(str(row["last_reconciled_on"]), day)
        row["days_since"] = since
        row["overdue_days"] = since - limit
        if since > limit:
            row["reason"] = f"last reconciled {since}d ago (limit {limit}d)"
            due.append(row)
    due.sort(
        key=lambda r: (
            r["overdue_days"] is not None,
            -(r["overdue_days"] or 0),
            str(r["tank_code"]),
        )
    )
    return due


def census_report(store: Store, *, as_of: str | None = None, days: int = 365) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    from reefly.values import add_days

    since = add_days(day, -days)
    sessions = store.all(
        "SELECT * FROM census_sessions WHERE scheduled_on BETWEEN ? AND ?"
        " ORDER BY scheduled_on",
        (since, day),
    )
    by_status: dict[str, int] = {}
    for session in sessions:
        by_status[str(session["status"])] = by_status.get(str(session["status"]), 0) + 1
    lines = store.all(
        "SELECT l.* FROM census_lines l"
        " JOIN census_sessions s ON s.code = l.session_code"
        " WHERE s.scheduled_on BETWEEN ? AND ?",
        (since, day),
    )
    counted = [line for line in lines if line["counted_quantity"] is not None]
    matched = sum(1 for line in counted if line["status"] == "matched")
    resolutions: dict[str, int] = {}
    for line in lines:
        if line["resolution"]:
            resolutions[str(line["resolution"])] = (
                resolutions.get(str(line["resolution"]), 0) + 1
            )
    counters = store.all(
        "SELECT s.counter_code, COUNT(DISTINCT s.code) AS sessions,"
        " COUNT(l.id) AS lines,"
        " SUM(l.status = 'matched') AS matched,"
        " SUM(l.status IN ('variance', 'resolved')) AS variances"
        " FROM census_sessions s"
        " LEFT JOIN census_lines l ON l.session_code = s.code"
        " AND l.counted_quantity IS NOT NULL"
        " WHERE s.scheduled_on BETWEEN ? AND ?"
        " GROUP BY s.counter_code ORDER BY s.counter_code",
        (since, day),
    )
    for counter in counters:
        counter["accuracy_percent"] = (
            percent(int(counter["matched"] or 0), int(counter["lines"] or 0))
            if counter["lines"]
            else None
        )
    unresolved = list_variances(store, as_of=day)
    return {
        "as_of": day,
        "days": days,
        "sessions": len(sessions),
        "by_status": by_status,
        "lines_counted": len(counted),
        "accuracy_percent": percent(matched, len(counted)) if counted else None,
        "animals_expected": sum(int(line["expected_quantity"]) for line in counted),
        "animals_counted": sum(int(line["counted_quantity"]) for line in counted),
        "adjustments_applied": sum(1 for line in lines if line["adjustment_applied"]),
        "resolutions": resolutions,
        "unresolved_variances": len(unresolved),
        "threatened_variances": sum(1 for row in unresolved if row["threatened"]),
        "tanks_due": len(due_census(store, as_of=day)),
        "counters": counters,
    }
