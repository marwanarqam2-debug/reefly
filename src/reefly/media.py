"""Media and filming permits: requests, review, shoots, footage.

Crews ask to film or photograph in the galleries. A request walks
requested -> under-review -> approved/declined -> scheduled ->
completed, with cancellation along the way, and the footage and
publication are tracked after the shoot.

Rules that make it more than a register:

* The location fee is derived, not negotiated per request: a base
  by kind (news free, commercial highest), a per-head charge for
  crew over five, a drone surcharge, and half as much again for
  after-hours shoots. News, educational and documentary fees may be
  waived by a manager with a recorded reason; commercial fees may
  not. Fees are paid before scheduling, and cancellation refunds
  step down inside 14 and 7 days of the shoot.
* Approval is gated: an active keeper escort is always assigned;
  flash, night work, animal interaction or a drone needs welfare
  sign-off from a vet-tech, senior keeper or manager who is neither
  the escort nor the reviewer; commercial, documentary, social and
  photography crews need public-liability insurance that covers the
  shoot date; a linked exhibit must be open and a linked tank
  active; and one gallery hosts one approved crew at a time.
* After the shoot, documentary, commercial and social crews owe
  the aquarium a copy of the footage within 30 days, and
  publication is recorded against the permit. The due list
  surfaces stale reviews, shoots approaching unapproved, insurance
  that lapses before the shoot, and overdue footage.
"""

from __future__ import annotations

from reefly import exhibits, keepers, tanks
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    format_minutes,
    now_iso,
    optional_text,
    parse_date,
    parse_time_minutes,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

KINDS = (
    "news",
    "documentary",
    "commercial",
    "social",
    "educational",
    "photography",
)
STATUSES = (
    "requested",
    "under-review",
    "approved",
    "declined",
    "scheduled",
    "completed",
    "cancelled",
)
BASE_FEE_CENTS = {
    "news": 0,
    "educational": 5_000,
    "photography": 10_000,
    "social": 15_000,
    "documentary": 25_000,
    "commercial": 50_000,
}
WAIVABLE_KINDS = ("news", "educational", "documentary")
INSURANCE_KINDS = ("commercial", "documentary", "social", "photography")
FOOTAGE_KINDS = ("documentary", "commercial", "social")
CREW_INCLUDED = 5
CREW_EXTRA_CENTS = 2_000
DRONE_SURCHARGE_CENTS = 10_000
DAY_START_MINUTES = 8 * 60
DAY_END_MINUTES = 18 * 60
REVIEW_SLA_DAYS = 5
FOOTAGE_DUE_DAYS = 30
WELFARE_ROLES = ("vet-tech", "senior-keeper", "manager")
BLOCKING_STATUSES = ("approved", "scheduled", "completed")


def location_fee_cents(
    kind: str,
    crew_size: int,
    *,
    drone: bool,
    start_minutes: int,
    end_minutes: int,
) -> int:
    fee = BASE_FEE_CENTS[kind]
    fee += max(0, crew_size - CREW_INCLUDED) * CREW_EXTRA_CENTS
    if drone:
        fee += DRONE_SURCHARGE_CENTS
    if start_minutes < DAY_START_MINUTES or end_minutes > DAY_END_MINUTES:
        fee += fee // 2
    return fee


def cancellation_refund_cents(paid_cents: int, days_before: int) -> int:
    if days_before >= 14:
        return paid_cents
    if days_before >= 7:
        return paid_cents // 2
    return 0


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _request_row(store: Store, code: str) -> Row:
    code = validate_code(code, "permit code")
    row = store.one("SELECT * FROM media_requests WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"media permit {code} does not exist", code="permit_not_found"
        )
    return row


def _needs_welfare(request: Row) -> bool:
    return bool(
        request["flash"]
        or request["night_work"]
        or request["animal_interaction"]
        or request["drone"]
    )


def _enrich(store: Store, request: Row, as_of: str) -> Row:
    for flag in ("flash", "night_work", "animal_interaction", "drone", "fee_waived"):
        request[flag] = bool(request[flag])
    request["start_time"] = format_minutes(int(request["start_minutes"]))
    request["end_time"] = format_minutes(int(request["end_minutes"]))
    request["after_hours"] = bool(
        int(request["start_minutes"]) < DAY_START_MINUTES
        or int(request["end_minutes"]) > DAY_END_MINUTES
    )
    request["needs_welfare"] = _needs_welfare(request)
    request["fee_due_cents"] = 0 if request["fee_waived"] else int(request["fee_cents"])
    request["outstanding_cents"] = max(
        0, request["fee_due_cents"] - int(request["paid_cents"])
    )
    request["footage_overdue"] = bool(
        request["status"] == "completed"
        and request["footage_due_on"]
        and not request["footage_received_on"]
        and str(request["footage_due_on"]) < as_of
    )
    return request


def create_request(
    store: Store,
    actor: str,
    *,
    code: str,
    outlet: str,
    kind: str,
    purpose: str,
    shoot_on: str,
    start_time: str,
    end_time: str,
    crew_size: int,
    contact_name: str = "",
    contact_email: str = "",
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    flash: bool = False,
    night_work: bool = False,
    animal_interaction: bool = False,
    drone: bool = False,
    insurance_reference: str = "",
    insurance_expiry_on: str | None = None,
    notes: str = "",
    on: str | None = None,
) -> Row:
    code = validate_code(code, "permit code")
    outlet = validate_text(outlet, "outlet", max_len=160)
    kind = validate_choice(kind, KINDS, "kind")
    purpose = validate_text(purpose, "purpose", max_len=500)
    shoot = parse_date(shoot_on, "shoot_on")
    day = date_or_today(on, "on")
    if shoot < day:
        raise ValidationError(f"shoot {shoot} is before today {day}", code="date_order")
    start = parse_time_minutes(start_time, "start_time")
    end = parse_time_minutes(end_time, "end_time")
    if end <= start:
        raise ValidationError(
            f"end {end_time} must be after start {start_time}", code="time_order"
        )
    crew_size = validate_int(crew_size, "crew_size", minimum=1, maximum=100)
    contact_name = optional_text(contact_name, "contact_name", max_len=120)
    contact_email = optional_text(contact_email, "contact_email", max_len=200)
    if contact_email and "@" not in contact_email:
        raise ValidationError("contact_email must contain @", code="invalid_email")
    exhibit = exhibits.get_exhibit(store, exhibit_code) if exhibit_code else None
    tank = tanks.get_tank(store, tank_code) if tank_code else None
    if (
        tank is not None
        and exhibit is not None
        and tank["exhibit_code"] != exhibit["code"]
    ):
        raise ConflictError(
            f"tank {tank['code']} is in exhibit {tank['exhibit_code']},"
            f" not {exhibit['code']}",
            code="tank_exhibit_mismatch",
        )
    if tank is not None and exhibit is None:
        exhibit = exhibits.get_exhibit(store, str(tank["exhibit_code"]))
    insurance_reference = optional_text(
        insurance_reference, "insurance_reference", max_len=120
    )
    insurance_expiry = (
        parse_date(insurance_expiry_on, "insurance_expiry_on")
        if insurance_expiry_on
        else None
    )
    if bool(insurance_reference) != bool(insurance_expiry):
        raise ValidationError(
            "insurance needs both a reference and an expiry date",
            code="insurance_incomplete",
        )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM media_requests WHERE code = ?", (code,)):
        raise ConflictError(
            f"media permit {code} already exists", code="already_exists"
        )
    fee = location_fee_cents(
        kind, crew_size, drone=drone, start_minutes=start, end_minutes=end
    )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO media_requests (code, outlet, contact_name,"
            " contact_email, kind, purpose, requested_on, shoot_on,"
            " start_minutes, end_minutes, crew_size, exhibit_code,"
            " tank_code, flash, night_work, animal_interaction, drone,"
            " fee_cents, insurance_reference, insurance_expiry_on,"
            " status_changed_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                outlet,
                contact_name,
                contact_email,
                kind,
                purpose,
                day,
                shoot,
                start,
                end,
                crew_size,
                exhibit["code"] if exhibit else None,
                tank["code"] if tank else None,
                1 if flash else 0,
                1 if night_work else 0,
                1 if animal_interaction else 0,
                1 if drone else 0,
                fee,
                insurance_reference,
                insurance_expiry,
                day,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "media.create",
            "media_request",
            code,
            f"{outlet} ({kind}) shoot {shoot} {start_time}-{end_time},"
            f" crew {crew_size}, fee {fee} cents",
        )
    return get_request(store, code, as_of=day)


def get_request(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich(store, _request_row(store, code), day)


def list_requests(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    exhibit_code: str | None = None,
    as_of: str | None = None,
    limit: int = 100,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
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
    sql = "SELECT * FROM media_requests"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY shoot_on, start_minutes, code LIMIT ?"
    params.append(limit)
    return [_enrich(store, row, day) for row in store.all(sql, tuple(params))]


def _transition(
    store: Store,
    actor: str,
    request: Row,
    status: str,
    day: str,
    detail: str,
    updates: dict[str, object] | None = None,
) -> Row:
    values: dict[str, object] = {"status": status, "status_changed_on": day}
    if updates:
        values.update(updates)
    assignments = ", ".join(f"{column} = ?" for column in values)
    with store.mutate(actor) as conn:
        conn.execute(
            f"UPDATE media_requests SET {assignments}, updated_at = ?"  # noqa: S608
            " WHERE code = ?",
            (*values.values(), now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            f"media.{status}",
            "media_request",
            str(request["code"]),
            detail,
        )
    return get_request(store, str(request["code"]), as_of=day)


def start_review(
    store: Store,
    actor: str,
    code: str,
    *,
    reviewer_code: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "requested":
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; only a"
            " requested permit enters review",
            code="invalid_transition",
        )
    reviewer = _require_active_keeper(store, reviewer_code, "review media permits")
    day = date_or_today(on, "on")
    return _transition(
        store,
        actor,
        request,
        "under-review",
        day,
        f"review by {reviewer['code']} on {day}",
        {"reviewer_code": reviewer["code"]},
    )


def assign_escort(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("requested", "under-review", "approved", "scheduled"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; the escort"
            " is set on a live permit",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "escort a media crew")
    if keeper["code"] == request["welfare_approved_by"]:
        raise ConflictError(
            "the escort must differ from the welfare approver",
            code="escort_not_independent",
        )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET escort_code = ?, updated_at = ?"
            " WHERE code = ?",
            (keeper["code"], now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.escort",
            "media_request",
            str(request["code"]),
            f"escort {keeper['code']} on {day}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def welfare_signoff(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("requested", "under-review"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; welfare"
            " sign-off lands before approval",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "sign off animal welfare")
    if keeper["role"] not in WELFARE_ROLES:
        raise ConflictError(
            f"keeper {keeper['code']} is a {keeper['role']}; welfare"
            " sign-off is vet-tech, senior-keeper or manager",
            code="welfare_role_required",
        )
    if keeper["code"] in (request["escort_code"], request["reviewer_code"]):
        raise ConflictError(
            "the welfare approver must differ from escort and reviewer",
            code="welfare_not_independent",
        )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET welfare_approved_by = ?,"
            " welfare_approved_on = ?, updated_at = ? WHERE code = ?",
            (keeper["code"], day, now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.welfare",
            "media_request",
            str(request["code"]),
            f"welfare sign-off by {keeper['code']} on {day}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def waive_fee(
    store: Store,
    actor: str,
    code: str,
    *,
    approved_by: str,
    reason: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("requested", "under-review", "approved"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; the fee"
            " is waived before scheduling",
            code="invalid_transition",
        )
    if request["kind"] not in WAIVABLE_KINDS:
        raise ConflictError(
            f"{request['kind']} location fees cannot be waived",
            code="fee_not_waivable",
        )
    if int(request["paid_cents"]) > 0:
        raise ConflictError(
            f"permit {request['code']} already has payments; refund"
            " through cancellation instead",
            code="already_paid",
        )
    approver = _require_active_keeper(store, approved_by, "waive location fees")
    if approver["role"] != "manager":
        raise ConflictError(
            f"keeper {approver['code']} is a {approver['role']}; only a"
            " manager waives fees",
            code="waiver_role_required",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET fee_waived = 1, waiver_reason = ?,"
            " waiver_approved_by = ?, updated_at = ? WHERE code = ?",
            (reason, approver["code"], now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.waive",
            "media_request",
            str(request["code"]),
            f"fee {request['fee_cents']} cents waived by"
            f" {approver['code']}: {reason}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def record_insurance(
    store: Store,
    actor: str,
    code: str,
    *,
    reference: str,
    expiry_on: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] in ("declined", "completed", "cancelled"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']}",
            code="invalid_transition",
        )
    reference = validate_text(reference, "reference", max_len=120)
    expiry = parse_date(expiry_on, "expiry_on")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET insurance_reference = ?,"
            " insurance_expiry_on = ?, updated_at = ? WHERE code = ?",
            (reference, expiry, now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.insurance",
            "media_request",
            str(request["code"]),
            f"insurance {reference} to {expiry} recorded {day}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def record_payment(
    store: Store,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("under-review", "approved", "scheduled"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; fees are"
            " paid once under review",
            code="invalid_transition",
        )
    amount_cents = validate_int(amount_cents, "amount_cents", minimum=1)
    due = 0 if request["fee_waived"] else int(request["fee_cents"])
    if int(request["paid_cents"]) + amount_cents > due:
        raise ConflictError(
            f"payment of {amount_cents} cents would take paid over the"
            f" {due}-cent fee due",
            code="overpayment",
        )
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET paid_cents = paid_cents + ?,"
            " updated_at = ? WHERE code = ?",
            (amount_cents, now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.pay",
            "media_request",
            str(request["code"]),
            f"fee payment {amount_cents} cents on {day}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def _check_approval_gates(store: Store, request: Row, day: str) -> None:
    if str(request["shoot_on"]) < day:
        raise ConflictError(
            f"the shoot {request['shoot_on']} has passed",
            code="shoot_passed",
        )
    if not request["escort_code"]:
        raise ConflictError(
            f"permit {request['code']} needs a keeper escort before approval",
            code="escort_required",
        )
    _require_active_keeper(store, str(request["escort_code"]), "escort a media crew")
    if _needs_welfare(request) and not request["welfare_approved_by"]:
        raise ConflictError(
            f"permit {request['code']} involves flash, night work,"
            " animal interaction or a drone and needs welfare sign-off",
            code="welfare_required",
        )
    if request["kind"] in INSURANCE_KINDS:
        if not request["insurance_reference"] or not request["insurance_expiry_on"]:
            raise ConflictError(
                f"{request['kind']} crews need public-liability insurance"
                " on record before approval",
                code="insurance_required",
            )
        if str(request["insurance_expiry_on"]) < str(request["shoot_on"]):
            raise ConflictError(
                f"insurance expires {request['insurance_expiry_on']},"
                f" before the shoot {request['shoot_on']}",
                code="insurance_expired",
            )
    if request["exhibit_code"]:
        exhibit = exhibits.get_exhibit(store, str(request["exhibit_code"]))
        if exhibit["status"] != "open":
            raise ConflictError(
                f"exhibit {exhibit['code']} is {exhibit['status']}; the"
                " crew cannot film in a closed gallery",
                code="exhibit_not_open",
            )
    if request["tank_code"]:
        tank = tanks.get_tank(store, str(request["tank_code"]))
        if tank["status"] != "active":
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']}; filming needs"
                " an active tank",
                code="tank_not_active",
            )
    if request["exhibit_code"]:
        clash = store.one(
            "SELECT code FROM media_requests WHERE exhibit_code = ?"
            " AND shoot_on = ? AND code != ?"
            " AND status IN ('approved', 'scheduled', 'completed')"
            " AND start_minutes < ? AND ? < end_minutes",
            (
                request["exhibit_code"],
                request["shoot_on"],
                request["code"],
                request["end_minutes"],
                request["start_minutes"],
            ),
        )
        if clash:
            raise ConflictError(
                f"permit {clash['code']} already films in exhibit"
                f" {request['exhibit_code']} at that time on"
                f" {request['shoot_on']}",
                code="shoot_overlap",
            )


def approve_request(
    store: Store,
    actor: str,
    code: str,
    *,
    conditions: str = "",
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "under-review":
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; only an"
            " under-review permit approves",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    _check_approval_gates(store, request, day)
    conditions = optional_text(conditions, "conditions", max_len=500)
    return _transition(
        store,
        actor,
        request,
        "approved",
        day,
        f"approved on {day}" + (f": {conditions}" if conditions else ""),
        {"conditions": conditions},
    )


def decline_request(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("requested", "under-review"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']} and cannot"
            " be declined now",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = date_or_today(on, "on")
    refund = int(request["paid_cents"])
    return _transition(
        store,
        actor,
        request,
        "declined",
        day,
        f"declined on {day}: {reason}",
        {"decline_reason": reason, "refund_cents": refund},
    )


def schedule_request(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "approved":
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; only an"
            " approved permit schedules",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    due = 0 if request["fee_waived"] else int(request["fee_cents"])
    if int(request["paid_cents"]) < due:
        raise ConflictError(
            f"permit {request['code']} has paid {request['paid_cents']}"
            f" of {due} cents; settle the fee before scheduling",
            code="fee_unpaid",
        )
    _check_approval_gates(store, request, day)
    return _transition(
        store,
        actor,
        request,
        "scheduled",
        day,
        f"scheduled for {request['shoot_on']} on {day}",
    )


def complete_request(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "scheduled":
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; only a"
            " scheduled shoot completes",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if day < str(request["shoot_on"]):
        raise ValidationError(
            f"completion {day} is before the shoot {request['shoot_on']}",
            code="date_order",
        )
    footage_due = (
        add_days(str(request["shoot_on"]), FOOTAGE_DUE_DAYS)
        if request["kind"] in FOOTAGE_KINDS
        else None
    )
    return _transition(
        store,
        actor,
        request,
        "completed",
        day,
        f"shoot completed on {day}"
        + (f"; footage due {footage_due}" if footage_due else ""),
        {"completed_on": day, "footage_due_on": footage_due},
    )


def cancel_request(
    store: Store,
    actor: str,
    code: str,
    *,
    reason: str = "",
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] not in ("requested", "under-review", "approved", "scheduled"):
        raise ConflictError(
            f"permit {request['code']} is {request['status']} and cannot"
            " be cancelled",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    refund = cancellation_refund_cents(
        int(request["paid_cents"]), days_between(day, str(request["shoot_on"]))
    )
    return _transition(
        store,
        actor,
        request,
        "cancelled",
        day,
        f"cancelled on {day}; refund {refund} cents"
        + (f" ({reason})" if reason else ""),
        {"cancelled_on": day, "cancel_reason": reason, "refund_cents": refund},
    )


def record_footage(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "completed":
        raise ConflictError(
            f"permit {request['code']} is {request['status']}; footage"
            " lands after the shoot",
            code="invalid_transition",
        )
    if request["footage_received_on"]:
        raise ConflictError(
            f"footage for permit {request['code']} was already received"
            f" {request['footage_received_on']}",
            code="already_received",
        )
    day = date_or_today(on, "on")
    if day < str(request["shoot_on"]):
        raise ValidationError(
            f"footage {day} is before the shoot {request['shoot_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET footage_received_on = ?,"
            " updated_at = ? WHERE code = ?",
            (day, now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.footage",
            "media_request",
            str(request["code"]),
            f"footage received on {day}",
        )
    return get_request(store, str(request["code"]), as_of=day)


def record_publication(
    store: Store,
    actor: str,
    code: str,
    *,
    url: str = "",
    on: str | None = None,
) -> Row:
    request = _request_row(store, code)
    if request["status"] != "completed":
        raise ConflictError(
            f"permit {request['code']} is {request['status']};"
            " publication follows the shoot",
            code="invalid_transition",
        )
    if request["published_on"]:
        raise ConflictError(
            f"permit {request['code']} already published" f" {request['published_on']}",
            code="already_published",
        )
    url = optional_text(url, "url", max_len=500)
    day = date_or_today(on, "on")
    if day < str(request["shoot_on"]):
        raise ValidationError(
            f"publication {day} is before the shoot {request['shoot_on']}",
            code="date_order",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE media_requests SET published_on = ?,"
            " published_url = ?, updated_at = ? WHERE code = ?",
            (day, url, now_iso(), request["code"]),
        )
        store.audit(
            conn,
            actor,
            "media.publish",
            "media_request",
            str(request["code"]),
            f"published on {day}" + (f" at {url}" if url else ""),
        )
    return get_request(store, str(request["code"]), as_of=day)


# -- due list and report


def due_media(store: Store, *, as_of: str | None = None) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    due: list[Row] = []
    for request in list_requests(store, as_of=day, limit=1000):
        status = str(request["status"])
        if status in ("requested", "under-review"):
            waiting = days_between(str(request["requested_on"]), day)
            if waiting > REVIEW_SLA_DAYS:
                due.append(
                    {
                        "code": request["code"],
                        "kind": "review-overdue",
                        "outlet": request["outlet"],
                        "reason": f"{status} for {waiting} days"
                        f" (shoot {request['shoot_on']})",
                        "overdue": True,
                    }
                )
            until_shoot = days_between(day, str(request["shoot_on"]))
            if 0 <= until_shoot <= 7:
                due.append(
                    {
                        "code": request["code"],
                        "kind": "shoot-soon-unapproved",
                        "outlet": request["outlet"],
                        "reason": f"shoot {request['shoot_on']} is still" f" {status}",
                        "overdue": False,
                    }
                )
            if request["needs_welfare"] and not request["welfare_approved_by"]:
                due.append(
                    {
                        "code": request["code"],
                        "kind": "welfare-missing",
                        "outlet": request["outlet"],
                        "reason": "flash/night/interaction/drone shoot"
                        " has no welfare sign-off",
                        "overdue": False,
                    }
                )
        if status in ("under-review", "approved", "scheduled"):
            if (
                request["kind"] in INSURANCE_KINDS
                and request["insurance_expiry_on"]
                and str(request["insurance_expiry_on"]) < str(request["shoot_on"])
            ):
                due.append(
                    {
                        "code": request["code"],
                        "kind": "insurance-lapses",
                        "outlet": request["outlet"],
                        "reason": f"insurance expires"
                        f" {request['insurance_expiry_on']} before the"
                        f" shoot {request['shoot_on']}",
                        "overdue": status != "under-review",
                    }
                )
            if int(request["outstanding_cents"]) > 0 and status in (
                "approved",
                "scheduled",
            ):
                due.append(
                    {
                        "code": request["code"],
                        "kind": "fee-outstanding",
                        "outlet": request["outlet"],
                        "reason": f"fee outstanding"
                        f" {request['outstanding_cents']} cents"
                        f" for shoot {request['shoot_on']}",
                        "overdue": status == "scheduled",
                    }
                )
        if request["footage_overdue"]:
            due.append(
                {
                    "code": request["code"],
                    "kind": "footage-overdue",
                    "outlet": request["outlet"],
                    "reason": f"footage was due {request['footage_due_on']}",
                    "overdue": True,
                }
            )
        if (
            status == "completed"
            and request["footage_received_on"]
            and not request["published_on"]
            and days_between(str(request["footage_received_on"]), day) > 60
        ):
            due.append(
                {
                    "code": request["code"],
                    "kind": "publication-stale",
                    "outlet": request["outlet"],
                    "reason": "footage received"
                    f" {request['footage_received_on']} with no"
                    " publication recorded",
                    "overdue": False,
                }
            )
    due.sort(key=lambda row: (not row["overdue"], row["kind"], row["code"]))
    return due


def media_report(store: Store, *, as_of: str | None = None, days: int = 90) -> Row:
    day = date_or_today(as_of, "as_of")
    days = validate_int(days, "days", minimum=1, maximum=3650)
    start = add_days(day, -days + 1)
    totals = require_row(
        store.one(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN status IN ('approved', 'scheduled',"
            "   'completed') THEN 1 ELSE 0 END) AS approved,"
            " SUM(CASE WHEN status = 'declined' THEN 1 ELSE 0 END)"
            "   AS declined,"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END)"
            "   AS completed,"
            " SUM(CASE WHEN fee_waived = 1 THEN fee_cents ELSE 0 END)"
            "   AS waived_cents,"
            " SUM(CASE WHEN fee_waived = 0 THEN fee_cents ELSE 0 END)"
            "   AS charged_cents,"
            " SUM(paid_cents) AS paid_cents,"
            " SUM(refund_cents) AS refund_cents,"
            " AVG(crew_size) AS avg_crew,"
            " SUM(CASE WHEN footage_due_on IS NOT NULL THEN 1 ELSE 0 END)"
            "   AS footage_owed,"
            " SUM(CASE WHEN footage_received_on IS NOT NULL"
            "   AND footage_due_on IS NOT NULL"
            "   AND footage_received_on <= footage_due_on"
            "   THEN 1 ELSE 0 END) AS footage_on_time,"
            " SUM(CASE WHEN published_on IS NOT NULL THEN 1 ELSE 0 END)"
            "   AS published"
            " FROM media_requests WHERE shoot_on BETWEEN ? AND ?",
            (start, day),
        ),
        "media totals",
    )
    by_kind = store.all(
        "SELECT kind, COUNT(*) AS permits,"
        " COALESCE(SUM(fee_cents), 0) AS fee_cents,"
        " COALESCE(SUM(paid_cents), 0) AS paid_cents"
        " FROM media_requests WHERE shoot_on BETWEEN ? AND ?"
        " GROUP BY kind ORDER BY permits DESC, kind",
        (start, day),
    )
    by_status = store.all(
        "SELECT status, COUNT(*) AS permits FROM media_requests"
        " WHERE shoot_on BETWEEN ? AND ? GROUP BY status ORDER BY status",
        (start, day),
    )
    permits = int(totals["n"] or 0)
    decided = int(totals["approved"] or 0) + int(totals["declined"] or 0)
    avg_crew = totals["avg_crew"]
    return {
        "as_of": day,
        "window_days": days,
        "window_start": start,
        "permits": permits,
        "approved": int(totals["approved"] or 0),
        "declined": int(totals["declined"] or 0),
        "completed": int(totals["completed"] or 0),
        "approval_percent": percent(float(totals["approved"] or 0), float(decided)),
        "charged_cents": int(totals["charged_cents"] or 0),
        "waived_cents": int(totals["waived_cents"] or 0),
        "paid_cents": int(totals["paid_cents"] or 0),
        "refund_cents": int(totals["refund_cents"] or 0),
        "avg_crew_size": round(float(avg_crew), 2) if avg_crew is not None else None,
        "footage_owed": int(totals["footage_owed"] or 0),
        "footage_on_time_percent": percent(
            float(totals["footage_on_time"] or 0),
            float(totals["footage_owed"] or 0),
        ),
        "published": int(totals["published"] or 0),
        "by_kind": by_kind,
        "by_status": by_status,
        "due": len(due_media(store, as_of=day)),
    }
