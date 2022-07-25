"""Collection management: institutions, acquisitions, deaccessions.

Animals entering or leaving a public aquarium are regulated, expensive
and hard to reverse, so this module treats both directions as reviewed
workflows rather than one-step register entries:

* An acquisition is proposed, approved (by someone other than the
  proposer when money or a threatened species is involved), ordered,
  shipped and finally received -- receiving creates the specimen and
  opens its quarantine case in the same transaction.
* Capacity is checked against the *projected* bioload of the
  destination tank: animals already resident plus every approved,
  ordered or in-transit acquisition heading for that tank, so two
  curators cannot both promise the same headroom.
* A deaccession (loan-out, transfer-out, release, return) is proposed
  and approved before the animal may depart; departing splits a group
  specimen when only part of it leaves, and refuses to strand the
  remainder below the species' minimum group size.
* Loans carry a return date in both directions and surface in the
  overdue-loans report; blocked or suspended institutions can neither
  send nor receive animals.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from reefly import species as species_mod
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    format_money,
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

INSTITUTION_KINDS = (
    "aquarium",
    "zoo",
    "research",
    "breeder",
    "rescue",
    "supplier",
    "other",
)
INSTITUTION_STATUSES = ("active", "suspended", "blocked")
SOURCE_KINDS = (
    "purchase",
    "donation",
    "loan-in",
    "exchange",
    "rescue",
    "confiscation",
    "bred",
)
ACQUISITION_STATUSES = (
    "proposed",
    "approved",
    "ordered",
    "in-transit",
    "arrived",
    "completed",
    "rejected",
    "cancelled",
)
DEACCESSION_KINDS = ("loan-out", "transfer-out", "release", "return")
DEACCESSION_STATUSES = (
    "proposed",
    "approved",
    "scheduled",
    "departed",
    "completed",
    "rejected",
    "cancelled",
    "returned",
)
THREATENED = (
    "vulnerable",
    "endangered",
    "critically-endangered",
    "extinct-in-wild",
)
# Acquisitions in these states already claim destination headroom.
COMMITTED_STATUSES = ("approved", "ordered", "in-transit")
# Above this total, approval must come from someone other than the
# proposer even for a least-concern species.
FOUR_EYES_THRESHOLD_CENTS = 100_000


def _money(value: str | int | None, field: str) -> int:
    if value is None:
        return 0
    cents = parse_money_cents(value, field) if isinstance(value, str) else value
    if cents < 0:
        raise ValidationError(f"{field} must not be negative", code="invalid_money")
    return cents


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _require_not_before(day: str, floor: str, field: str, floor_name: str) -> None:
    if day < floor:
        raise ValidationError(
            f"{field} {day} is before {floor_name} {floor}",
            code="date_order",
        )


# -- institutions -------------------------------------------------------


def get_institution(store: Store, code: str) -> Row:
    code = validate_code(code, "institution code")
    row = store.one("SELECT * FROM institutions WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"institution {code} does not exist", code="institution_not_found"
        )
    return row


def create_institution(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "aquarium",
    country: str = "",
    contact_name: str = "",
    contact_email: str = "",
    accreditation_expires_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "institution code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, INSTITUTION_KINDS, "kind")
    country = optional_text(country, "country", max_len=80)
    contact_name = optional_text(contact_name, "contact_name", max_len=120)
    contact_email = optional_text(contact_email, "contact_email", max_len=200)
    if contact_email and "@" not in contact_email:
        raise ValidationError(
            f"contact_email {contact_email!r} does not look like an email",
            code="invalid_email",
        )
    expires = (
        parse_date(accreditation_expires_on, "accreditation_expires_on")
        if accreditation_expires_on
        else None
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM institutions WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"institution {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO institutions (code, name, kind, country,"
            " contact_name, contact_email, accreditation_expires_on,"
            " status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                name,
                kind,
                country,
                contact_name,
                contact_email,
                expires,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(conn, actor, "create", "institution", code, f"{kind} {name}")
    return get_institution(store, code)


def list_institutions(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, INSTITUTION_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, INSTITUTION_KINDS, "kind"))
    sql = "SELECT * FROM institutions"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    today = today_iso()
    for row in rows:
        expires = row["accreditation_expires_on"]
        row["accreditation_expired"] = bool(expires and expires < today)
        row["open_acquisitions"] = int(
            store.scalar(
                "SELECT COUNT(*) FROM acquisitions WHERE institution_code = ?"
                " AND status IN ('proposed', 'approved', 'ordered',"
                " 'in-transit')",
                (row["code"],),
            )
            or 0
        )
        row["open_deaccessions"] = int(
            store.scalar(
                "SELECT COUNT(*) FROM deaccessions WHERE institution_code = ?"
                " AND status IN ('proposed', 'approved', 'scheduled',"
                " 'departed')",
                (row["code"],),
            )
            or 0
        )
    return rows


def set_institution_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, INSTITUTION_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    if status in ("suspended", "blocked") and not reason:
        raise ValidationError(
            f"a reason is required to mark an institution {status}",
            code="reason_required",
        )
    with store.mutate(actor) as conn:
        institution = get_institution(store, code)
        if institution["status"] == status:
            raise ConflictError(
                f"institution {code} is already {status}", code="no_change"
            )
        conn.execute(
            "UPDATE institutions SET status = ?, status_reason = ?,"
            " updated_at = ? WHERE code = ?",
            (status, reason, now_iso(), institution["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "institution",
            str(institution["code"]),
            f"{institution['status']} -> {status}" + (f": {reason}" if reason else ""),
        )
    return get_institution(store, code)


def _require_trading_institution(store: Store, code: str | None) -> Row | None:
    """An institution that may send/receive animals right now, or None."""
    if not code:
        return None
    institution = get_institution(store, code)
    if institution["status"] != "active":
        raise ConflictError(
            f"institution {code} is {institution['status']}"
            + (
                f" ({institution['status_reason']})"
                if institution["status_reason"]
                else ""
            )
            + "; animals cannot move to or from it",
            code="institution_not_active",
        )
    return institution


# -- acquisitions -------------------------------------------------------


def projected_bioload_kg(
    store: Store, tank_code: str, *, exclude_acquisition: int | None = None
) -> float:
    """Resident bioload plus committed acquisitions bound for the tank."""
    load = tanks_mod.resident_bioload_kg(store, tank_code)
    placeholders = ", ".join("?" for _ in COMMITTED_STATUSES)
    row = store.one(
        "SELECT COALESCE(SUM(a.quantity * s.bioload_kg), 0) AS pending"  # noqa: S608
        " FROM acquisitions a JOIN species s ON s.code = a.species_code"
        f" WHERE a.destination_tank_code = ? AND a.status IN ({placeholders})"
        " AND a.id != ?",
        (tank_code, *COMMITTED_STATUSES, exclude_acquisition or -1),
    )
    return load + float(row["pending"]) if row else load


def _check_destination(
    store: Store,
    species: Row,
    tank: Row,
    quantity: int,
    *,
    exclude_acquisition: int | None = None,
) -> None:
    problems = species_mod.check_tank_fit(species, tank)
    if problems:
        raise ConflictError(
            f"{species['code']} cannot live in {tank['code']}: " + "; ".join(problems),
            code="tank_fit",
        )
    if tank["status"] == "decommissioned":
        raise ConflictError(
            f"tank {tank['code']} is decommissioned", code="tank_not_receiving"
        )
    projected = projected_bioload_kg(
        store, str(tank["code"]), exclude_acquisition=exclude_acquisition
    )
    added = float(species["bioload_kg"]) * quantity
    capacity = float(tank["bioload_capacity_kg"])
    if projected + added > capacity:
        raise ConflictError(
            f"destination {tank['code']} projected bioload would reach "
            f"{projected + added:.2f} kg over its {capacity:g} kg capacity "
            f"({projected:.2f} kg already resident or committed)",
            code="bioload_capacity",
        )


def _acquisition_row(store: Store, acquisition_id: int) -> Row:
    row = store.one(
        "SELECT a.*, s.common_name, s.conservation_status,"
        " i.name AS institution_name FROM acquisitions a"
        " JOIN species s ON s.code = a.species_code"
        " LEFT JOIN institutions i ON i.code = a.institution_code"
        " WHERE a.id = ?",
        (acquisition_id,),
    )
    if row is None:
        raise NotFoundError(
            f"acquisition {acquisition_id} does not exist",
            code="acquisition_not_found",
        )
    return _enrich_acquisition(row)


def _enrich_acquisition(row: Row) -> Row:
    total = int(row["unit_cost_cents"]) * int(row["quantity"]) + int(
        row["transport_cost_cents"]
    )
    row["total_cost_cents"] = total
    row["total_cost"] = format_money(total)
    row["needs_four_eyes"] = (
        row["conservation_status"] in THREATENED or total >= FOUR_EYES_THRESHOLD_CENTS
    )
    return row


def get_acquisition(store: Store, acquisition_id: int) -> Row:
    acquisition_id = validate_int(acquisition_id, "acquisition id", minimum=1)
    row = _acquisition_row(store, acquisition_id)
    row["events"] = store.all(
        "SELECT * FROM acquisition_events WHERE acquisition_id = ? ORDER BY id",
        (acquisition_id,),
    )
    return row


def propose_acquisition(
    store: Store,
    actor: str,
    *,
    species_code: str,
    quantity: int = 1,
    source_kind: str = "purchase",
    institution_code: str | None = None,
    unit_cost: str | int | None = None,
    transport_cost: str | int | None = None,
    destination_tank_code: str | None = None,
    quarantine_tank_code: str | None = None,
    expected_on: str | None = None,
    permit_reference: str = "",
    rationale: str = "",
    return_due_on: str | None = None,
    proposed_on: str | None = None,
    notes: str = "",
) -> Row:
    quantity = validate_int(quantity, "quantity", minimum=1, maximum=100_000)
    source_kind = validate_choice(source_kind, SOURCE_KINDS, "source_kind")
    unit_cents = _money(unit_cost, "unit_cost")
    transport_cents = _money(transport_cost, "transport_cost")
    if source_kind in ("donation", "rescue", "confiscation", "bred") and unit_cents:
        raise ValidationError(
            f"a {source_kind} acquisition has no purchase price; "
            "record transport cost instead",
            code="cost_not_applicable",
        )
    if source_kind == "loan-in" and not return_due_on:
        raise ValidationError(
            "a loan-in needs a return_due_on date", code="return_date_required"
        )
    if source_kind != "loan-in" and return_due_on:
        raise ValidationError(
            "return_due_on only applies to a loan-in", code="return_date_na"
        )
    proposed = _date_or_today(proposed_on, "proposed_on")
    expected = parse_date(expected_on, "expected_on") if expected_on else None
    if expected:
        _require_not_before(expected, proposed, "expected_on", "proposed_on")
    return_due = parse_date(return_due_on, "return_due_on") if return_due_on else None
    if return_due and expected:
        _require_not_before(return_due, expected, "return_due_on", "expected_on")
    permit_reference = optional_text(permit_reference, "permit_reference", max_len=120)
    rationale = optional_text(rationale, "rationale")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        species = species_mod.get_species(store, species_code)
        institution = _require_trading_institution(store, institution_code)
        if (
            species["conservation_status"] in THREATENED
            and institution is not None
            and institution["accreditation_expires_on"]
            and institution["accreditation_expires_on"] < proposed
        ):
            raise ConflictError(
                f"{institution['code']} accreditation expired on "
                f"{institution['accreditation_expires_on']}; it cannot send "
                f"threatened species {species['code']}",
                code="accreditation_expired",
            )
        destination = None
        if destination_tank_code:
            destination = tanks_mod.get_tank(store, destination_tank_code)
            _check_destination(store, species, destination, quantity)
        quarantine = None
        if quarantine_tank_code:
            quarantine = tanks_mod.get_tank(store, quarantine_tank_code)
            if quarantine["status"] != "quarantine":
                raise ConflictError(
                    f"quarantine tank {quarantine['code']} is "
                    f"{quarantine['status']}, not quarantine",
                    code="tank_not_quarantine",
                )
            problems = species_mod.check_tank_fit(species, quarantine)
            if problems:
                raise ConflictError(
                    f"{species['code']} cannot be quarantined in "
                    f"{quarantine['code']}: " + "; ".join(problems),
                    code="tank_fit",
                )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO acquisitions (code, species_code, quantity,"
            " source_kind, institution_code, unit_cost_cents,"
            " transport_cost_cents, status, proposed_by, proposed_on,"
            " rationale, permit_reference, destination_tank_code,"
            " quarantine_tank_code, expected_on, return_due_on, notes,"
            " created_at, updated_at) VALUES ('PENDING', ?, ?, ?, ?, ?, ?,"
            " 'proposed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                species["code"],
                quantity,
                source_kind,
                institution["code"] if institution else None,
                unit_cents,
                transport_cents,
                actor,
                proposed,
                rationale,
                permit_reference,
                destination["code"] if destination else None,
                quarantine["code"] if quarantine else None,
                expected,
                return_due,
                notes,
                stamp,
                stamp,
            ),
        )
        acquisition_id = int(cursor.lastrowid or 0)
        code = f"ACQ-{acquisition_id:04d}"
        conn.execute(
            "UPDATE acquisitions SET code = ? WHERE id = ?", (code, acquisition_id)
        )
        _acquisition_event(
            conn, acquisition_id, "", "proposed", actor, rationale, proposed
        )
        store.audit(
            conn,
            actor,
            "propose",
            "acquisition",
            code,
            f"{quantity} x {species['code']} via {source_kind}",
        )
    return _acquisition_row(store, acquisition_id)


def _acquisition_event(
    conn: sqlite3.Connection,
    acquisition_id: int,
    from_status: str,
    to_status: str,
    actor: str,
    reason: str,
    on_date: str,
) -> None:
    conn.execute(
        "INSERT INTO acquisition_events (acquisition_id, from_status,"
        " to_status, actor, reason, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (acquisition_id, from_status, to_status, actor, reason, on_date, now_iso()),
    )


def _transition_acquisition(
    store: Store,
    actor: str,
    acquisition_id: int,
    *,
    allowed: tuple[str, ...],
    target: str,
    on: str | None,
    reason: str = "",
    extra: dict[str, object] | None = None,
    check: object = None,
) -> Row:
    day = _date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = _acquisition_row(store, acquisition_id)
        if row["status"] not in allowed:
            raise ConflictError(
                f"acquisition {row['code']} is {row['status']}; it cannot "
                f"become {target} (allowed from {', '.join(allowed)})",
                code="invalid_transition",
            )
        if callable(check):
            check(row, day)
        assignments = ["status = ?", "updated_at = ?"]
        params: list[object] = [target, now_iso()]
        for column, value in (extra or {}).items():
            assignments.append(f"{column} = ?")
            params.append(value)
        params.append(acquisition_id)
        conn.execute(
            f"UPDATE acquisitions SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
            tuple(params),
        )
        _acquisition_event(
            conn, acquisition_id, str(row["status"]), target, actor, reason, day
        )
        store.audit(
            conn,
            actor,
            target,
            "acquisition",
            str(row["code"]),
            f"{row['status']} -> {target}" + (f": {reason}" if reason else ""),
        )
    return _acquisition_row(store, acquisition_id)


def decide_acquisition(
    store: Store,
    actor: str,
    acquisition_id: int,
    *,
    approve: bool,
    reason: str = "",
    on: str | None = None,
) -> Row:
    if not approve and not reason.strip():
        raise ValidationError(
            "rejecting an acquisition needs a reason", code="reason_required"
        )

    def check(row: Row, day: str) -> None:
        _require_not_before(
            day, str(row["proposed_on"]), "decision date", "proposed_on"
        )
        if approve and row["needs_four_eyes"] and actor == row["proposed_by"]:
            raise ConflictError(
                f"acquisition {row['code']} needs approval from someone "
                f"other than its proposer {row['proposed_by']} "
                "(threatened species or high value)",
                code="four_eyes_required",
            )
        if approve:
            _require_trading_institution(store, row["institution_code"])
            if row["destination_tank_code"]:
                species = species_mod.get_species(store, str(row["species_code"]))
                tank = tanks_mod.get_tank(store, str(row["destination_tank_code"]))
                _check_destination(
                    store,
                    species,
                    tank,
                    int(row["quantity"]),
                    exclude_acquisition=int(row["id"]),
                )

    return _transition_acquisition(
        store,
        actor,
        acquisition_id,
        allowed=("proposed",),
        target="approved" if approve else "rejected",
        on=on,
        reason=reason,
        extra={
            "decided_by": actor,
            "decided_on": _date_or_today(on, "on"),
            "decision_reason": optional_text(reason, "reason", max_len=300),
        },
        check=check,
    )


def order_acquisition(
    store: Store, actor: str, acquisition_id: int, *, on: str | None = None
) -> Row:
    def check(row: Row, day: str) -> None:
        if row["decided_on"]:
            _require_not_before(day, str(row["decided_on"]), "order date", "decided_on")

    return _transition_acquisition(
        store,
        actor,
        acquisition_id,
        allowed=("approved",),
        target="ordered",
        on=on,
        check=check,
    )


def ship_acquisition(
    store: Store,
    actor: str,
    acquisition_id: int,
    *,
    on: str | None = None,
    expected_on: str | None = None,
) -> Row:
    extra: dict[str, object] = {"shipped_on": _date_or_today(on, "on")}
    if expected_on:
        extra["expected_on"] = parse_date(expected_on, "expected_on")

    def check(row: Row, day: str) -> None:
        _require_not_before(day, str(row["proposed_on"]), "ship date", "proposed_on")
        if expected_on and expected_on < day:
            raise ValidationError(
                "expected_on is before the ship date", code="date_order"
            )

    return _transition_acquisition(
        store,
        actor,
        acquisition_id,
        allowed=("approved", "ordered"),
        target="in-transit",
        on=on,
        extra=extra,
        check=check,
    )


def cancel_acquisition(
    store: Store,
    actor: str,
    acquisition_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    if not reason.strip():
        raise ValidationError(
            "cancelling an acquisition needs a reason", code="reason_required"
        )
    return _transition_acquisition(
        store,
        actor,
        acquisition_id,
        allowed=("proposed", "approved", "ordered"),
        target="cancelled",
        on=on,
        reason=reason,
    )


def receive_acquisition(
    store: Store,
    actor: str,
    acquisition_id: int,
    *,
    specimen_code: str,
    quarantine_tank_code: str | None = None,
    quarantine_days: int | None = None,
    sex: str = "unknown",
    life_stage: str = "adult",
    name: str = "",
    on: str | None = None,
) -> Row:
    """Receive the animals: create the specimen and open quarantine."""
    specimen_code = validate_code(specimen_code, "specimen code")
    sex = validate_choice(sex, specimens_mod.SEXES, "sex")
    life_stage = validate_choice(life_stage, specimens_mod.LIFE_STAGES, "life_stage")
    name = optional_text(name, "name", max_len=120)
    if quarantine_days is not None:
        quarantine_days = validate_int(
            quarantine_days, "quarantine_days", minimum=1, maximum=365
        )
    arrived = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = _acquisition_row(store, acquisition_id)
        if row["status"] not in ("approved", "ordered", "in-transit"):
            raise ConflictError(
                f"acquisition {row['code']} is {row['status']}; only an "
                "approved, ordered or in-transit acquisition can be received",
                code="invalid_transition",
            )
        _require_not_before(arrived, str(row["proposed_on"]), "arrival", "proposed_on")
        if row["shipped_on"]:
            _require_not_before(
                arrived, str(row["shipped_on"]), "arrival", "shipped_on"
            )
        tank_code = quarantine_tank_code or row["quarantine_tank_code"]
        if not tank_code:
            raise ValidationError(
                "receiving needs a quarantine tank: pass one or set it on "
                "the acquisition proposal",
                code="quarantine_tank_required",
            )
        species = species_mod.get_species(store, str(row["species_code"]))
        tank = tanks_mod.get_tank(store, str(tank_code))
        if tank["status"] != "quarantine":
            raise ConflictError(
                f"arrivals go to a quarantine tank; {tank['code']} is "
                f"{tank['status']}",
                code="tank_not_quarantine",
            )
        if conn.execute(
            "SELECT 1 FROM specimens WHERE code = ?", (specimen_code,)
        ).fetchone():
            raise ConflictError(
                f"specimen {specimen_code} already exists", code="duplicate"
            )
        specimens_mod.check_placement(
            store, species, tank, int(row["quantity"]), quarantine=True
        )
        days = quarantine_days or specimens_mod.default_observation_days(species)
        stamp = now_iso()
        source = f"{row['source_kind']} via {row['code']}" + (
            f" from {row['institution_code']}" if row["institution_code"] else ""
        )
        conn.execute(
            "INSERT INTO specimens (code, species_code, tank_code, name,"
            " quantity, sex, life_stage, status, acquired_on, source,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " 'quarantine', ?, ?, ?, ?, ?)",
            (
                specimen_code,
                species["code"],
                tank["code"],
                name,
                row["quantity"],
                sex,
                life_stage,
                arrived,
                source,
                f"acquisition {row['code']}",
                stamp,
                stamp,
            ),
        )
        conn.execute(
            "INSERT INTO quarantine_cases (specimen_code, tank_code,"
            " intake_on, observation_days, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'observing', ?, ?)",
            (specimen_code, tank["code"], arrived, days, stamp, stamp),
        )
        conn.execute(
            "UPDATE acquisitions SET status = 'arrived', arrived_on = ?,"
            " specimen_code = ?, quarantine_tank_code = ?, updated_at = ?"
            " WHERE id = ?",
            (arrived, specimen_code, tank["code"], stamp, acquisition_id),
        )
        _acquisition_event(
            conn,
            acquisition_id,
            str(row["status"]),
            "arrived",
            actor,
            f"specimen {specimen_code} into quarantine {tank['code']} for {days}d",
            arrived,
        )
        store.audit(
            conn,
            actor,
            "receive",
            "acquisition",
            str(row["code"]),
            f"{row['quantity']} x {species['code']} as {specimen_code} "
            f"into quarantine {tank['code']}",
        )
        store.audit(
            conn,
            actor,
            "create",
            "specimen",
            specimen_code,
            f"via acquisition {row['code']}",
        )
    return _acquisition_row(store, acquisition_id)


def complete_acquisition(
    store: Store, actor: str, acquisition_id: int, *, on: str | None = None
) -> Row:
    """Close an arrived acquisition once quarantine has released it."""

    def check(row: Row, day: str) -> None:
        specimen_code = row["specimen_code"]
        if specimen_code:
            specimen = specimens_mod.get_specimen(store, str(specimen_code))
            if specimen["status"] == "quarantine":
                raise ConflictError(
                    f"specimen {specimen_code} is still in quarantine; "
                    "release it before completing the acquisition",
                    code="still_in_quarantine",
                )

    return _transition_acquisition(
        store,
        actor,
        acquisition_id,
        allowed=("arrived",),
        target="completed",
        on=on,
        check=check,
    )


def list_acquisitions(
    store: Store,
    *,
    status: str | None = None,
    species_code: str | None = None,
    institution_code: str | None = None,
    overdue_as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("a.status = ?")
        params.append(validate_choice(status, ACQUISITION_STATUSES, "status"))
    if species_code is not None:
        clauses.append("a.species_code = ?")
        params.append(validate_code(species_code, "species code"))
    if institution_code is not None:
        clauses.append("a.institution_code = ?")
        params.append(validate_code(institution_code, "institution code"))
    if overdue_as_of is not None:
        clauses.append(
            "a.status IN ('approved', 'ordered', 'in-transit')"
            " AND a.expected_on IS NOT NULL AND a.expected_on < ?"
        )
        params.append(parse_date(overdue_as_of, "overdue_as_of"))
    sql = (
        "SELECT a.*, s.common_name, s.conservation_status,"
        " i.name AS institution_name FROM acquisitions a"
        " JOIN species s ON s.code = a.species_code"
        " LEFT JOIN institutions i ON i.code = a.institution_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY a.id"
    return [_enrich_acquisition(r) for r in store.all(sql, tuple(params))]


# -- deaccessions -------------------------------------------------------


def _deaccession_row(store: Store, deaccession_id: int) -> Row:
    row = store.one(
        "SELECT d.*, sp.species_code, s.common_name, i.name AS"
        " institution_name FROM deaccessions d"
        " JOIN specimens sp ON sp.code = d.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " LEFT JOIN institutions i ON i.code = d.institution_code"
        " WHERE d.id = ?",
        (deaccession_id,),
    )
    if row is None:
        raise NotFoundError(
            f"deaccession {deaccession_id} does not exist",
            code="deaccession_not_found",
        )
    row["transport_cost"] = format_money(int(row["transport_cost_cents"]))
    return row


def get_deaccession(store: Store, deaccession_id: int) -> Row:
    deaccession_id = validate_int(deaccession_id, "deaccession id", minimum=1)
    row = _deaccession_row(store, deaccession_id)
    row["events"] = store.all(
        "SELECT * FROM deaccession_events WHERE deaccession_id = ? ORDER BY id",
        (deaccession_id,),
    )
    return row


def _check_departable(store: Store, specimen: Row, quantity: int, *, kind: str) -> None:
    if specimen["status"] == "quarantine":
        raise ConflictError(
            f"specimen {specimen['code']} is in quarantine and cannot leave",
            code="specimen_in_quarantine",
        )
    if specimen["status"] != "resident":
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['status']}; only a "
            "resident animal can be deaccessioned",
            code="specimen_not_live",
        )
    if quantity > int(specimen["quantity"]):
        raise ConflictError(
            f"specimen {specimen['code']} holds {specimen['quantity']} "
            f"animal(s); cannot send {quantity}",
            code="quantity_exceeded",
        )
    active = store.scalar(
        "SELECT COUNT(*) FROM treatment_courses WHERE specimen_code = ?"
        " AND status = 'active'",
        (specimen["code"],),
    )
    if active:
        raise ConflictError(
            f"specimen {specimen['code']} has {active} active treatment "
            "course(s); finish or stop treatment before it leaves",
            code="under_treatment",
        )
    remaining = int(specimen["quantity"]) - quantity
    if 0 < remaining:
        species = species_mod.get_species(store, str(specimen["species_code"]))
        others = int(
            store.scalar(
                "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
                " WHERE tank_code = ? AND species_code = ?"
                " AND status = 'resident' AND code != ?",
                (specimen["tank_code"], specimen["species_code"], specimen["code"]),
            )
            or 0
        )
        if remaining + others < int(species["min_group_size"]):
            raise ConflictError(
                f"sending {quantity} would strand {remaining + others} "
                f"{species['code']} in {specimen['tank_code']}, below the "
                f"minimum group of {species['min_group_size']}",
                code="min_group_size",
            )
    if kind == "release":
        species = species_mod.get_species(store, str(specimen["species_code"]))
        if species["conservation_status"] == "extinct-in-wild":
            raise ConflictError(
                f"{species['code']} is extinct in the wild; release needs "
                "a managed reintroduction programme, not a deaccession",
                code="release_forbidden",
            )


def propose_deaccession(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    kind: str = "transfer-out",
    quantity: int | None = None,
    institution_code: str | None = None,
    reason: str,
    permit_reference: str = "",
    transport_cost: str | int | None = None,
    scheduled_on: str | None = None,
    return_due_on: str | None = None,
    proposed_on: str | None = None,
    notes: str = "",
) -> Row:
    kind = validate_choice(kind, DEACCESSION_KINDS, "kind")
    reason = validate_text(reason, "reason", max_len=300)
    transport_cents = _money(transport_cost, "transport_cost")
    if kind in ("loan-out", "transfer-out", "return") and not institution_code:
        raise ValidationError(
            f"a {kind} needs a destination institution",
            code="institution_required",
        )
    if kind == "release" and institution_code:
        raise ValidationError(
            "a release has no destination institution", code="institution_na"
        )
    if kind == "loan-out" and not return_due_on:
        raise ValidationError(
            "a loan-out needs a return_due_on date", code="return_date_required"
        )
    if kind != "loan-out" and return_due_on:
        raise ValidationError(
            "return_due_on only applies to a loan-out", code="return_date_na"
        )
    proposed = _date_or_today(proposed_on, "proposed_on")
    scheduled = parse_date(scheduled_on, "scheduled_on") if scheduled_on else None
    if scheduled:
        _require_not_before(scheduled, proposed, "scheduled_on", "proposed_on")
    return_due = parse_date(return_due_on, "return_due_on") if return_due_on else None
    if return_due and scheduled:
        _require_not_before(return_due, scheduled, "return_due_on", "scheduled_on")
    permit_reference = optional_text(permit_reference, "permit_reference", max_len=120)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        qty = quantity if quantity is not None else int(specimen["quantity"])
        qty = validate_int(qty, "quantity", minimum=1, maximum=100_000)
        institution = _require_trading_institution(store, institution_code)
        _check_departable(store, specimen, qty, kind=kind)
        open_claims = int(
            store.scalar(
                "SELECT COALESCE(SUM(quantity), 0) FROM deaccessions"
                " WHERE specimen_code = ? AND status IN"
                " ('proposed', 'approved', 'scheduled')",
                (specimen["code"],),
            )
            or 0
        )
        if open_claims + qty > int(specimen["quantity"]):
            raise ConflictError(
                f"open deaccessions already claim {open_claims} of "
                f"{specimen['quantity']} animal(s) in {specimen['code']}",
                code="already_claimed",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO deaccessions (code, specimen_code, quantity, kind,"
            " institution_code, status, proposed_by, proposed_on, reason,"
            " permit_reference, transport_cost_cents, scheduled_on,"
            " return_due_on, notes, created_at, updated_at)"
            " VALUES ('PENDING', ?, ?, ?, ?, 'proposed', ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?)",
            (
                specimen["code"],
                qty,
                kind,
                institution["code"] if institution else None,
                actor,
                proposed,
                reason,
                permit_reference,
                transport_cents,
                scheduled,
                return_due,
                notes,
                stamp,
                stamp,
            ),
        )
        deaccession_id = int(cursor.lastrowid or 0)
        code = f"DEA-{deaccession_id:04d}"
        conn.execute(
            "UPDATE deaccessions SET code = ? WHERE id = ?", (code, deaccession_id)
        )
        _deaccession_event(
            conn, deaccession_id, "", "proposed", actor, reason, proposed
        )
        store.audit(
            conn,
            actor,
            "propose",
            "deaccession",
            code,
            f"{qty} x {specimen['code']} via {kind}: {reason}",
        )
    return _deaccession_row(store, deaccession_id)


def _deaccession_event(
    conn: sqlite3.Connection,
    deaccession_id: int,
    from_status: str,
    to_status: str,
    actor: str,
    reason: str,
    on_date: str,
) -> None:
    conn.execute(
        "INSERT INTO deaccession_events (deaccession_id, from_status,"
        " to_status, actor, reason, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (deaccession_id, from_status, to_status, actor, reason, on_date, now_iso()),
    )


def _transition_deaccession(
    store: Store,
    actor: str,
    deaccession_id: int,
    *,
    allowed: tuple[str, ...],
    target: str,
    on: str | None,
    reason: str = "",
    extra: dict[str, object] | None = None,
    check: object = None,
) -> Row:
    day = _date_or_today(on, "on")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = _deaccession_row(store, deaccession_id)
        if row["status"] not in allowed:
            raise ConflictError(
                f"deaccession {row['code']} is {row['status']}; it cannot "
                f"become {target} (allowed from {', '.join(allowed)})",
                code="invalid_transition",
            )
        if callable(check):
            check(row, day)
        assignments = ["status = ?", "updated_at = ?"]
        params: list[object] = [target, now_iso()]
        for column, value in (extra or {}).items():
            assignments.append(f"{column} = ?")
            params.append(value)
        params.append(deaccession_id)
        conn.execute(
            f"UPDATE deaccessions SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
            tuple(params),
        )
        _deaccession_event(
            conn, deaccession_id, str(row["status"]), target, actor, reason, day
        )
        store.audit(
            conn,
            actor,
            target,
            "deaccession",
            str(row["code"]),
            f"{row['status']} -> {target}" + (f": {reason}" if reason else ""),
        )
    return _deaccession_row(store, deaccession_id)


def decide_deaccession(
    store: Store,
    actor: str,
    deaccession_id: int,
    *,
    approve: bool,
    reason: str = "",
    on: str | None = None,
) -> Row:
    if not approve and not reason.strip():
        raise ValidationError(
            "rejecting a deaccession needs a reason", code="reason_required"
        )

    def check(row: Row, day: str) -> None:
        _require_not_before(
            day, str(row["proposed_on"]), "decision date", "proposed_on"
        )
        species = species_mod.get_species(store, str(row["species_code"]))
        if (
            approve
            and species["conservation_status"] in THREATENED
            and actor == row["proposed_by"]
        ):
            raise ConflictError(
                f"deaccession {row['code']} moves threatened species "
                f"{species['code']}; approval must come from someone other "
                f"than its proposer {row['proposed_by']}",
                code="four_eyes_required",
            )
        if approve:
            _require_trading_institution(store, row["institution_code"])
            specimen = specimens_mod.get_specimen(store, str(row["specimen_code"]))
            _check_departable(
                store, specimen, int(row["quantity"]), kind=str(row["kind"])
            )

    return _transition_deaccession(
        store,
        actor,
        deaccession_id,
        allowed=("proposed",),
        target="approved" if approve else "rejected",
        on=on,
        reason=reason,
        extra={
            "decided_by": actor,
            "decided_on": _date_or_today(on, "on"),
            "decision_reason": optional_text(reason, "reason", max_len=300),
        },
        check=check,
    )


def schedule_deaccession(
    store: Store,
    actor: str,
    deaccession_id: int,
    *,
    scheduled_on: str,
    on: str | None = None,
) -> Row:
    scheduled = parse_date(scheduled_on, "scheduled_on")

    def check(row: Row, day: str) -> None:
        _require_not_before(
            scheduled, str(row["proposed_on"]), "scheduled_on", "proposed_on"
        )
        if row["return_due_on"]:
            _require_not_before(
                str(row["return_due_on"]), scheduled, "return_due_on", "scheduled_on"
            )

    return _transition_deaccession(
        store,
        actor,
        deaccession_id,
        allowed=("approved", "scheduled"),
        target="scheduled",
        on=on,
        extra={"scheduled_on": scheduled},
        check=check,
    )


def depart_deaccession(
    store: Store, actor: str, deaccession_id: int, *, on: str | None = None
) -> Row:
    """The animals leave: split or close the specimen record."""
    departed = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        row = _deaccession_row(store, deaccession_id)
        if row["status"] not in ("approved", "scheduled"):
            raise ConflictError(
                f"deaccession {row['code']} is {row['status']}; only an "
                "approved or scheduled deaccession can depart",
                code="invalid_transition",
            )
        _require_not_before(
            departed, str(row["proposed_on"]), "departure", "proposed_on"
        )
        _require_trading_institution(store, row["institution_code"])
        specimen = specimens_mod.get_specimen(store, str(row["specimen_code"]))
        _check_departable(store, specimen, int(row["quantity"]), kind=str(row["kind"]))
        remaining = int(specimen["quantity"]) - int(row["quantity"])
        stamp = now_iso()
        if remaining == 0:
            new_status = "released" if row["kind"] == "release" else "transferred-out"
            conn.execute(
                "UPDATE specimens SET status = ?, tank_code = NULL,"
                " updated_at = ? WHERE code = ?",
                (new_status, stamp, specimen["code"]),
            )
        else:
            conn.execute(
                "UPDATE specimens SET quantity = ?, updated_at = ?" " WHERE code = ?",
                (remaining, stamp, specimen["code"]),
            )
        conn.execute(
            "INSERT INTO transfers (specimen_code, from_tank_code,"
            " to_tank_code, reason, actor, at) VALUES (?, ?, NULL, ?, ?, ?)",
            (
                specimen["code"],
                specimen["tank_code"],
                f"{row['kind']} via {row['code']}"
                + (f" to {row['institution_code']}" if row["institution_code"] else ""),
                actor,
                stamp,
            ),
        )
        target = "departed" if row["kind"] == "loan-out" else "completed"
        conn.execute(
            "UPDATE deaccessions SET status = ?, departed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (target, departed, stamp, deaccession_id),
        )
        _deaccession_event(
            conn, deaccession_id, str(row["status"]), target, actor, "", departed
        )
        store.audit(
            conn,
            actor,
            "depart",
            "deaccession",
            str(row["code"]),
            f"{row['quantity']} x {specimen['code']} left via {row['kind']}",
        )
    return _deaccession_row(store, deaccession_id)


def return_loan(
    store: Store,
    actor: str,
    deaccession_id: int,
    *,
    quarantine_tank_code: str,
    on: str | None = None,
    quarantine_days: int | None = None,
) -> Row:
    """A loaned animal comes back, into quarantine like any arrival."""
    returned = _date_or_today(on, "on")
    if quarantine_days is not None:
        quarantine_days = validate_int(
            quarantine_days, "quarantine_days", minimum=1, maximum=365
        )
    with store.mutate(actor) as conn:
        row = _deaccession_row(store, deaccession_id)
        if row["kind"] != "loan-out" or row["status"] != "departed":
            raise ConflictError(
                f"deaccession {row['code']} is a {row['kind']} in state "
                f"{row['status']}; only a departed loan-out can return",
                code="invalid_transition",
            )
        if row["departed_on"]:
            _require_not_before(
                returned, str(row["departed_on"]), "return", "departed_on"
            )
        specimen = specimens_mod.get_specimen(store, str(row["specimen_code"]))
        species = species_mod.get_species(store, str(specimen["species_code"]))
        tank = tanks_mod.get_tank(store, quarantine_tank_code)
        if tank["status"] != "quarantine":
            raise ConflictError(
                f"returning animals go to a quarantine tank; {tank['code']} "
                f"is {tank['status']}",
                code="tank_not_quarantine",
            )
        specimens_mod.check_placement(
            store, species, tank, int(row["quantity"]), quarantine=True
        )
        stamp = now_iso()
        days = quarantine_days or specimens_mod.default_observation_days(species)
        if specimen["status"] == "transferred-out":
            conn.execute(
                "UPDATE specimens SET status = 'quarantine', tank_code = ?,"
                " quantity = ?, updated_at = ? WHERE code = ?",
                (tank["code"], row["quantity"], stamp, specimen["code"]),
            )
        else:
            # Part of the group stayed; the returnees need their own
            # record so quarantine state does not swallow the residents.
            returnee_code = f"{specimen['code']}-R{deaccession_id}"
            if conn.execute(
                "SELECT 1 FROM specimens WHERE code = ?", (returnee_code,)
            ).fetchone():
                raise ConflictError(
                    f"specimen {returnee_code} already exists", code="duplicate"
                )
            conn.execute(
                "INSERT INTO specimens (code, species_code, tank_code,"
                " name, quantity, sex, life_stage, status, acquired_on,"
                " source, notes, created_at, updated_at) VALUES (?, ?, ?,"
                " '', ?, ?, ?, 'quarantine', ?, ?, ?, ?, ?)",
                (
                    returnee_code,
                    species["code"],
                    tank["code"],
                    row["quantity"],
                    specimen["sex"],
                    specimen["life_stage"],
                    returned,
                    f"loan return via {row['code']}",
                    f"split from {specimen['code']}",
                    stamp,
                    stamp,
                ),
            )
            specimen = {**specimen, "code": returnee_code}
        conn.execute(
            "INSERT INTO quarantine_cases (specimen_code, tank_code,"
            " intake_on, observation_days, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'observing', ?, ?)",
            (specimen["code"], tank["code"], returned, days, stamp, stamp),
        )
        conn.execute(
            "UPDATE deaccessions SET status = 'returned', returned_on = ?,"
            " updated_at = ? WHERE id = ?",
            (returned, stamp, deaccession_id),
        )
        _deaccession_event(
            conn, deaccession_id, "departed", "returned", actor, "", returned
        )
        store.audit(
            conn,
            actor,
            "return",
            "deaccession",
            str(row["code"]),
            f"{row['quantity']} x {specimen['code']} back into quarantine "
            f"{tank['code']}",
        )
    return _deaccession_row(store, deaccession_id)


def cancel_deaccession(
    store: Store,
    actor: str,
    deaccession_id: int,
    *,
    reason: str,
    on: str | None = None,
) -> Row:
    if not reason.strip():
        raise ValidationError(
            "cancelling a deaccession needs a reason", code="reason_required"
        )
    return _transition_deaccession(
        store,
        actor,
        deaccession_id,
        allowed=("proposed", "approved", "scheduled"),
        target="cancelled",
        on=on,
        reason=reason,
    )


def list_deaccessions(
    store: Store,
    *,
    status: str | None = None,
    specimen_code: str | None = None,
    institution_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("d.status = ?")
        params.append(validate_choice(status, DEACCESSION_STATUSES, "status"))
    if specimen_code is not None:
        clauses.append("d.specimen_code = ?")
        params.append(validate_code(specimen_code, "specimen code"))
    if institution_code is not None:
        clauses.append("d.institution_code = ?")
        params.append(validate_code(institution_code, "institution code"))
    sql = (
        "SELECT d.*, sp.species_code, s.common_name,"
        " i.name AS institution_name FROM deaccessions d"
        " JOIN specimens sp ON sp.code = d.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " LEFT JOIN institutions i ON i.code = d.institution_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY d.id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["transport_cost"] = format_money(int(row["transport_cost_cents"]))
    return rows


# -- reports ------------------------------------------------------------


def overdue_loans(store: Store, *, as_of: str | None = None) -> Row:
    """Loans in both directions whose return date has passed."""
    day = _date_or_today(as_of, "as_of")
    loans_out = store.all(
        "SELECT d.*, sp.species_code FROM deaccessions d"
        " JOIN specimens sp ON sp.code = d.specimen_code"
        " WHERE d.kind = 'loan-out' AND d.status = 'departed'"
        " AND d.return_due_on IS NOT NULL AND d.return_due_on < ?"
        " ORDER BY d.return_due_on",
        (day,),
    )
    loans_in = store.all(
        "SELECT a.* FROM acquisitions a WHERE a.source_kind = 'loan-in'"
        " AND a.status IN ('arrived', 'completed')"
        " AND a.return_due_on IS NOT NULL AND a.return_due_on < ?"
        " ORDER BY a.return_due_on",
        (day,),
    )
    for row in loans_out + loans_in:
        due = date.fromisoformat(str(row["return_due_on"]))
        row["days_overdue"] = (date.fromisoformat(day) - due).days
    return {
        "as_of": day,
        "loans_out_overdue": loans_out,
        "loans_in_overdue": loans_in,
        "total_overdue": len(loans_out) + len(loans_in),
    }


def collection_report(
    store: Store,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    as_of: str | None = None,
) -> Row:
    """Pipeline, spend and movement summary for the collection."""
    day = _date_or_today(as_of, "as_of")
    start = parse_date(date_from, "from") if date_from else "0001-01-01"
    end = parse_date(date_to, "to") if date_to else "9999-12-31"
    if start > end:
        raise ValidationError("from is after to", code="date_order")

    def count(sql: str, params: tuple[object, ...]) -> int:
        return int(store.scalar(sql, params) or 0)

    by_status = {
        status: count("SELECT COUNT(*) FROM acquisitions WHERE status = ?", (status,))
        for status in ACQUISITION_STATUSES
    }
    deaccession_by_status = {
        status: count("SELECT COUNT(*) FROM deaccessions WHERE status = ?", (status,))
        for status in DEACCESSION_STATUSES
    }
    arrived = store.one(
        "SELECT COUNT(*) AS cases, COALESCE(SUM(quantity), 0) AS animals,"
        " COALESCE(SUM(unit_cost_cents * quantity + transport_cost_cents),"
        " 0) AS spend_cents FROM acquisitions"
        " WHERE arrived_on BETWEEN ? AND ?",
        (start, end),
    ) or {"cases": 0, "animals": 0, "spend_cents": 0}
    departed = store.one(
        "SELECT COUNT(*) AS cases, COALESCE(SUM(quantity), 0) AS animals,"
        " COALESCE(SUM(transport_cost_cents), 0) AS transport_cents"
        " FROM deaccessions WHERE departed_on BETWEEN ? AND ?",
        (start, end),
    ) or {"cases": 0, "animals": 0, "transport_cents": 0}
    committed = store.one(
        "SELECT COUNT(*) AS cases,"
        " COALESCE(SUM(unit_cost_cents * quantity + transport_cost_cents),"
        " 0) AS committed_cents FROM acquisitions"
        " WHERE status IN ('approved', 'ordered', 'in-transit')"
    ) or {"cases": 0, "committed_cents": 0}
    residents = count(
        "SELECT COALESCE(SUM(quantity), 0) FROM specimens" " WHERE status = 'resident'",
        (),
    )
    in_quarantine = count(
        "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
        " WHERE status = 'quarantine'",
        (),
    )
    species_held = count(
        "SELECT COUNT(DISTINCT species_code) FROM specimens"
        " WHERE status IN ('resident', 'quarantine')",
        (),
    )
    threatened_held = count(
        "SELECT COALESCE(SUM(sp.quantity), 0) FROM specimens sp"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE sp.status IN ('resident', 'quarantine')"
        " AND s.conservation_status IN"
        " ('vulnerable', 'endangered', 'critically-endangered',"
        " 'extinct-in-wild')",
        (),
    )
    overdue = overdue_loans(store, as_of=day)
    late_arrivals = count(
        "SELECT COUNT(*) FROM acquisitions"
        " WHERE status IN ('approved', 'ordered', 'in-transit')"
        " AND expected_on IS NOT NULL AND expected_on < ?",
        (day,),
    )
    return {
        "as_of": day,
        "from": None if date_from is None else start,
        "to": None if date_to is None else end,
        "acquisitions_by_status": by_status,
        "deaccessions_by_status": deaccession_by_status,
        "arrivals_in_window": int(arrived["cases"]),
        "animals_arrived_in_window": int(arrived["animals"]),
        "acquisition_spend_cents": int(arrived["spend_cents"]),
        "acquisition_spend": format_money(int(arrived["spend_cents"])),
        "departures_in_window": int(departed["cases"]),
        "animals_departed_in_window": int(departed["animals"]),
        "deaccession_transport_cents": int(departed["transport_cents"]),
        "committed_cases": int(committed["cases"]),
        "committed_cents": int(committed["committed_cents"]),
        "committed": format_money(int(committed["committed_cents"])),
        "resident_animals": residents,
        "quarantine_animals": in_quarantine,
        "species_held": species_held,
        "threatened_animals_held": threatened_held,
        "threatened_share_percent": percent(threatened_held, residents + in_quarantine),
        "overdue_loans": overdue["total_overdue"],
        "late_expected_arrivals": late_arrivals,
        "institutions_active": count(
            "SELECT COUNT(*) FROM institutions WHERE status = 'active'", ()
        ),
        "institutions_blocked_or_suspended": count(
            "SELECT COUNT(*) FROM institutions WHERE status != 'active'", ()
        ),
    }
