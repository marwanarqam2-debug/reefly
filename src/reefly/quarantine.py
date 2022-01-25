"""Quarantine: intake observation, clearance and release rules.

A case moves ``observing -> cleared -> released`` (or ``rejected``).
Clearance requires the full observation period to have elapsed since
intake and no unresolved symptoms on record. Release re-runs every
placement rule against the destination exhibit tank, so an animal can
never leave quarantine into a tank that cannot hold it.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import species as species_mod
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError
from reefly.store import Row, Store
from reefly.values import now_iso, optional_text, parse_date, today_iso

STATUSES = ("observing", "cleared", "released", "rejected")


def _case_row(store: Store, case_id: int) -> Row:
    row = store.one(
        "SELECT q.*, sp.species_code, sp.quantity, s.common_name"
        " FROM quarantine_cases q"
        " JOIN specimens sp ON sp.code = q.specimen_code"
        " JOIN species s ON s.code = sp.species_code WHERE q.id = ?",
        (case_id,),
    )
    if row is None:
        raise NotFoundError(
            f"quarantine case {case_id} does not exist",
            code="quarantine_not_found",
        )
    return row


def open_case_for(store: Store, specimen_code: str) -> Row | None:
    return store.one(
        "SELECT * FROM quarantine_cases WHERE specimen_code = ?"
        " AND status IN ('observing', 'cleared') ORDER BY id DESC LIMIT 1",
        (specimen_code,),
    )


def list_cases(store: Store, *, status: str | None = None) -> list[Row]:
    sql = (
        "SELECT q.*, sp.species_code, s.common_name FROM quarantine_cases q"
        " JOIN specimens sp ON sp.code = q.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
    )
    params: tuple[str, ...] = ()
    if status is not None:
        from reefly.values import validate_choice

        status = validate_choice(status, STATUSES, "status")
        sql += " WHERE q.status = ?"
        params = (status,)
    sql += " ORDER BY q.id"
    rows = store.all(sql, params)
    for row in rows:
        row["earliest_clearance_on"] = earliest_clearance(row)
        row["days_remaining"] = days_remaining(row)
    return rows


def earliest_clearance(case: Row) -> str:
    intake = date.fromisoformat(str(case["intake_on"]))
    return (intake + timedelta(days=int(case["observation_days"]))).isoformat()


def days_remaining(case: Row, *, on: str | None = None) -> int:
    if case["status"] != "observing":
        return 0
    reference = date.fromisoformat(on or today_iso())
    remaining = (date.fromisoformat(earliest_clearance(case)) - reference).days
    return max(0, remaining)


def record_symptoms(store: Store, actor: str, specimen_code: str, symptoms: str) -> Row:
    symptoms = optional_text(symptoms, "symptoms")
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None or case["status"] != "observing":
            raise ConflictError(
                f"specimen {specimen_code} has no observing quarantine case",
                code="no_open_case",
            )
        conn.execute(
            "UPDATE quarantine_cases SET symptoms = ?, updated_at = ?" " WHERE id = ?",
            (symptoms, now_iso(), case["id"]),
        )
        store.audit(
            conn,
            actor,
            "symptoms",
            "quarantine",
            str(specimen["code"]),
            symptoms or "symptoms cleared from record",
        )
        case_id = int(case["id"])
    return _case_row(store, case_id)


def clear_case(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    cleared_on: str | None = None,
    notes: str = "",
) -> Row:
    cleared = parse_date(cleared_on, "cleared_on") if cleared_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        if case["status"] != "observing":
            raise ConflictError(
                f"quarantine case for {specimen_code} is {case['status']}",
                code="invalid_transition",
            )
        earliest = earliest_clearance(case)
        if cleared < earliest:
            raise ConflictError(
                f"observation period ends {earliest}; cannot clear on"
                f" {cleared} ({days_remaining(case, on=cleared)} day(s) left)",
                code="observation_incomplete",
            )
        if str(case["symptoms"]).strip():
            raise ConflictError(
                f"specimen {specimen_code} has unresolved symptoms on"
                f" record: {case['symptoms']}",
                code="symptoms_unresolved",
            )
        conn.execute(
            "UPDATE quarantine_cases SET status = 'cleared', cleared_on = ?,"
            " notes = ?, updated_at = ? WHERE id = ?",
            (cleared, notes, now_iso(), case["id"]),
        )
        store.audit(
            conn,
            actor,
            "clear",
            "quarantine",
            str(specimen["code"]),
            f"cleared on {cleared}",
        )
        case_id = int(case["id"])
    return _case_row(store, case_id)


def release_case(
    store: Store,
    actor: str,
    specimen_code: str,
    destination_tank_code: str,
    *,
    released_on: str | None = None,
) -> Row:
    released = parse_date(released_on, "released_on") if released_on else today_iso()
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        if case["status"] != "cleared":
            raise ConflictError(
                f"quarantine case for {specimen_code} is {case['status']};"
                " clear it before release",
                code="not_cleared",
            )
        destination = tanks_mod.get_tank(store, destination_tank_code)
        species = species_mod.get_species(store, str(specimen["species_code"]))
        specimens_mod.check_placement(
            store,
            species,
            destination,
            int(specimen["quantity"]),
            exclude_specimen=str(specimen["code"]),
        )
        conn.execute(
            "UPDATE quarantine_cases SET status = 'released',"
            " released_on = ?, destination_tank_code = ?, updated_at = ?"
            " WHERE id = ?",
            (released, destination["code"], now_iso(), case["id"]),
        )
        conn.execute(
            "UPDATE specimens SET status = 'resident', tank_code = ?,"
            " updated_at = ? WHERE code = ?",
            (destination["code"], now_iso(), specimen["code"]),
        )
        conn.execute(
            "INSERT INTO transfers (specimen_code, from_tank_code,"
            " to_tank_code, reason, actor, at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                case["tank_code"],
                destination["code"],
                "quarantine release",
                actor,
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "release",
            "quarantine",
            str(specimen["code"]),
            f"released to {destination['code']} on {released}",
        )
    return specimens_mod.get_specimen(store, specimen_code)


def reject_case(
    store: Store, actor: str, specimen_code: str, *, reason: str = ""
) -> Row:
    """Reject an intake: the animal leaves the collection (returned etc.)."""
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        specimen = specimens_mod.get_specimen(store, specimen_code)
        case = open_case_for(store, str(specimen["code"]))
        if case is None:
            raise ConflictError(
                f"specimen {specimen_code} has no open quarantine case",
                code="no_open_case",
            )
        conn.execute(
            "UPDATE quarantine_cases SET status = 'rejected', notes = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), case["id"]),
        )
        conn.execute(
            "UPDATE specimens SET status = 'transferred-out', tank_code = NULL,"
            " updated_at = ? WHERE code = ?",
            (now_iso(), specimen["code"]),
        )
        store.audit(conn, actor, "reject", "quarantine", str(specimen["code"]), reason)
        case_id = int(case["id"])
    return _case_row(store, case_id)
