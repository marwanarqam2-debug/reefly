"""Specimens: individual animals and managed groups.

Placement is where husbandry rules bite. Adding or moving a specimen
checks, inside one transaction:

* the species fits the tank (salinity class, temperature band);
* no resident species is marked incompatible with it;
* total bioload stays within the tank's capacity;
* social species meet their minimum group size in that tank;
* the tank is in a state that may receive animals;
* the tank's nitrogen cycle is established (see ``reefly.cycling``),
  or a senior keeper explicitly overrides with a recorded reason.
"""

from __future__ import annotations

from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
)

SEXES = ("male", "female", "mixed", "unknown")
LIFE_STAGES = ("egg", "larva", "juvenile", "subadult", "adult", "senior")
STATUSES = ("resident", "quarantine", "deceased", "transferred-out", "released")
LIVE_STATUSES = ("resident", "quarantine")


def get_specimen(store: Store, code: str) -> Row:
    code = validate_code(code, "specimen code")
    row = store.one(
        "SELECT sp.*, s.common_name, s.scientific_name"
        " FROM specimens sp JOIN species s ON s.code = sp.species_code"
        " WHERE sp.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(
            f"specimen {code} does not exist", code="specimen_not_found"
        )
    return row


def check_placement(
    store: Store,
    species: Row,
    tank: Row,
    quantity: int,
    *,
    exclude_specimen: str | None = None,
    quarantine: bool = False,
    cycle_override_by: str | None = None,
    cycle_override_reason: str = "",
) -> Row | None:
    """Raise ConflictError if ``quantity`` of ``species`` cannot enter tank.

    Returns the tank's cycle case when stocking proceeds only on a
    senior cycle override, so the caller can record the override in
    the same transaction; ``None`` for an ordinary placement.
    """
    problems = species_mod.check_tank_fit(species, tank)
    if problems:
        raise ConflictError(
            f"{species['code']} cannot live in {tank['code']}: " + "; ".join(problems),
            code="tank_fit",
        )
    from reefly import cycling as cycling_mod
    from reefly import equipment as equipment_mod

    equipment_mod.assert_tank_life_support(store, tank)
    overridden_cycle = cycling_mod.assert_stocking_allowed(
        store,
        tank,
        override_by=cycle_override_by,
        override_reason=cycle_override_reason,
    )
    expected = "quarantine" if quarantine else "active"
    if tank["status"] != expected:
        raise ConflictError(
            f"tank {tank['code']} is {tank['status']}; animals may only "
            f"enter a {expected} tank",
            code="tank_not_receiving",
        )
    residents = store.all(
        "SELECT DISTINCT species_code FROM specimens"
        " WHERE tank_code = ? AND status IN ('resident', 'quarantine')"
        " AND code != ?",
        (tank["code"], exclude_specimen or ""),
    )
    for resident in residents:
        other = str(resident["species_code"])
        if other == species["code"]:
            continue
        reason = species_mod.are_incompatible(store, str(species["code"]), other)
        if reason is not None:
            raise ConflictError(
                f"{species['code']} is incompatible with resident {other}"
                + (f" ({reason})" if reason else ""),
                code="incompatible_resident",
            )
    current_load = tanks_mod.resident_bioload_kg(store, str(tank["code"]))
    if exclude_specimen:
        own = store.one(
            "SELECT sp.quantity, s.bioload_kg FROM specimens sp"
            " JOIN species s ON s.code = sp.species_code WHERE sp.code = ?"
            " AND sp.tank_code = ?",
            (exclude_specimen, tank["code"]),
        )
        if own:
            current_load -= float(own["bioload_kg"]) * int(own["quantity"])
    added = float(species["bioload_kg"]) * quantity
    capacity = float(tank["bioload_capacity_kg"])
    if current_load + added > capacity:
        raise ConflictError(
            f"tank {tank['code']} bioload would reach "
            f"{current_load + added:.2f} kg over its {capacity:g} kg capacity",
            code="bioload_capacity",
        )
    if not quarantine:
        same_species = store.scalar(
            "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
            " WHERE tank_code = ? AND species_code = ? AND status = 'resident'"
            " AND code != ?",
            (tank["code"], species["code"], exclude_specimen or ""),
        )
        total = int(same_species or 0) + quantity
        if total < int(species["min_group_size"]):
            raise ConflictError(
                f"{species['code']} needs a group of at least "
                f"{species['min_group_size']} in one tank; this placement "
                f"makes {total}",
                code="min_group_size",
            )
    return overridden_cycle


def create_specimen(
    store: Store,
    actor: str,
    *,
    code: str,
    species_code: str,
    tank_code: str,
    quantity: int = 1,
    name: str = "",
    sex: str = "unknown",
    life_stage: str = "adult",
    acquired_on: str | None = None,
    source: str = "",
    notes: str = "",
    quarantine_days: int | None = None,
    cycle_override_by: str | None = None,
    cycle_override_reason: str = "",
) -> Row:
    """Register a specimen into a tank.

    New arrivals normally go to a quarantine tank: pass
    ``quarantine_days`` (or place into a quarantine-status tank, which
    defaults the observation period) and a quarantine case is opened.
    Direct placement into an active exhibit tank is for animals already
    cleared elsewhere, and is audited as such.
    """
    code = validate_code(code, "specimen code")
    quantity = validate_int(quantity, "quantity", minimum=1, maximum=100_000)
    name = optional_text(name, "name", max_len=120)
    sex = validate_choice(sex, SEXES, "sex")
    life_stage = validate_choice(life_stage, LIFE_STAGES, "life_stage")
    acquired = parse_date(acquired_on, "acquired_on") if acquired_on else today_iso()
    source = optional_text(source, "source", max_len=200)
    notes = optional_text(notes, "notes")
    if quarantine_days is not None:
        quarantine_days = validate_int(
            quarantine_days, "quarantine_days", minimum=1, maximum=365
        )
    with store.mutate(actor) as conn:
        species = species_mod.get_species(store, species_code)
        tank = tanks_mod.get_tank(store, tank_code)
        if conn.execute("SELECT 1 FROM specimens WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"specimen {code} already exists", code="duplicate")
        in_quarantine = tank["status"] == "quarantine" or quarantine_days is not None
        if quarantine_days is not None and tank["status"] != "quarantine":
            raise ConflictError(
                f"quarantine intake needs a quarantine-status tank; "
                f"{tank['code']} is {tank['status']}",
                code="tank_not_quarantine",
            )
        overridden_cycle = check_placement(
            store,
            species,
            tank,
            quantity,
            quarantine=in_quarantine,
            cycle_override_by=cycle_override_by,
            cycle_override_reason=cycle_override_reason,
        )
        status = "quarantine" if in_quarantine else "resident"
        stamp = now_iso()
        conn.execute(
            "INSERT INTO specimens (code, species_code, tank_code, name,"
            " quantity, sex, life_stage, status, acquired_on, source, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?)",
            (
                code,
                species["code"],
                tank["code"],
                name,
                quantity,
                sex,
                life_stage,
                status,
                acquired,
                source,
                notes,
                stamp,
                stamp,
            ),
        )
        if in_quarantine:
            days = quarantine_days or default_observation_days(species)
            conn.execute(
                "INSERT INTO quarantine_cases (specimen_code, tank_code,"
                " intake_on, observation_days, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'observing', ?, ?)",
                (code, tank["code"], acquired, days, stamp, stamp),
            )
            detail = (
                f"{quantity} x {species['code']} into quarantine "
                f"{tank['code']} for {days}d"
            )
        else:
            detail = f"{quantity} x {species['code']} direct into {tank['code']}"
        if overridden_cycle is not None:
            from reefly import cycling as cycling_mod

            cycling_mod.record_stocking_override(
                store,
                conn,
                overridden_cycle,
                actor=actor,
                override_by=cycle_override_by or "",
                override_reason=cycle_override_reason,
                specimen_code=code,
            )
        store.audit(conn, actor, "create", "specimen", code, detail)
    return get_specimen(store, code)


def default_observation_days(species: Row) -> int:
    """Threatened species get a longer default observation window."""
    if species["conservation_status"] in (
        "endangered",
        "critically-endangered",
        "extinct-in-wild",
    ):
        return 45
    return 30


def list_specimens(
    store: Store,
    *,
    tank_code: str | None = None,
    species_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if tank_code is not None:
        clauses.append("sp.tank_code = ?")
        params.append(validate_code(tank_code, "tank code"))
    if species_code is not None:
        clauses.append("sp.species_code = ?")
        params.append(validate_code(species_code, "species code"))
    if status is not None:
        clauses.append("sp.status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    sql = (
        "SELECT sp.*, s.common_name FROM specimens sp"
        " JOIN species s ON s.code = sp.species_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY sp.code"
    return store.all(sql, tuple(params))


def transfer_specimen(
    store: Store,
    actor: str,
    code: str,
    destination_tank_code: str,
    *,
    reason: str = "",
    cycle_override_by: str | None = None,
    cycle_override_reason: str = "",
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, code)
        if specimen["status"] == "quarantine":
            raise ConflictError(
                f"specimen {code} is in quarantine; release it through its"
                " quarantine case instead of transferring",
                code="specimen_in_quarantine",
            )
        if specimen["status"] != "resident":
            raise ConflictError(
                f"specimen {code} is {specimen['status']} and cannot move",
                code="specimen_not_live",
            )
        destination = tanks_mod.get_tank(store, destination_tank_code)
        if destination["code"] == specimen["tank_code"]:
            raise ConflictError(
                f"specimen {code} already lives in {destination['code']}",
                code="no_change",
            )
        # Biosecurity: a confirmed/contained outbreak restricts both
        # ends of a transfer until eradication.
        from reefly import biosecurity as biosecurity_mod

        biosecurity_mod.assert_transfer_allowed(
            store,
            str(specimen["tank_code"]) if specimen["tank_code"] else None,
            destination["code"],
        )
        species = species_mod.get_species(store, str(specimen["species_code"]))
        overridden_cycle = check_placement(
            store,
            species,
            destination,
            int(specimen["quantity"]),
            exclude_specimen=str(specimen["code"]),
            cycle_override_by=cycle_override_by,
            cycle_override_reason=cycle_override_reason,
        )
        conn.execute(
            "UPDATE specimens SET tank_code = ?, updated_at = ? WHERE code = ?",
            (destination["code"], now_iso(), specimen["code"]),
        )
        conn.execute(
            "INSERT INTO transfers (specimen_code, from_tank_code,"
            " to_tank_code, reason, actor, at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                specimen["tank_code"],
                destination["code"],
                reason,
                actor,
                now_iso(),
            ),
        )
        if overridden_cycle is not None:
            from reefly import cycling as cycling_mod

            cycling_mod.record_stocking_override(
                store,
                conn,
                overridden_cycle,
                actor=actor,
                override_by=cycle_override_by or "",
                override_reason=cycle_override_reason,
                specimen_code=str(specimen["code"]),
            )
        store.audit(
            conn,
            actor,
            "transfer",
            "specimen",
            str(specimen["code"]),
            f"{specimen['tank_code']} -> {destination['code']}"
            + (f": {reason}" if reason else ""),
        )
    return get_specimen(store, code)


def record_death(
    store: Store,
    actor: str,
    code: str,
    *,
    quantity: int = 1,
    died_on: str | None = None,
    cause: str = "",
    necropsy: str = "",
) -> Row:
    quantity = validate_int(quantity, "quantity", minimum=1)
    died = parse_date(died_on, "died_on") if died_on else today_iso()
    cause = optional_text(cause, "cause", max_len=300)
    necropsy = optional_text(necropsy, "necropsy")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, code)
        if specimen["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"specimen {code} is {specimen['status']}; no live animals"
                " to record",
                code="specimen_not_live",
            )
        if quantity > int(specimen["quantity"]):
            raise ConflictError(
                f"specimen {code} holds {specimen['quantity']} animal(s);"
                f" cannot record {quantity} deaths",
                code="quantity_exceeded",
            )
        remaining = int(specimen["quantity"]) - quantity
        conn.execute(
            "INSERT INTO mortality_records (specimen_code, quantity, died_on,"
            " cause, necropsy, actor, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (specimen["code"], quantity, died, cause, necropsy, actor, now_iso()),
        )
        if remaining == 0:
            conn.execute(
                "UPDATE specimens SET status = 'deceased', tank_code = NULL,"
                " updated_at = ? WHERE code = ?",
                (now_iso(), specimen["code"]),
            )
        else:
            conn.execute(
                "UPDATE specimens SET quantity = ?, updated_at = ?" " WHERE code = ?",
                (remaining, now_iso(), specimen["code"]),
            )
        store.audit(
            conn,
            actor,
            "death",
            "specimen",
            str(specimen["code"]),
            f"{quantity} died on {died}" + (f": {cause}" if cause else ""),
        )
    return get_specimen(store, code)


def specimen_history(store: Store, code: str) -> Row:
    specimen = get_specimen(store, code)
    specimen["transfers"] = store.all(
        "SELECT * FROM transfers WHERE specimen_code = ? ORDER BY id",
        (specimen["code"],),
    )
    specimen["mortality"] = store.all(
        "SELECT * FROM mortality_records WHERE specimen_code = ? ORDER BY id",
        (specimen["code"],),
    )
    specimen["quarantine_cases"] = store.all(
        "SELECT * FROM quarantine_cases WHERE specimen_code = ? ORDER BY id",
        (specimen["code"],),
    )
    return specimen
