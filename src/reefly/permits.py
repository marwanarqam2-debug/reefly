"""Permit to work: hot work, confined spaces, isolation, height.

The dangerous jobs in an aquarium -- welding beside a sump,
entering a filter pit, isolating a pump circuit, rigging over an
open tank -- run under a written permit, because the controls have
to exist before the work starts, not be remembered during it:

* **A permit is approved by someone else.** The requester cannot
  approve their own permit; approval, activation, suspension,
  extension and close-out are separate recorded events, so the
  paper trail shows who accepted the risk and when.
* **Each kind carries its own controls.** Hot work is a single-day
  permit with a fire watch of at least thirty minutes after the
  last spark. Confined-space entry needs a rescue plan and a
  passing gas test (oxygen, flammables, hydrogen sulphide, carbon
  monoxide) on the day of entry -- and a failing test while the
  permit is active suspends it immediately. Work at height needs
  a rescue plan; electrical work needs at least one recorded
  isolation point with a lock number before it can go live, and
  every lock must come off before close-out.
* **Validity windows are short on purpose.** Each kind has a
  maximum span; extending a permit cannot stretch it past that
  span from its first day, so stale permits die and are reissued
  against current conditions instead of drifting on.
* **Permits conflict.** Hot work cannot run active beside chemical
  handling or an open confined space on the same tank or in the
  same exhibit area; the second activation is refused and names
  the permit in the way.
* **Close-out is evidence, not a shrug.** Closing requires the
  area restored, isolations removed and, for hot work, the fire
  watch actually stood for the minutes promised. The due list
  names active permits past their validity, suspended permits
  waiting on a fresh gas test, and approvals about to lapse.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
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
    "hot-work",
    "confined-space",
    "working-at-height",
    "electrical",
    "chemical-handling",
    "excavation",
)
STATUSES = ("draft", "approved", "active", "suspended", "closed", "cancelled")
#: Longest span, in days inclusive, a permit of each kind may cover.
MAX_SPAN_DAYS = {
    "hot-work": 1,
    "confined-space": 1,
    "working-at-height": 7,
    "electrical": 7,
    "chemical-handling": 3,
    "excavation": 14,
}
#: Kinds that must carry a written rescue plan.
RESCUE_PLAN_KINDS = ("confined-space", "working-at-height")
#: Kind pairs that may not be active in the same place at once.
INCOMPATIBLE = (
    frozenset({"hot-work", "chemical-handling"}),
    frozenset({"hot-work", "confined-space"}),
    frozenset({"electrical", "confined-space"}),
)
MIN_FIRE_WATCH_MINUTES = 30
#: Gas-test pass bands for confined-space entry.
OXYGEN_MIN_PERCENT = 19.5
OXYGEN_MAX_PERCENT = 23.5
LEL_MAX_PERCENT = 10.0
H2S_MAX_PPM = 10.0
CO_MAX_PPM = 35.0

_OPEN_STATUSES = ("draft", "approved", "active", "suspended")


def gas_verdict(
    oxygen_percent: float, lel_percent: float, h2s_ppm: float, co_ppm: float
) -> str:
    """Pass only inside every entry band; one bad gas fails the test."""
    if not OXYGEN_MIN_PERCENT <= oxygen_percent <= OXYGEN_MAX_PERCENT:
        return "fail"
    if lel_percent >= LEL_MAX_PERCENT:
        return "fail"
    if h2s_ppm >= H2S_MAX_PPM:
        return "fail"
    if co_ppm >= CO_MAX_PPM:
        return "fail"
    return "pass"


def max_span_days(kind: str) -> int:
    """Inclusive validity span ceiling for a permit kind."""
    return MAX_SPAN_DAYS[validate_choice(kind, KINDS, "kind")]


def _permit_row(store: Store, code: str) -> Row:
    code = validate_code(code, "permit code")
    row = store.one("SELECT * FROM work_permits WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"permit {code} does not exist", code="permit_not_found")
    return row


def _event(
    store: Store,
    conn: object,
    actor: str,
    permit_code: str,
    kind: str,
    on: str,
    notes: str,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "INSERT INTO permit_events (permit_code, kind, event_on, by_whom,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (permit_code, kind, on, actor, notes, now_iso()),
    )


def _decorate(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["span_days"] = days_between(str(row["valid_from"]), str(row["valid_to"])) + 1
    row["days_left"] = days_between(day, str(row["valid_to"]))
    row["expired"] = row["status"] in _OPEN_STATUSES and str(row["valid_to"]) < day
    row["open_isolations"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM permit_isolations"
            " WHERE permit_code = ? AND removed_on IS NULL",
            (row["code"],),
        )
        or 0
    )
    row["isolations"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM permit_isolations WHERE permit_code = ?",
            (row["code"],),
        )
        or 0
    )
    latest = store.one(
        "SELECT tested_on, verdict FROM permit_gas_tests"
        " WHERE permit_code = ? ORDER BY tested_on DESC, id DESC LIMIT 1",
        (row["code"],),
    )
    row["last_gas_test_on"] = latest["tested_on"] if latest else None
    row["last_gas_verdict"] = latest["verdict"] if latest else None
    return row


def get_permit(store: Store, code: str, *, as_of: str | None = None) -> Row:
    result = _decorate(store, _permit_row(store, code), as_of=as_of)
    result["isolation_points"] = list_isolations(store, code)
    result["gas_tests"] = list_gas_tests(store, code)
    result["events"] = list_events(store, code)
    return result


def create_permit(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    title: str,
    requested_by: str,
    valid_from: str,
    valid_to: str,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    location: str = "",
    crew_size: int = 1,
    fire_watch_minutes: int | None = None,
    rescue_plan: str = "",
    risk_assessment_ref: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "permit code")
    kind = validate_choice(kind, KINDS, "kind")
    title = validate_text(title, "title")
    requested_by = validate_text(requested_by, "requested_by", max_len=100)
    start = date_or_today(valid_from, "valid_from")
    end = date_or_today(valid_to, "valid_to")
    if end < start:
        raise ValidationError(
            "valid_to is before valid_from", code="permit_window_inverted"
        )
    span = days_between(start, end) + 1
    ceiling = MAX_SPAN_DAYS[kind]
    if span > ceiling:
        raise ValidationError(
            f"a {kind} permit may span at most {ceiling} day(s);"
            f" this one spans {span} -- reissue against current"
            " conditions instead",
            code="permit_span_too_long",
        )
    crew = validate_int(crew_size, "crew_size", minimum=1, maximum=200)
    if kind in RESCUE_PLAN_KINDS and not rescue_plan.strip():
        raise ValidationError(
            f"a {kind} permit needs a written rescue plan before it"
            " can be requested",
            code="rescue_plan_required",
        )
    if kind == "confined-space" and crew < 2:
        raise ValidationError(
            "confined-space entry needs at least two people:" " entrant and attendant",
            code="crew_too_small",
        )
    watch = None
    if kind == "hot-work":
        watch = validate_int(
            fire_watch_minutes
            if fire_watch_minutes is not None
            else MIN_FIRE_WATCH_MINUTES,
            "fire_watch_minutes",
            minimum=MIN_FIRE_WATCH_MINUTES,
            maximum=480,
        )
    elif fire_watch_minutes is not None:
        watch = validate_int(
            fire_watch_minutes, "fire_watch_minutes", minimum=0, maximum=480
        )
    location = optional_text(location, "location")
    rescue_plan = optional_text(rescue_plan, "rescue_plan", max_len=1000)
    risk_ref = optional_text(risk_assessment_ref, "risk_assessment_ref")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM work_permits WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"permit {code} already exists", code="permit_exists")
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
        tank = None
        if tank_code is not None:
            tank = validate_code(tank_code, "tank code")
            tank_row = conn.execute(
                "SELECT code, exhibit_code FROM tanks WHERE code = ?",
                (tank,),
            ).fetchone()
            if tank_row is None:
                raise NotFoundError(
                    f"tank {tank} does not exist", code="tank_not_found"
                )
            if exhibit is not None and tank_row[1] != exhibit:
                raise ValidationError(
                    f"tank {tank} is in exhibit {tank_row[1]}," f" not {exhibit}",
                    code="tank_exhibit_mismatch",
                )
            exhibit = exhibit or str(tank_row[1])
        conn.execute(
            "INSERT INTO work_permits (code, kind, title, exhibit_code,"
            " tank_code, location, requested_by, approved_by, status,"
            " valid_from, valid_to, crew_size, fire_watch_minutes,"
            " rescue_plan, risk_assessment_ref, activated_on, closed_on,"
            " fire_watch_observed_minutes, close_notes, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL,"
            " 'draft', ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, '', ?, ?, ?)",
            (
                code,
                kind,
                title,
                exhibit,
                tank,
                location,
                requested_by,
                start,
                end,
                crew,
                watch,
                rescue_plan,
                risk_ref,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        _event(store, conn, actor, code, "requested", start, title)
        store.audit(
            conn,
            actor,
            "permit_requested",
            "permit",
            code,
            f"{kind} permit '{title}' {start}..{end}" f" requested by {requested_by}",
        )
    return get_permit(store, code)


def list_permits(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    exhibit_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, KINDS, "kind"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM work_permits{where} ORDER BY valid_from, code",  # noqa: S608
        tuple(params),
    )
    return [_decorate(store, row, as_of=as_of) for row in rows]


def _transition(
    store: Store,
    actor: str,
    code: str,
    *,
    from_statuses: tuple[str, ...],
    to_status: str,
    event_kind: str,
    on: str | None,
    notes: str,
    extra_sql: str = "",
    extra_params: tuple[object, ...] = (),
) -> Row:
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        permit = _permit_row(store, code)
        current = str(permit["status"])
        if current not in from_statuses:
            raise ConflictError(
                f"permit {permit['code']} is {current};"
                f" it cannot move to {to_status}",
                code="permit_move_refused",
            )
        conn.execute(
            f"UPDATE work_permits SET status = ?, updated_at = ?"  # noqa: S608
            f"{extra_sql} WHERE code = ?",
            (to_status, now_iso(), *extra_params, permit["code"]),
        )
        _event(store, conn, actor, str(permit["code"]), event_kind, day, notes)
        store.audit(
            conn,
            actor,
            f"permit_{event_kind}",
            "permit",
            str(permit["code"]),
            f"{current} -> {to_status}" + (f" ({notes})" if notes else ""),
        )
    return get_permit(store, code)


def approve_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    approved_by: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    approved_by = validate_text(approved_by, "approved_by", max_len=100)
    permit = _permit_row(store, code)
    if approved_by == permit["requested_by"]:
        raise ValidationError(
            "the requester cannot approve their own permit;"
            " approval must come from someone else",
            code="self_approval_refused",
        )
    return _transition(
        store,
        actor,
        code,
        from_statuses=("draft",),
        to_status="approved",
        event_kind="approved",
        on=on,
        notes=notes,
        extra_sql=", approved_by = ?",
        extra_params=(approved_by,),
    )


def _check_activation_controls(store: Store, permit: Row, day: str) -> None:
    kind = str(permit["kind"])
    if not str(permit["valid_from"]) <= day <= str(permit["valid_to"]):
        raise ValidationError(
            f"permit {permit['code']} is valid"
            f" {permit['valid_from']}..{permit['valid_to']};"
            f" it cannot be activated on {day}",
            code="permit_outside_validity",
        )
    if kind == "electrical":
        open_locks = int(
            store.scalar(
                "SELECT COUNT(*) FROM permit_isolations"
                " WHERE permit_code = ? AND removed_on IS NULL",
                (permit["code"],),
            )
            or 0
        )
        if open_locks < 1:
            raise ValidationError(
                "electrical work needs at least one recorded"
                " isolation point with a lock before activation",
                code="isolation_required",
            )
    if kind == "confined-space":
        latest = store.one(
            "SELECT verdict FROM permit_gas_tests"
            " WHERE permit_code = ? AND tested_on = ?"
            " ORDER BY id DESC LIMIT 1",
            (permit["code"], day),
        )
        if latest is None or latest["verdict"] != "pass":
            raise ValidationError(
                "confined-space entry needs a passing gas test"
                f" recorded on {day} before activation",
                code="gas_test_required",
            )
    # Conflicts with other active permits in the same place.
    others = store.all(
        "SELECT code, kind, tank_code, exhibit_code, location"
        " FROM work_permits WHERE status = 'active' AND code != ?",
        (permit["code"],),
    )
    for other in others:
        same_tank = (
            permit["tank_code"] is not None
            and other["tank_code"] == permit["tank_code"]
        )
        same_area = (
            permit["exhibit_code"] is not None
            and other["exhibit_code"] == permit["exhibit_code"]
            and str(other["location"] or "") == str(permit["location"] or "")
        )
        if not (same_tank or same_area):
            continue
        if frozenset({kind, str(other["kind"])}) in INCOMPATIBLE:
            raise ConflictError(
                f"{kind} permit {permit['code']} conflicts with"
                f" active {other['kind']} permit {other['code']}"
                " in the same place",
                code="permit_conflict",
            )


def activate_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(on, "on")
    permit = _permit_row(store, code)
    if permit["status"] == "approved":
        _check_activation_controls(store, permit, day)
    return _transition(
        store,
        actor,
        code,
        from_statuses=("approved",),
        to_status="active",
        event_kind="activated",
        on=day,
        notes=notes,
        extra_sql=", activated_on = ?",
        extra_params=(day,),
    )


def suspend_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    reason: str,
) -> Row:
    reason = validate_text(reason, "reason")
    return _transition(
        store,
        actor,
        code,
        from_statuses=("active",),
        to_status="suspended",
        event_kind="suspended",
        on=on,
        notes=reason,
    )


def resume_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(on, "on")
    permit = _permit_row(store, code)
    if permit["status"] == "suspended":
        _check_activation_controls(store, permit, day)
    return _transition(
        store,
        actor,
        code,
        from_statuses=("suspended",),
        to_status="active",
        event_kind="resumed",
        on=day,
        notes=notes,
    )


def extend_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    valid_to: str,
    on: str | None = None,
    reason: str,
) -> Row:
    new_end = date_or_today(valid_to, "valid_to")
    reason = validate_text(reason, "reason")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        permit = _permit_row(store, code)
        if permit["status"] not in ("approved", "active", "suspended"):
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']};"
                " only an approved or live permit can be extended",
                code="permit_move_refused",
            )
        if new_end <= str(permit["valid_to"]):
            raise ValidationError(
                "extension must move valid_to later",
                code="extension_not_later",
            )
        span = days_between(str(permit["valid_from"]), new_end) + 1
        ceiling = MAX_SPAN_DAYS[str(permit["kind"])]
        if span > ceiling:
            raise ValidationError(
                f"extending to {new_end} makes a {span}-day"
                f" {permit['kind']} permit; the ceiling is"
                f" {ceiling} day(s) from {permit['valid_from']}",
                code="permit_span_too_long",
            )
        conn.execute(
            "UPDATE work_permits SET valid_to = ?, updated_at = ?" " WHERE code = ?",
            (new_end, now_iso(), permit["code"]),
        )
        _event(store, conn, actor, str(permit["code"]), "extended", day, reason)
        store.audit(
            conn,
            actor,
            "permit_extended",
            "permit",
            str(permit["code"]),
            f"valid_to {permit['valid_to']} -> {new_end} ({reason})",
        )
    return get_permit(store, code)


def cancel_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    reason: str,
) -> Row:
    reason = validate_text(reason, "reason")
    return _transition(
        store,
        actor,
        code,
        from_statuses=("draft", "approved"),
        to_status="cancelled",
        event_kind="cancelled",
        on=on,
        notes=reason,
    )


def close_permit(
    store: Store,
    actor: str,
    code: str,
    *,
    on: str | None = None,
    area_restored: bool,
    fire_watch_observed_minutes: int | None = None,
    notes: str = "",
) -> Row:
    day = date_or_today(on, "on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        permit = _permit_row(store, code)
        if permit["status"] not in ("approved", "active", "suspended"):
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']};"
                " it cannot be closed",
                code="permit_move_refused",
            )
        if not area_restored:
            raise ValidationError(
                "close-out requires the area restored and handed"
                " back; confirm area_restored",
                code="area_not_restored",
            )
        open_locks = conn.execute(
            "SELECT lock_number FROM permit_isolations"
            " WHERE permit_code = ? AND removed_on IS NULL",
            (permit["code"],),
        ).fetchall()
        if open_locks:
            locks = ", ".join(str(r[0]) for r in open_locks)
            raise ValidationError(
                f"isolations still applied (locks {locks});"
                " remove every lock before close-out",
                code="isolations_still_applied",
            )
        observed = None
        if permit["kind"] == "hot-work" and permit["status"] != "approved":
            observed = validate_int(
                fire_watch_observed_minutes
                if fire_watch_observed_minutes is not None
                else -1,
                "fire_watch_observed_minutes",
                minimum=0,
                maximum=1440,
            )
            promised = int(permit["fire_watch_minutes"] or 0)
            if observed < promised:
                raise ValidationError(
                    f"fire watch stood {observed} minutes but the"
                    f" permit promised {promised}; the watch is"
                    " part of the work, not paperwork after it",
                    code="fire_watch_short",
                )
        conn.execute(
            "UPDATE work_permits SET status = 'closed', closed_on = ?,"
            " fire_watch_observed_minutes = ?, close_notes = ?,"
            " updated_at = ? WHERE code = ?",
            (day, observed, notes, now_iso(), permit["code"]),
        )
        _event(store, conn, actor, str(permit["code"]), "closed", day, notes)
        store.audit(
            conn,
            actor,
            "permit_closed",
            "permit",
            str(permit["code"]),
            f"closed on {day}, area restored"
            + (f", fire watch {observed} minutes" if observed is not None else ""),
        )
    return get_permit(store, code)


def add_isolation(
    store: Store,
    actor: str,
    permit_code: str,
    *,
    point: str,
    lock_number: str,
    isolated_by: str,
    on: str | None = None,
) -> Row:
    point = validate_text(point, "point")
    lock_number = validate_text(lock_number, "lock_number", max_len=50)
    isolated_by = validate_text(isolated_by, "isolated_by", max_len=100)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        permit = _permit_row(store, permit_code)
        if permit["status"] in ("closed", "cancelled"):
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']};"
                " isolations cannot be added",
                code="permit_move_refused",
            )
        clash = conn.execute(
            "SELECT permit_code FROM permit_isolations"
            " WHERE lock_number = ? AND removed_on IS NULL",
            (lock_number,),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"lock {lock_number} is already applied under" f" permit {clash[0]}",
                code="lock_in_use",
            )
        cursor = conn.execute(
            "INSERT INTO permit_isolations (permit_code, point,"
            " lock_number, isolated_by, isolated_on, removed_by,"
            " removed_on, created_at) VALUES (?, ?, ?, ?, ?, NULL,"
            " NULL, ?)",
            (permit["code"], point, lock_number, isolated_by, day, now_iso()),
        )
        isolation_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "permit_isolation_applied",
            "permit",
            str(permit["code"]),
            f"lock {lock_number} on {point} by {isolated_by}",
        )
    row = store.one("SELECT * FROM permit_isolations WHERE id = ?", (isolation_id,))
    return dict(row) if row else {}


def remove_isolation(
    store: Store,
    actor: str,
    isolation_id: int,
    *,
    removed_by: str,
    on: str | None = None,
) -> Row:
    removed_by = validate_text(removed_by, "removed_by", max_len=100)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT * FROM permit_isolations WHERE id = ?",
            (validate_int(isolation_id, "isolation_id", minimum=1),),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"isolation {isolation_id} does not exist",
                code="isolation_not_found",
            )
        # sqlite3.Row supports name access.
        if row["removed_on"] is not None:
            raise ConflictError(
                f"lock {row['lock_number']} was already removed"
                f" on {row['removed_on']}",
                code="lock_already_removed",
            )
        if day < str(row["isolated_on"]):
            raise ValidationError(
                "a lock cannot come off before it went on",
                code="date_before_isolation",
            )
        permit = _permit_row(store, str(row["permit_code"]))
        if permit["kind"] == "electrical" and permit["status"] == "active":
            open_locks = int(
                conn.execute(
                    "SELECT COUNT(*) FROM permit_isolations"
                    " WHERE permit_code = ? AND removed_on IS NULL",
                    (permit["code"],),
                ).fetchone()[0]
            )
            if open_locks <= 1:
                raise ConflictError(
                    "the last isolation cannot come off while the"
                    " electrical permit is active; suspend or close"
                    " the permit first",
                    code="last_isolation_locked",
                )
        conn.execute(
            "UPDATE permit_isolations SET removed_by = ?,"
            " removed_on = ? WHERE id = ?",
            (removed_by, day, isolation_id),
        )
        store.audit(
            conn,
            actor,
            "permit_isolation_removed",
            "permit",
            str(row["permit_code"]),
            f"lock {row['lock_number']} removed by {removed_by}",
        )
    result = store.one("SELECT * FROM permit_isolations WHERE id = ?", (isolation_id,))
    return dict(result) if result else {}


def list_isolations(store: Store, permit_code: str) -> list[Row]:
    permit = _permit_row(store, permit_code)
    return store.all(
        "SELECT * FROM permit_isolations WHERE permit_code = ?" " ORDER BY id",
        (permit["code"],),
    )


def record_gas_test(
    store: Store,
    actor: str,
    permit_code: str,
    *,
    oxygen_percent: float,
    lel_percent: float,
    h2s_ppm: float,
    co_ppm: float,
    tested_by: str,
    on: str | None = None,
) -> Row:
    oxygen = validate_float(oxygen_percent, "oxygen_percent", minimum=0, maximum=100)
    lel = validate_float(lel_percent, "lel_percent", minimum=0, maximum=100)
    h2s = validate_float(h2s_ppm, "h2s_ppm", minimum=0, maximum=10_000)
    co = validate_float(co_ppm, "co_ppm", minimum=0, maximum=10_000)
    tested_by = validate_text(tested_by, "tested_by", max_len=100)
    day = date_or_today(on, "on")
    verdict = gas_verdict(oxygen, lel, h2s, co)
    with store.mutate(actor) as conn:
        permit = _permit_row(store, permit_code)
        if permit["status"] in ("closed", "cancelled"):
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']};"
                " gas tests cannot be added",
                code="permit_move_refused",
            )
        cursor = conn.execute(
            "INSERT INTO permit_gas_tests (permit_code, tested_on,"
            " oxygen_percent, lel_percent, h2s_ppm, co_ppm, verdict,"
            " tested_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                permit["code"],
                day,
                oxygen,
                lel,
                h2s,
                co,
                verdict,
                tested_by,
                now_iso(),
            ),
        )
        test_id = int(cursor.lastrowid or 0)
        suspended = False
        if verdict == "fail" and permit["status"] == "active":
            conn.execute(
                "UPDATE work_permits SET status = 'suspended',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), permit["code"]),
            )
            _event(
                store,
                conn,
                actor,
                str(permit["code"]),
                "suspended",
                day,
                "failing gas test",
            )
            suspended = True
        store.audit(
            conn,
            actor,
            "permit_gas_test",
            "permit",
            str(permit["code"]),
            f"gas test {verdict}: O2 {oxygen:g}%, LEL {lel:g}%,"
            f" H2S {h2s:g} ppm, CO {co:g} ppm"
            + ("; permit suspended" if suspended else ""),
        )
    row = store.one("SELECT * FROM permit_gas_tests WHERE id = ?", (test_id,))
    result = dict(row) if row else {}
    result["permit_suspended"] = suspended
    return result


def list_gas_tests(store: Store, permit_code: str) -> list[Row]:
    permit = _permit_row(store, permit_code)
    return store.all(
        "SELECT * FROM permit_gas_tests WHERE permit_code = ?"
        " ORDER BY tested_on, id",
        (permit["code"],),
    )


def list_events(store: Store, permit_code: str) -> list[Row]:
    permit = _permit_row(store, permit_code)
    return store.all(
        "SELECT * FROM permit_events WHERE permit_code = ? ORDER BY id",
        (permit["code"],),
    )


def permits_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    overdue = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM work_permits WHERE status IN"
            " ('active', 'suspended') AND valid_to < ?"
            " ORDER BY valid_to, code",
            (day,),
        )
    ]
    expiring = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM work_permits WHERE status IN"
            " ('approved', 'active') AND valid_to BETWEEN ?"
            " AND date(?, '+1 day') ORDER BY valid_to, code",
            (day, day),
        )
    ]
    awaiting_gas = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM work_permits p WHERE p.status = 'suspended'"
            " AND p.kind = 'confined-space' AND NOT EXISTS ("
            " SELECT 1 FROM permit_gas_tests g"
            " WHERE g.permit_code = p.code AND g.tested_on = ?"
            " AND g.verdict = 'pass') ORDER BY p.code",
            (day,),
        )
    ]
    drafts = [
        _decorate(store, row, as_of=day)
        for row in store.all(
            "SELECT * FROM work_permits WHERE status = 'draft'"
            " AND valid_from <= date(?, '+2 days')"
            " ORDER BY valid_from, code",
            (day,),
        )
    ]
    return {
        "as_of": day,
        "overdue_close": overdue,
        "expiring": expiring,
        "awaiting_gas_test": awaiting_gas,
        "drafts_awaiting_approval": drafts,
    }


def permits_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_status = {
        str(row["status"]): int(row["n"])
        for row in store.all(
            "SELECT status, COUNT(*) AS n FROM work_permits" " GROUP BY status"
        )
    }
    by_kind = {
        str(row["kind"]): int(row["n"])
        for row in store.all(
            "SELECT kind, COUNT(*) AS n FROM work_permits"
            " WHERE status IN ('approved', 'active', 'suspended')"
            " GROUP BY kind"
        )
    }
    gas = store.one(
        "SELECT COUNT(*) AS tests,"
        " COALESCE(SUM(verdict = 'fail'), 0) AS failures"
        " FROM permit_gas_tests"
    )
    due = permits_due(store, as_of=day)
    return {
        "as_of": day,
        "permits_by_status": by_status,
        "live_permits_by_kind": by_kind,
        "active": by_status.get("active", 0),
        "suspended": by_status.get("suspended", 0),
        "overdue_close": len(due["overdue_close"]),
        "gas_tests": int(gas["tests"]) if gas else 0,
        "gas_test_failures": int(gas["failures"]) if gas else 0,
        "open_isolations": int(
            store.scalar(
                "SELECT COUNT(*) FROM permit_isolations" " WHERE removed_on IS NULL"
            )
            or 0
        ),
    }
