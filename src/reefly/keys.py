"""Keys and access control: zones, locks, key copies and issues.

An aquarium has doors that matter -- life-support plant rooms,
chemical stores, animal holding, the cash office -- and keys are
how those doors stay shut. This module treats a key as a controlled
instrument, not a piece of metal in a drawer:

* **Sensitivity decides who may hold what.** Every lock sits in an
  access zone rated public, staff, restricted or critical. A key
  may only be issued to an active keeper whose role clears the
  zone: educators do not get restricted plant-room keys, and
  critical zones (chemical store, cash office) are senior,
  manager and technician only. Master and grand-master keys are
  senior/manager instruments whatever zone they open, because one
  lost master compromises every lock under it.
* **Issues are loans with a clock.** Change keys go out for up to
  ninety days, sub-masters thirty, masters seven and grand-masters
  one -- a grand-master is signed out for the job and signed back
  in the same day. One open issue per key, a cap on keys per
  keeper, and overdue issues surface in the due list by name.
* **A lost key rekeys the locks it opened.** Reporting a key lost
  opens a rekey job for its lock (or every lock in the zone for a
  master) and marks those locks rekey-required in the same
  transaction; no further key for a rekey-required lock may be
  issued, and completing the rekey destroys the old cabinet copies
  so the compromised bitting leaves circulation.
* **The cabinet is audited against the register.** An audit counts
  the keys physically present for a zone and names the missing and
  the unexpected -- a key that should be issued but is in the
  cabinet is as much a finding as one that is simply gone.
"""

from __future__ import annotations

import sqlite3

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import require_active_keeper
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_money_cents,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

SENSITIVITIES = ("public", "staff", "restricted", "critical")
ZONE_STATUSES = ("active", "retired")
LOCK_KINDS = ("mechanical", "electronic", "padlock", "cabinet", "safe")
LOCK_STATUSES = ("in-service", "faulty", "rekey-required", "decommissioned")
KEY_LEVELS = ("change", "sub-master", "master", "grand-master")
KEY_STATUSES = ("in-cabinet", "issued", "damaged", "lost", "destroyed")
ISSUE_STATUSES = ("issued", "returned", "lost")
RETURN_CONDITIONS = ("ok", "damaged")
REKEY_REASONS = ("lost-key", "scheduled", "damage", "staff-departure", "compromise")
REKEY_STATUSES = ("open", "completed", "cancelled")

#: Roles allowed to hold a key for each zone sensitivity.
CLEARANCE: dict[str, tuple[str, ...]] = {
    "public": (
        "senior-keeper",
        "keeper",
        "diver",
        "educator",
        "technician",
        "vet-tech",
        "manager",
    ),
    "staff": (
        "senior-keeper",
        "keeper",
        "diver",
        "educator",
        "technician",
        "vet-tech",
        "manager",
    ),
    "restricted": (
        "senior-keeper",
        "keeper",
        "diver",
        "technician",
        "vet-tech",
        "manager",
    ),
    "critical": ("senior-keeper", "technician", "manager"),
}
#: Roles allowed to hold each key level, whatever the zone.
LEVEL_CLEARANCE: dict[str, tuple[str, ...]] = {
    "change": CLEARANCE["public"],
    "sub-master": ("senior-keeper", "keeper", "technician", "manager"),
    "master": ("senior-keeper", "manager"),
    "grand-master": ("senior-keeper", "manager"),
}
#: Longest an issue of each level may run, in days.
MAX_ISSUE_DAYS = {"change": 90, "sub-master": 30, "master": 7, "grand-master": 1}
MAX_KEYS_PER_KEEPER = 10
AUDIT_INTERVAL_DAYS = 90
REKEY_DUE_DAYS = {
    "lost-key": 3,
    "compromise": 1,
    "damage": 7,
    "scheduled": 30,
    "staff-departure": 7,
}


def _zone_row(store: Store, code: str) -> Row:
    code = validate_code(code, "zone code")
    row = store.one("SELECT * FROM access_zones WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"zone {code} does not exist", code="zone_not_found")
    return row


def _lock_row(store: Store, code: str) -> Row:
    code = validate_code(code, "lock code")
    row = store.one("SELECT * FROM locks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"lock {code} does not exist", code="lock_not_found")
    return row


def _key_row(store: Store, code: str) -> Row:
    code = validate_code(code, "key code")
    row = store.one("SELECT * FROM key_copies WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"key {code} does not exist", code="key_not_found")
    return row


def _key_zone(store: Store, key: Row) -> Row:
    """The zone a key opens: its lock's zone, or its own for masters."""
    if key["lock_code"]:
        lock = _lock_row(store, str(key["lock_code"]))
        return _zone_row(store, str(lock["zone_code"]))
    return _zone_row(store, str(key["zone_code"]))


def create_zone(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    sensitivity: str = "staff",
    exhibit_code: str | None = None,
    description: str = "",
) -> Row:
    code = validate_code(code, "zone code")
    name = validate_text(name, "name")
    sensitivity = validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    description = optional_text(description, "description")
    with store.mutate(actor) as conn:
        if exhibit_code:
            exhibit_code = validate_code(exhibit_code, "exhibit code")
            if not conn.execute(
                "SELECT code FROM exhibits WHERE code = ?", (exhibit_code,)
            ).fetchone():
                raise NotFoundError(
                    f"exhibit {exhibit_code} does not exist",
                    code="exhibit_not_found",
                )
        if conn.execute(
            "SELECT code FROM access_zones WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"zone {code} already exists", code="zone_exists")
        conn.execute(
            "INSERT INTO access_zones (code, name, sensitivity,"
            " exhibit_code, description, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (code, name, sensitivity, exhibit_code, description, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "zone_created",
            "access_zone",
            code,
            f"{sensitivity} zone {name}",
        )
    return get_zone(store, code)


def get_zone(store: Store, code: str) -> Row:
    zone = dict(_zone_row(store, code))
    zone["locks"] = list_locks(store, zone_code=code)
    zone["keys_issued"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM key_issues i"
            " JOIN key_copies k ON k.code = i.key_code"
            " LEFT JOIN locks l ON l.code = k.lock_code"
            " WHERE i.status = 'issued'"
            " AND COALESCE(k.zone_code, l.zone_code) = ?",
            (zone["code"],),
        )
        or 0
    )
    last = store.one(
        "SELECT audited_on, verdict FROM key_audits WHERE zone_code = ?"
        " ORDER BY audited_on DESC, id DESC LIMIT 1",
        (zone["code"],),
    )
    zone["last_audit_on"] = last["audited_on"] if last else None
    zone["last_audit_verdict"] = last["verdict"] if last else None
    return zone


def list_zones(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM access_zones WHERE status = ? ORDER BY code",
            (validate_choice(status, ZONE_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM access_zones ORDER BY code")
    return [dict(row) for row in rows]


def set_zone_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, ZONE_STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, code)
        if zone["status"] == status:
            raise ConflictError(
                f"zone {zone['code']} is already {status}",
                code="status_unchanged",
            )
        if status == "retired":
            issued = int(
                conn.execute(
                    "SELECT COUNT(*) FROM key_issues i"
                    " JOIN key_copies k ON k.code = i.key_code"
                    " LEFT JOIN locks l ON l.code = k.lock_code"
                    " WHERE i.status = 'issued'"
                    " AND COALESCE(k.zone_code, l.zone_code) = ?",
                    (zone["code"],),
                ).fetchone()[0]
            )
            if issued:
                raise ConflictError(
                    f"zone {zone['code']} still has {issued} key(s)"
                    " issued; recover them before retiring it",
                    code="keys_still_issued",
                )
        conn.execute(
            "UPDATE access_zones SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), zone["code"]),
        )
        store.audit(
            conn,
            actor,
            "zone_status",
            "access_zone",
            str(zone["code"]),
            f"{zone['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_zone(store, code)


def create_lock(
    store: Store,
    actor: str,
    *,
    code: str,
    zone_code: str,
    location: str,
    kind: str = "mechanical",
    installed_on: str | None = None,
    rekey_interval_days: int = 1095,
    notes: str = "",
) -> Row:
    code = validate_code(code, "lock code")
    location = validate_text(location, "location")
    kind = validate_choice(kind, LOCK_KINDS, "kind")
    installed = date_or_today(installed_on, "installed_on")
    interval = validate_int(
        rekey_interval_days, "rekey_interval_days", minimum=30, maximum=3650
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code)
        if zone["status"] != "active":
            raise ConflictError(f"zone {zone['code']} is retired", code="zone_retired")
        if conn.execute("SELECT code FROM locks WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"lock {code} already exists", code="lock_exists")
        conn.execute(
            "INSERT INTO locks (code, zone_code, location, kind, status,"
            " installed_on, last_rekeyed_on, rekey_interval_days, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, 'in-service',"
            " ?, ?, ?, ?, ?, ?)",
            (
                code,
                zone["code"],
                location,
                kind,
                installed,
                installed,
                interval,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "lock_created",
            "lock",
            code,
            f"{kind} lock at {location} in zone {zone['code']}",
        )
    return get_lock(store, code)


def _decorate_lock(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["rekey_due_on"] = add_days(
        str(row["last_rekeyed_on"]), int(row["rekey_interval_days"])
    )
    row["rekey_overdue"] = (
        row["status"] == "in-service" and str(row["rekey_due_on"]) <= day
    )
    return row


def get_lock(store: Store, code: str, *, as_of: str | None = None) -> Row:
    lock = _decorate_lock(_lock_row(store, code), as_of=as_of)
    lock["keys"] = list_keys(store, lock_code=code)
    lock["open_rekeys"] = list_rekeys(store, lock_code=code, status="open")
    return lock


def list_locks(
    store: Store,
    *,
    zone_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, LOCK_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM locks{where} ORDER BY zone_code, code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_lock(row, as_of=as_of) for row in rows]


def set_lock_status(
    store: Store, actor: str, code: str, *, status: str, reason: str = ""
) -> Row:
    status = validate_choice(status, LOCK_STATUSES, "status")
    reason = optional_text(reason, "reason")
    with store.mutate(actor) as conn:
        lock = _lock_row(store, code)
        if lock["status"] == status:
            raise ConflictError(
                f"lock {lock['code']} is already {status}",
                code="status_unchanged",
            )
        if status == "rekey-required":
            raise ValidationError(
                "rekey-required is set by reporting a lost key or"
                " opening a rekey job, not by hand",
                code="use_rekey_job",
            )
        if lock["status"] == "rekey-required":
            raise ConflictError(
                f"lock {lock['code']} is rekey-required; complete or"
                " cancel the rekey job to change its status",
                code="rekey_pending",
            )
        if status == "decommissioned":
            issued = conn.execute(
                "SELECT i.id FROM key_issues i"
                " JOIN key_copies k ON k.code = i.key_code"
                " WHERE k.lock_code = ? AND i.status = 'issued'",
                (lock["code"],),
            ).fetchone()
            if issued:
                raise ConflictError(
                    f"lock {lock['code']} has a key issued",
                    code="keys_still_issued",
                )
        conn.execute(
            "UPDATE locks SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), lock["code"]),
        )
        store.audit(
            conn,
            actor,
            "lock_status",
            "lock",
            str(lock["code"]),
            f"{lock['status']} -> {status}" + (f" ({reason})" if reason else ""),
        )
    return get_lock(store, code)


def create_key(
    store: Store,
    actor: str,
    *,
    code: str,
    level: str = "change",
    lock_code: str | None = None,
    zone_code: str | None = None,
    serial: str = "",
    cabinet_location: str = "key cabinet",
    cut_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "key code")
    level = validate_choice(level, KEY_LEVELS, "level")
    serial = optional_text(serial, "serial", max_len=50)
    cabinet_location = validate_text(cabinet_location, "cabinet_location")
    cut = date_or_today(cut_on, "cut_on")
    notes = optional_text(notes, "notes")
    if level == "change" and not lock_code:
        raise ValidationError(
            "a change key must name the lock it opens", code="lock_required"
        )
    if level != "change" and not zone_code:
        raise ValidationError(
            f"a {level} key must name the zone it masters",
            code="zone_required",
        )
    if lock_code and zone_code:
        raise ValidationError(
            "name either a lock (change key) or a zone (master key)," " not both",
            code="lock_and_zone",
        )
    with store.mutate(actor) as conn:
        if lock_code:
            lock = _lock_row(store, lock_code)
            if lock["status"] == "decommissioned":
                raise ConflictError(
                    f"lock {lock['code']} is decommissioned",
                    code="lock_decommissioned",
                )
            if lock["status"] == "rekey-required":
                raise ConflictError(
                    f"lock {lock['code']} is rekey-required; cutting a"
                    " key to the compromised bitting is refused",
                    code="rekey_pending",
                )
            zone = _zone_row(store, str(lock["zone_code"]))
        else:
            zone = _zone_row(store, str(zone_code))
        if zone["status"] != "active":
            raise ConflictError(f"zone {zone['code']} is retired", code="zone_retired")
        if conn.execute(
            "SELECT code FROM key_copies WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"key {code} already exists", code="key_exists")
        if (
            serial
            and conn.execute(
                "SELECT code FROM key_copies WHERE serial = ?"
                " AND status != 'destroyed'",
                (serial,),
            ).fetchone()
        ):
            raise ConflictError(
                f"a live key already carries serial {serial}",
                code="serial_exists",
            )
        conn.execute(
            "INSERT INTO key_copies (code, level, lock_code, zone_code,"
            " serial, cabinet_location, status, cut_on, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?,"
            " 'in-cabinet', ?, ?, ?, ?)",
            (
                code,
                level,
                validate_code(lock_code, "lock code") if lock_code else None,
                validate_code(zone_code, "zone code") if zone_code else None,
                serial,
                cabinet_location,
                cut,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "key_cut",
            "key",
            code,
            f"{level} key for " f"{lock_code or zone_code} in {cabinet_location}",
        )
    return get_key(store, code)


def _decorate_key(store: Store, row: Row) -> Row:
    row = dict(row)
    zone = _key_zone(store, row)
    row["zone_code_resolved"] = zone["code"]
    row["sensitivity"] = zone["sensitivity"]
    open_issue = store.one(
        "SELECT id, keeper_code, issued_on, due_on FROM key_issues"
        " WHERE key_code = ? AND status = 'issued'",
        (row["code"],),
    )
    row["open_issue"] = open_issue
    return row


def get_key(store: Store, code: str) -> Row:
    key = _decorate_key(store, _key_row(store, code))
    key["issues"] = list_issues(store, key_code=code)
    return key


def list_keys(
    store: Store,
    *,
    lock_code: str | None = None,
    zone_code: str | None = None,
    status: str | None = None,
    level: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if lock_code is not None:
        clauses.append("lock_code = ?")
        params.append(validate_code(lock_code, "lock code"))
    if zone_code is not None:
        clauses.append("zone_code = ?")
        params.append(validate_code(zone_code, "zone code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, KEY_STATUSES, "status"))
    if level is not None:
        clauses.append("level = ?")
        params.append(validate_choice(level, KEY_LEVELS, "level"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM key_copies{where} ORDER BY level, code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_key(store, row) for row in rows]


def issue_key(
    store: Store,
    actor: str,
    key_code: str,
    *,
    keeper_code: str,
    due_on: str,
    issued_on: str | None = None,
    purpose: str = "",
) -> Row:
    day = date_or_today(issued_on, "issued_on")
    due = date_or_today(due_on, "due_on")
    purpose = optional_text(purpose, "purpose")
    if due < day:
        raise ValidationError("due date is before the issue date", code="date_order")
    with store.mutate(actor) as conn:
        key = _key_row(store, key_code)
        keeper = require_active_keeper(store, keeper_code, "hold a key")
        if key["status"] != "in-cabinet":
            raise ConflictError(
                f"key {key['code']} is {key['status']}; only a cabinet"
                " key can be issued",
                code="key_not_in_cabinet",
            )
        zone = _key_zone(store, key)
        if zone["status"] != "active":
            raise ConflictError(f"zone {zone['code']} is retired", code="zone_retired")
        if key["lock_code"]:
            lock = _lock_row(store, str(key["lock_code"]))
            if lock["status"] in ("rekey-required", "decommissioned"):
                raise ConflictError(
                    f"lock {lock['code']} is {lock['status']}; its keys"
                    " stay in the cabinet",
                    code="lock_not_in_service",
                )
        role = str(keeper["role"])
        if role not in CLEARANCE[str(zone["sensitivity"])]:
            raise ValidationError(
                f"a {role} may not hold keys for a"
                f" {zone['sensitivity']} zone ({zone['code']})",
                code="clearance_denied",
            )
        if role not in LEVEL_CLEARANCE[str(key["level"])]:
            raise ValidationError(
                f"a {role} may not hold a {key['level']} key",
                code="level_clearance_denied",
            )
        span = days_between(day, due)
        if span > MAX_ISSUE_DAYS[str(key["level"])]:
            raise ValidationError(
                f"a {key['level']} key may be issued for at most"
                f" {MAX_ISSUE_DAYS[str(key['level'])]} day(s);"
                f" {span} requested",
                code="issue_span_too_long",
            )
        held = int(
            conn.execute(
                "SELECT COUNT(*) FROM key_issues"
                " WHERE keeper_code = ? AND status = 'issued'",
                (keeper["code"],),
            ).fetchone()[0]
        )
        if held >= MAX_KEYS_PER_KEEPER:
            raise ConflictError(
                f"{keeper['code']} already holds {held} keys"
                f" (cap {MAX_KEYS_PER_KEEPER})",
                code="too_many_keys",
            )
        cursor = conn.execute(
            "INSERT INTO key_issues (key_code, keeper_code, issued_on,"
            " due_on, returned_on, status, purpose, condition_on_return,"
            " issued_by, returned_to, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, NULL, 'issued', ?, NULL, ?, NULL, '',"
            " ?, ?)",
            (
                key["code"],
                keeper["code"],
                day,
                due,
                purpose,
                actor,
                now_iso(),
                now_iso(),
            ),
        )
        issue_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE key_copies SET status = 'issued', updated_at = ?" " WHERE code = ?",
            (now_iso(), key["code"]),
        )
        store.audit(
            conn,
            actor,
            "key_issued",
            "key",
            str(key["code"]),
            f"{key['level']} key to {keeper['code']} until {due}",
        )
    return get_issue(store, issue_id)


def get_issue(store: Store, issue_id: int, *, as_of: str | None = None) -> Row:
    row = store.one(
        "SELECT * FROM key_issues WHERE id = ?",
        (validate_int(issue_id, "issue_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"key issue {issue_id} does not exist", code="issue_not_found"
        )
    return _decorate_issue(row, as_of=as_of)


def _decorate_issue(row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["days_overdue"] = (
        max(0, days_between(str(row["due_on"]), day))
        if row["status"] == "issued"
        else max(
            0,
            days_between(str(row["due_on"]), str(row["returned_on"] or row["due_on"])),
        )
    )
    return row


def list_issues(
    store: Store,
    *,
    key_code: str | None = None,
    keeper_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if key_code is not None:
        clauses.append("key_code = ?")
        params.append(validate_code(key_code, "key code"))
    if keeper_code is not None:
        clauses.append("keeper_code = ?")
        params.append(validate_code(keeper_code, "keeper code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ISSUE_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM key_issues{where}"  # noqa: S608
        " ORDER BY issued_on DESC, id DESC",
        tuple(params),
    )
    return [_decorate_issue(row, as_of=as_of) for row in rows]


def return_key(
    store: Store,
    actor: str,
    key_code: str,
    *,
    returned_on: str | None = None,
    condition: str = "ok",
    notes: str = "",
) -> Row:
    day = date_or_today(returned_on, "returned_on")
    condition = validate_choice(condition, RETURN_CONDITIONS, "condition")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        key = _key_row(store, key_code)
        issue = conn.execute(
            "SELECT * FROM key_issues WHERE key_code = ?" " AND status = 'issued'",
            (key["code"],),
        ).fetchone()
        if issue is None:
            raise ConflictError(
                f"key {key['code']} is not issued", code="key_not_issued"
            )
        if day < str(issue["issued_on"]):
            raise ValidationError("return predates the issue", code="date_order")
        conn.execute(
            "UPDATE key_issues SET status = 'returned', returned_on = ?,"
            " condition_on_return = ?, returned_to = ?, notes = ?,"
            " updated_at = ? WHERE id = ?",
            (day, condition, actor, notes, now_iso(), issue["id"]),
        )
        new_status = "in-cabinet" if condition == "ok" else "damaged"
        conn.execute(
            "UPDATE key_copies SET status = ?, updated_at = ?" " WHERE code = ?",
            (new_status, now_iso(), key["code"]),
        )
        late = max(0, days_between(str(issue["due_on"]), day))
        store.audit(
            conn,
            actor,
            "key_returned",
            "key",
            str(key["code"]),
            f"returned by {issue['keeper_code']} {condition}"
            + (f", {late} day(s) late" if late else ""),
        )
        issue_id = int(issue["id"])
    return get_issue(store, issue_id, as_of=day)


def _open_rekey(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    lock: Row,
    *,
    reason: str,
    day: str,
    notes: str,
) -> int:
    """Open a rekey job and mark the lock, inside the caller's txn."""
    existing = conn.execute(
        "SELECT id FROM rekey_jobs WHERE lock_code = ? AND status = 'open'",
        (lock["code"],),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cursor = conn.execute(
        "INSERT INTO rekey_jobs (lock_code, reason, opened_on, due_on,"
        " status, completed_on, completed_by, cost_cents, notes,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, 'open', NULL,"
        " NULL, 0, ?, ?, ?)",
        (
            lock["code"],
            reason,
            day,
            add_days(day, REKEY_DUE_DAYS[reason]),
            notes,
            now_iso(),
            now_iso(),
        ),
    )
    conn.execute(
        "UPDATE locks SET status = 'rekey-required', updated_at = ?" " WHERE code = ?",
        (now_iso(), lock["code"]),
    )
    store.audit(
        conn,
        actor,
        "rekey_opened",
        "lock",
        str(lock["code"]),
        f"rekey required ({reason})",
    )
    return int(cursor.lastrowid or 0)


def report_key_lost(
    store: Store,
    actor: str,
    key_code: str,
    *,
    reported_on: str | None = None,
    reported_by: str = "",
    notes: str = "",
) -> Row:
    day = date_or_today(reported_on, "reported_on")
    reported_by = optional_text(reported_by, "reported_by", max_len=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        key = _key_row(store, key_code)
        if key["status"] in ("lost", "destroyed"):
            raise ConflictError(
                f"key {key['code']} is already {key['status']}",
                code="key_already_lost",
            )
        issue = conn.execute(
            "SELECT * FROM key_issues WHERE key_code = ?" " AND status = 'issued'",
            (key["code"],),
        ).fetchone()
        if issue is not None:
            conn.execute(
                "UPDATE key_issues SET status = 'lost', returned_on = ?,"
                " notes = ?, updated_at = ? WHERE id = ?",
                (day, notes, now_iso(), issue["id"]),
            )
        conn.execute(
            "UPDATE key_copies SET status = 'lost', updated_at = ?" " WHERE code = ?",
            (now_iso(), key["code"]),
        )
        if key["lock_code"]:
            locks = [_lock_row(store, str(key["lock_code"]))]
        else:
            locks = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM locks WHERE zone_code = ?"
                    " AND status != 'decommissioned' ORDER BY code",
                    (key["zone_code"],),
                ).fetchall()
            ]
        rekey_ids = [
            _open_rekey(
                store,
                conn,
                actor,
                lock,
                reason="lost-key",
                day=day,
                notes=f"key {key['code']} lost",
            )
            for lock in locks
        ]
        store.audit(
            conn,
            actor,
            "key_lost",
            "key",
            str(key["code"]),
            f"{key['level']} key reported lost"
            + (f" by {reported_by}" if reported_by else "")
            + f"; {len(rekey_ids)} rekey job(s) opened",
        )
    result = get_key(store, key_code)
    result["rekey_job_ids"] = rekey_ids
    return result


def destroy_key(
    store: Store,
    actor: str,
    key_code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    reason = validate_text(reason, "reason")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        key = _key_row(store, key_code)
        if key["status"] not in ("in-cabinet", "damaged"):
            raise ConflictError(
                f"key {key['code']} is {key['status']}; only a cabinet"
                " or damaged key can be destroyed",
                code="key_not_destroyable",
            )
        conn.execute(
            "UPDATE key_copies SET status = 'destroyed', updated_at = ?"
            " WHERE code = ?",
            (now_iso(), key["code"]),
        )
        store.audit(
            conn,
            actor,
            "key_destroyed",
            "key",
            str(key["code"]),
            f"destroyed on {day}: {reason}",
        )
    return get_key(store, key_code)


def open_rekey(
    store: Store,
    actor: str,
    lock_code: str,
    *,
    reason: str = "scheduled",
    opened_on: str | None = None,
    notes: str = "",
) -> Row:
    reason = validate_choice(reason, REKEY_REASONS, "reason")
    day = date_or_today(opened_on, "opened_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        lock = _lock_row(store, lock_code)
        if lock["status"] == "decommissioned":
            raise ConflictError(
                f"lock {lock['code']} is decommissioned",
                code="lock_decommissioned",
            )
        if conn.execute(
            "SELECT id FROM rekey_jobs WHERE lock_code = ?" " AND status = 'open'",
            (lock["code"],),
        ).fetchone():
            raise ConflictError(
                f"lock {lock['code']} already has an open rekey job",
                code="rekey_already_open",
            )
        job_id = _open_rekey(
            store, conn, actor, lock, reason=reason, day=day, notes=notes
        )
    return get_rekey(store, job_id)


def get_rekey(store: Store, job_id: int, *, as_of: str | None = None) -> Row:
    row = store.one(
        "SELECT * FROM rekey_jobs WHERE id = ?",
        (validate_int(job_id, "job_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"rekey job {job_id} does not exist", code="rekey_not_found"
        )
    result = dict(row)
    day = as_of or today_iso()
    result["days_overdue"] = (
        max(0, days_between(str(row["due_on"]), day)) if row["status"] == "open" else 0
    )
    return result


def list_rekeys(
    store: Store,
    *,
    lock_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if lock_code is not None:
        clauses.append("lock_code = ?")
        params.append(validate_code(lock_code, "lock code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, REKEY_STATUSES, "status"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM rekey_jobs{where} ORDER BY due_on, id",  # noqa: S608
        tuple(params),
    )
    return [get_rekey(store, int(row["id"]), as_of=as_of) for row in rows]


def complete_rekey(
    store: Store,
    actor: str,
    job_id: int,
    *,
    completed_by: str,
    completed_on: str | None = None,
    cost: str | int | None = None,
    notes: str = "",
) -> Row:
    completed_by = validate_text(completed_by, "completed_by", max_len=100)
    day = date_or_today(completed_on, "completed_on")
    cost_cents = parse_money_cents(str(cost), "cost") if cost is not None else 0
    if cost_cents < 0:
        raise ValidationError("cost cannot be negative", code="invalid_money")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        job = get_rekey(store, job_id)
        if job["status"] != "open":
            raise ConflictError(
                f"rekey job {job_id} is {job['status']}",
                code="rekey_not_open",
            )
        if day < str(job["opened_on"]):
            raise ValidationError("completion predates the job", code="date_order")
        issued_old = conn.execute(
            "SELECT k.code FROM key_copies k"
            " JOIN key_issues i ON i.key_code = k.code"
            " WHERE k.lock_code = ? AND i.status = 'issued'",
            (job["lock_code"],),
        ).fetchall()
        if issued_old:
            codes = ", ".join(str(row["code"]) for row in issued_old)
            raise ConflictError(
                f"old key(s) {codes} are still issued; recover them"
                " before the bitting changes under their holders",
                code="keys_still_issued",
            )
        conn.execute(
            "UPDATE rekey_jobs SET status = 'completed',"
            " completed_on = ?, completed_by = ?, cost_cents = ?,"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE id = ?",
            (day, completed_by, cost_cents, notes, notes, now_iso(), job_id),
        )
        conn.execute(
            "UPDATE locks SET status = 'in-service',"
            " last_rekeyed_on = ?, updated_at = ? WHERE code = ?",
            (day, now_iso(), job["lock_code"]),
        )
        # The old bitting leaves circulation with the rekey.
        cursor = conn.execute(
            "UPDATE key_copies SET status = 'destroyed', updated_at = ?"
            " WHERE lock_code = ? AND status IN ('in-cabinet', 'damaged')",
            (now_iso(), job["lock_code"]),
        )
        store.audit(
            conn,
            actor,
            "rekey_completed",
            "lock",
            str(job["lock_code"]),
            f"rekeyed by {completed_by} for {cost_cents} cents;"
            f" {cursor.rowcount} old key(s) destroyed",
        )
    return get_rekey(store, job_id)


def cancel_rekey(store: Store, actor: str, job_id: int, *, reason: str) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        job = get_rekey(store, job_id)
        if job["status"] != "open":
            raise ConflictError(
                f"rekey job {job_id} is {job['status']}",
                code="rekey_not_open",
            )
        if job["reason"] in ("lost-key", "compromise"):
            raise ConflictError(
                "a rekey opened by a lost or compromised key cannot"
                " be cancelled; the lock stays compromised until it"
                " is rekeyed",
                code="rekey_not_cancellable",
            )
        conn.execute(
            "UPDATE rekey_jobs SET status = 'cancelled', notes = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), job_id),
        )
        conn.execute(
            "UPDATE locks SET status = 'in-service', updated_at = ?"
            " WHERE code = ? AND status = 'rekey-required'",
            (now_iso(), job["lock_code"]),
        )
        store.audit(
            conn,
            actor,
            "rekey_cancelled",
            "lock",
            str(job["lock_code"]),
            f"rekey cancelled: {reason}",
        )
    return get_rekey(store, job_id)


def record_audit(
    store: Store,
    actor: str,
    *,
    auditor: str,
    found_key_codes: str = "",
    zone_code: str | None = None,
    audited_on: str | None = None,
    notes: str = "",
) -> Row:
    auditor = validate_text(auditor, "auditor", max_len=100)
    day = date_or_today(audited_on, "audited_on")
    notes = optional_text(notes, "notes")
    found = [
        validate_code(part, "key code")
        for part in found_key_codes.split(",")
        if part.strip()
    ]
    with store.mutate(actor) as conn:
        zone = _zone_row(store, zone_code) if zone_code else None
        expected_rows = conn.execute(
            "SELECT k.code FROM key_copies k"  # noqa: S608
            " LEFT JOIN locks l ON l.code = k.lock_code"
            " WHERE k.status = 'in-cabinet'"
            + (" AND COALESCE(k.zone_code, l.zone_code) = ?" if zone else ""),
            (zone["code"],) if zone else (),
        ).fetchall()
        expected = sorted(str(row["code"]) for row in expected_rows)
        missing = sorted(set(expected) - set(found))
        unexpected = sorted(set(found) - set(expected))
        verdict = "fail" if (missing or unexpected) else "pass"
        cursor = conn.execute(
            "INSERT INTO key_audits (zone_code, audited_on, auditor,"
            " expected_count, found_count, missing_keys,"
            " unexpected_keys, verdict, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                zone["code"] if zone else None,
                day,
                auditor,
                len(expected),
                len(set(found)),
                ",".join(missing),
                ",".join(unexpected),
                verdict,
                notes,
                now_iso(),
            ),
        )
        audit_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "key_audit",
            "access_zone",
            str(zone["code"]) if zone else "ALL",
            f"cabinet audit {verdict}: {len(expected)} expected,"
            f" {len(missing)} missing,"
            f" {len(unexpected)} unexpected",
        )
    row = store.one("SELECT * FROM key_audits WHERE id = ?", (audit_id,))
    return dict(row) if row else {}


def list_audits(
    store: Store, *, zone_code: str | None = None, limit: int = 50
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=500)
    if zone_code is not None:
        return store.all(
            "SELECT * FROM key_audits WHERE zone_code = ?"
            " ORDER BY audited_on DESC, id DESC LIMIT ?",
            (validate_code(zone_code, "zone code"), limit),
        )
    return store.all(
        "SELECT * FROM key_audits ORDER BY audited_on DESC, id DESC" " LIMIT ?",
        (limit,),
    )


def keys_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    overdue = [
        issue
        for issue in list_issues(store, status="issued", as_of=day)
        if int(issue["days_overdue"]) > 0
    ]
    rekeys = list_rekeys(store, status="open", as_of=day)
    locks = list_locks(store, as_of=day)
    audits_due = []
    for zone in list_zones(store, status="active"):
        if zone["sensitivity"] not in ("restricted", "critical"):
            continue
        last = store.one(
            "SELECT MAX(audited_on) AS latest FROM key_audits"
            " WHERE zone_code = ? OR zone_code IS NULL",
            (zone["code"],),
        )
        latest = last["latest"] if last else None
        if latest is None or days_between(str(latest), day) > AUDIT_INTERVAL_DAYS:
            audits_due.append(
                {
                    "zone_code": zone["code"],
                    "sensitivity": zone["sensitivity"],
                    "last_audit_on": latest,
                }
            )
    return {
        "as_of": day,
        "overdue_issues": overdue,
        "open_rekeys": rekeys,
        "rekey_overdue_locks": [lock for lock in locks if lock["rekey_overdue"]],
        "faulty_locks": [lock for lock in locks if lock["status"] == "faulty"],
        "audits_due": audits_due,
        "damaged_keys": list_keys(store, status="damaged"),
    }


def keys_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_status = {
        status: len(list_keys(store, status=status)) for status in KEY_STATUSES
    }
    by_level = {level: len(list_keys(store, level=level)) for level in KEY_LEVELS}
    holders = store.all(
        "SELECT keeper_code, COUNT(*) AS keys_held FROM key_issues"
        " WHERE status = 'issued' GROUP BY keeper_code"
        " ORDER BY keys_held DESC, keeper_code"
    )
    costs = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM rekey_jobs"
        " WHERE status = 'completed'"
    )
    audits = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(verdict = 'pass'), 0) AS passed FROM key_audits"
    )
    due = keys_due(store, as_of=day)
    return {
        "as_of": day,
        "zones": len(list_zones(store, status="active")),
        "locks": len(list_locks(store)),
        "keys_by_status": by_status,
        "keys_by_level": by_level,
        "holders": holders,
        "overdue_issues": len(due["overdue_issues"]),
        "open_rekeys": len(due["open_rekeys"]),
        "rekey_cost_cents_total": int(costs["total"]) if costs else 0,
        "audits_total": int(audits["total"]) if audits else 0,
        "audits_passed": int(audits["passed"]) if audits else 0,
    }
