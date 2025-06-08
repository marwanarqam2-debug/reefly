"""Animal identification marks: tags, bands and photo-ID.

The specimen register knows codes; the animal in the tank carries
whatever the keeper can actually read off it. When a PIT tag is
scanned during a health check, something has to say which specimen
that number belongs to, whether it is still the live mark, and
when it was last verified -- a tag that migrated or fell out
silently turns two similar animals into one record.

* A mark has a kind (pit-tag, external-tag, band, fin-clip,
  photo-id, tattoo, elastomer), a code unique among live marks
  across the whole collection, and an applied date/method. Kinds
  that identify an individual (everything except photo-id, which
  can describe a group's pattern catalogue) require a specimen
  record of quantity one: a PIT tag cannot identify four clownfish.
* Marks walk active -> lost / removed / replaced. Losing a mark
  needs a reason and leaves the specimen flagged as unmarked until
  a replacement is applied; replacing links old and new so the
  chain of identity is never broken. A code freed by a lost mark
  may not be reissued to a different animal -- that is how records
  cross -- but the same specimen may be re-marked with it.
* Verification is scheduled by kind: scannable and readable marks
  are re-read on an interval, photo-ID is re-matched less often.
  A verification that reads a different code than expected is a
  mismatch incident: it is recorded, the mark is flagged, and it
  stays flagged until a clean verification or a replacement.
* The due list and report answer the collection manager's
  questions: which live animals have no live mark, which marks are
  overdue verification, and where mismatches are unresolved.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    percent,
    today_iso,
    validate_choice,
    validate_int,
    validate_text,
)

KINDS = (
    "pit-tag",
    "external-tag",
    "band",
    "fin-clip",
    "photo-id",
    "tattoo",
    "elastomer",
)
STATUSES = ("active", "lost", "removed", "replaced")
#: Days between verifications by kind.
VERIFY_INTERVAL_DAYS = {
    "pit-tag": 180,
    "external-tag": 90,
    "band": 90,
    "fin-clip": 365,
    "photo-id": 365,
    "tattoo": 365,
    "elastomer": 180,
}
#: Kinds that identify one individual animal.
INDIVIDUAL_KINDS = tuple(k for k in KINDS if k != "photo-id")


def _mark_row(store: Store, mark_id: int) -> Row:
    mark_id = validate_int(mark_id, "mark_id", minimum=1)
    row = store.one(
        "SELECT m.*, sp.species_code, sp.status AS specimen_status"
        " FROM identification_marks m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
        " WHERE m.id = ?",
        (mark_id,),
    )
    if row is None:
        raise NotFoundError(
            f"identification mark {mark_id} does not exist",
            code="mark_not_found",
        )
    return row


def _decorate(row: Row, as_of: str) -> Row:
    row = dict(row)
    interval = VERIFY_INTERVAL_DAYS[str(row["kind"])]
    last = row["last_verified_on"] or row["applied_on"]
    row["verify_interval_days"] = interval
    row["verify_due_on"] = add_days(str(last), interval)
    row["verification_overdue"] = bool(
        row["status"] == "active" and str(row["verify_due_on"]) <= as_of
    )
    row["mismatch_open"] = bool(row["mismatch_open"])
    return row


def get_mark(store: Store, mark_id: int, *, as_of: str | None = None) -> Row:
    return _decorate(_mark_row(store, mark_id), date_or_today(as_of, "as_of"))


def apply_mark(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    kind: str,
    code: str,
    applied_on: str | None = None,
    location: str = "",
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, KINDS, "kind")
    code = validate_text(code, "code", max_len=80)
    day = date_or_today(applied_on, "applied_on")
    if day > today_iso():
        raise ValidationError(
            "a mark cannot be applied in the future",
            code="applied_in_future",
        )
    location = optional_text(location, "location", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " marks go on live animals in the building",
                code="specimen_not_present",
            )
        if kind in INDIVIDUAL_KINDS and int(specimen["quantity"]) != 1:
            raise ValidationError(
                f"a {kind} identifies one animal, but"
                f" {specimen['code']} is a group of"
                f" {specimen['quantity']}; split the record or use"
                " photo-id for the group",
                code="mark_needs_individual",
            )
        if day < str(specimen["acquired_on"]):
            raise ValidationError(
                f"applied {day} before acquisition" f" {specimen['acquired_on']}",
                code="applied_before_acquisition",
            )
        live = conn.execute(
            "SELECT id, specimen_code FROM identification_marks"
            " WHERE code = ? AND status = 'active'",
            (code,),
        ).fetchone()
        if live:
            raise ConflictError(
                f"mark code {code} is already live on" f" {live[1]} (mark {live[0]})",
                code="mark_code_in_use",
            )
        previous = conn.execute(
            "SELECT specimen_code FROM identification_marks"
            " WHERE code = ? ORDER BY id DESC LIMIT 1",
            (code,),
        ).fetchone()
        if previous and previous[0] != specimen["code"]:
            raise ConflictError(
                f"mark code {code} belonged to {previous[0]};"
                " reissuing it to a different animal crosses the"
                " records -- use a fresh code",
                code="mark_code_reissued",
            )
        same_kind = conn.execute(
            "SELECT id FROM identification_marks WHERE specimen_code = ?"
            " AND kind = ? AND status = 'active'",
            (specimen["code"], kind),
        ).fetchone()
        if same_kind:
            raise ConflictError(
                f"{specimen['code']} already has an active {kind}"
                f" (mark {same_kind[0]}); replace it instead of"
                " stacking a second",
                code="mark_kind_already_active",
            )
        cursor = conn.execute(
            "INSERT INTO identification_marks (specimen_code, kind,"
            " code, status, applied_on, applied_by, location, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                kind,
                code,
                day,
                actor,
                location,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        mark_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "mark_apply",
            "identification_mark",
            str(mark_id),
            f"{kind} {code} on {specimen['code']}",
        )
    return get_mark(store, mark_id)


def list_marks(
    store: Store,
    *,
    specimen_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[str] = []
    if specimen_code is not None:
        clauses.append("m.specimen_code = ?")
        params.append(str(get_specimen(store, specimen_code)["code"]))
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(validate_choice(kind, KINDS, "kind"))
    if status is not None:
        clauses.append("m.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    sql = (
        "SELECT m.*, sp.species_code, sp.status AS specimen_status"
        " FROM identification_marks m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY m.specimen_code, m.id"
    return [_decorate(row, day) for row in store.all(sql, tuple(params))]


def lookup_code(store: Store, code: str) -> Row:
    """Resolve a scanned/read code to its specimen and mark state."""
    code = validate_text(code, "code", max_len=80)
    row = store.one(
        "SELECT m.*, sp.species_code, sp.status AS specimen_status,"
        " sp.tank_code FROM identification_marks m"
        " JOIN specimens sp ON sp.code = m.specimen_code"
        " WHERE m.code = ? ORDER BY (m.status = 'active') DESC, m.id DESC"
        " LIMIT 1",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"no identification mark carries code {code}",
            code="mark_code_unknown",
        )
    return _decorate(row, today_iso())


def verify_mark(
    store: Store,
    actor: str,
    mark_id: int,
    *,
    read_code: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    read_code = validate_text(read_code, "read_code", max_len=80)
    day = date_or_today(on, "on")
    if day > today_iso():
        raise ValidationError(
            "a verification cannot be dated in the future",
            code="verified_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        mark = _mark_row(store, mark_id)
        if mark["status"] != "active":
            raise ConflictError(
                f"mark {mark_id} is {mark['status']}; only an active" " mark verifies",
                code="mark_not_active",
            )
        if day < str(mark["applied_on"]):
            raise ValidationError(
                f"verified {day} before the mark was applied" f" {mark['applied_on']}",
                code="verified_before_applied",
            )
        matched = read_code == str(mark["code"])
        conn.execute(
            "INSERT INTO mark_verifications (mark_id, verified_on,"
            " read_code, matched, verified_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (mark_id, day, read_code, 1 if matched else 0, actor, notes, now_iso()),
        )
        if matched:
            conn.execute(
                "UPDATE identification_marks SET last_verified_on = ?,"
                " mismatch_open = 0, updated_at = ? WHERE id = ?",
                (day, now_iso(), mark_id),
            )
        else:
            conn.execute(
                "UPDATE identification_marks SET mismatch_open = 1,"
                " updated_at = ? WHERE id = ?",
                (now_iso(), mark_id),
            )
            store.audit(
                conn,
                actor,
                "mark_mismatch",
                "identification_mark",
                str(mark_id),
                f"expected {mark['code']} on {mark['specimen_code']},"
                f" read {read_code}",
            )
    result = get_mark(store, mark_id)
    result["matched"] = matched
    result["read_code"] = read_code
    return result


def list_verifications(store: Store, mark_id: int) -> list[Row]:
    mark = _mark_row(store, mark_id)
    rows = store.all(
        "SELECT * FROM mark_verifications WHERE mark_id = ?"
        " ORDER BY verified_on, id",
        (mark["id"],),
    )
    for row in rows:
        row["matched"] = bool(row["matched"])
    return rows


def _close_mark(
    store: Store,
    actor: str,
    mark_id: int,
    *,
    status: str,
    reason: str,
    on: str | None,
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        mark = _mark_row(store, mark_id)
        if mark["status"] != "active":
            raise ConflictError(
                f"mark {mark_id} is already {mark['status']}",
                code="mark_not_active",
            )
        if day < str(mark["applied_on"]):
            raise ValidationError(
                f"closed {day} before the mark was applied" f" {mark['applied_on']}",
                code="closed_before_applied",
            )
        conn.execute(
            "UPDATE identification_marks SET status = ?, closed_on = ?,"
            " close_reason = ?, mismatch_open = 0, updated_at = ?"
            " WHERE id = ?",
            (status, day, reason, now_iso(), mark_id),
        )
        store.audit(
            conn,
            actor,
            f"mark_{status}",
            "identification_mark",
            str(mark_id),
            f"{mark['kind']} {mark['code']} on" f" {mark['specimen_code']}: {reason}",
        )
    return get_mark(store, mark_id)


def mark_lost(
    store: Store,
    actor: str,
    mark_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _close_mark(store, actor, mark_id, status="lost", reason=reason, on=on)


def remove_mark(
    store: Store,
    actor: str,
    mark_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    return _close_mark(store, actor, mark_id, status="removed", reason=reason, on=on)


def replace_mark(
    store: Store,
    actor: str,
    mark_id: int,
    *,
    new_code: str,
    reason: str,
    on: str | None = None,
    location: str = "",
) -> Row:
    """Close the old mark as replaced and apply its successor."""
    reason = validate_text(reason, "reason", max_len=300)
    new_code = validate_text(new_code, "new_code", max_len=80)
    day = date_or_today(on, "on")
    location = optional_text(location, "location", max_len=120)
    with store.mutate(actor) as conn:
        mark = _mark_row(store, mark_id)
        if mark["status"] != "active":
            raise ConflictError(
                f"mark {mark_id} is {mark['status']}; only an active"
                " mark is replaced",
                code="mark_not_active",
            )
        if new_code == str(mark["code"]):
            raise ValidationError(
                "the replacement carries the same code; verify the"
                " existing mark instead",
                code="replacement_same_code",
            )
        live = conn.execute(
            "SELECT id, specimen_code FROM identification_marks"
            " WHERE code = ? AND status = 'active'",
            (new_code,),
        ).fetchone()
        if live:
            raise ConflictError(
                f"mark code {new_code} is already live on {live[1]}",
                code="mark_code_in_use",
            )
        previous = conn.execute(
            "SELECT specimen_code FROM identification_marks"
            " WHERE code = ? ORDER BY id DESC LIMIT 1",
            (new_code,),
        ).fetchone()
        if previous and previous[0] != mark["specimen_code"]:
            raise ConflictError(
                f"mark code {new_code} belonged to {previous[0]};"
                " reissuing it crosses the records",
                code="mark_code_reissued",
            )
        conn.execute(
            "UPDATE identification_marks SET status = 'replaced',"
            " closed_on = ?, close_reason = ?, mismatch_open = 0,"
            " updated_at = ? WHERE id = ?",
            (day, reason, now_iso(), mark_id),
        )
        cursor = conn.execute(
            "INSERT INTO identification_marks (specimen_code, kind,"
            " code, status, applied_on, applied_by, location,"
            " replaces_id, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?, '', ?, ?)",
            (
                mark["specimen_code"],
                mark["kind"],
                new_code,
                day,
                actor,
                location or mark["location"],
                mark_id,
                now_iso(),
                now_iso(),
            ),
        )
        new_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "mark_replace",
            "identification_mark",
            str(mark_id),
            f"{mark['kind']} {mark['code']} -> {new_code} on"
            f" {mark['specimen_code']}: {reason}",
        )
    result = get_mark(store, new_id)
    result["replaces_id"] = mark_id
    return result


def identification_due(store: Store, *, as_of: str | None = None) -> Row:
    """Overdue verifications, open mismatches and unmarked animals."""
    day = date_or_today(as_of, "as_of")
    overdue = [
        m
        for m in list_marks(store, status="active", as_of=day)
        if m["verification_overdue"]
    ]
    for mark in overdue:
        mark["days_overdue"] = days_between(str(mark["verify_due_on"]), day)
    overdue.sort(key=lambda m: -int(m["days_overdue"]))
    mismatches = [
        m for m in list_marks(store, status="active", as_of=day) if m["mismatch_open"]
    ]
    unmarked = store.all(
        "SELECT sp.code AS specimen_code, sp.species_code,"
        " sp.tank_code, sp.quantity FROM specimens sp"
        " WHERE sp.status IN ('resident', 'quarantine')"
        " AND sp.quantity = 1"
        " AND NOT EXISTS (SELECT 1 FROM identification_marks m"
        "   WHERE m.specimen_code = sp.code AND m.status = 'active')"
        " ORDER BY sp.code"
    )
    return {
        "as_of": day,
        "overdue_verifications": overdue,
        "open_mismatches": mismatches,
        "unmarked_individuals": unmarked,
    }


def identification_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    totals = (
        store.one(
            "SELECT COUNT(*) AS marks,"
            " COALESCE(SUM(status = 'active'), 0) AS active,"
            " COALESCE(SUM(status = 'lost'), 0) AS lost,"
            " COALESCE(SUM(status = 'removed'), 0) AS removed,"
            " COALESCE(SUM(status = 'replaced'), 0) AS replaced,"
            " COALESCE(SUM(mismatch_open), 0) AS open_mismatches"
            " FROM identification_marks"
        )
        or {}
    )
    individuals = store.scalar(
        "SELECT COUNT(*) FROM specimens"
        " WHERE status IN ('resident', 'quarantine') AND quantity = 1"
    )
    marked = store.scalar(
        "SELECT COUNT(DISTINCT specimen_code)"
        " FROM identification_marks WHERE status = 'active'"
    )
    verifications = (
        store.one(
            "SELECT COUNT(*) AS total,"
            " COALESCE(SUM(matched = 0), 0) AS mismatched"
            " FROM mark_verifications"
        )
        or {}
    )
    due = identification_due(store, as_of=day)
    return {
        "as_of": day,
        "marks": int(totals.get("marks") or 0),
        "active": int(totals.get("active") or 0),
        "lost": int(totals.get("lost") or 0),
        "removed": int(totals.get("removed") or 0),
        "replaced": int(totals.get("replaced") or 0),
        "open_mismatches": int(totals.get("open_mismatches") or 0),
        "individuals": int(individuals or 0),
        "marked_individuals": int(marked or 0),
        "marked_percent": (
            percent(int(marked or 0), int(individuals or 0)) if individuals else None
        ),
        "verifications": int(verifications.get("total") or 0),
        "mismatched_verifications": int(verifications.get("mismatched") or 0),
        "overdue_verifications": len(due["overdue_verifications"]),
        "unmarked_individuals": len(due["unmarked_individuals"]),
    }
