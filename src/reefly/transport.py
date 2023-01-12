"""Animal transport: shipments, containers, packing and acclimation.

Collection management (``collection.py``) decides *whether* an animal
may leave or return; this module owns the physical journey once that
decision exists:

* A shipment moves whole specimen records outbound to another
  institution (loan, transfer, exchange, research) or brings
  transferred-out animals back into a quarantine tank. It may link to
  the approved deaccession that authorised the move, in which case
  departing and returning advance that deaccession in the same
  transaction, so paperwork and animals never disagree.
* Animals are packed into reusable containers. Packing is a checked
  act, not a note: the container must hold the animals by count and by
  the water volume their adult size demands, and the packing water
  must sit inside the species' temperature, pH and salinity bands
  with ammonia low and dissolved oxygen high enough for the trip.
* Sick animals do not travel. Quarantined specimens, animals whose
  latest health check is poor or critical, animals under active
  treatment, and animals in a biosecurity-restricted tank are all
  refused at manifest time and re-checked at departure.
* In transit, checkpoints log location and water temperature;
  a reading outside every passenger's band is flagged as an
  excursion. Shipments still travelling past their expected arrival
  surface as overdue.
* Returning animals acclimate before release: temperature and
  salinity equalisation readings must converge to within tolerance
  of the quarantine tank before the shipment completes and the
  animals enter quarantine like any other arrival.
"""

from __future__ import annotations

from datetime import date

from reefly import biosecurity
from reefly import specimens as specimens_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    parse_money_cents,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

CONTAINER_KINDS = ("bag", "box", "tank", "crate")
OXYGEN_SYSTEMS = ("none", "air", "oxygen")
CONTAINER_STATUSES = ("available", "in-use", "maintenance", "retired")
DIRECTIONS = ("outbound", "return")
PURPOSES = ("loan", "transfer", "exchange", "research", "rescue", "return")
SHIPMENT_STATUSES = (
    "planned",
    "packed",
    "in-transit",
    "arrived",
    "acclimating",
    "completed",
    "cancelled",
)
LIVE_SHIPMENT_STATUSES = ("planned", "packed", "in-transit", "arrived", "acclimating")
ARRIVAL_CONDITIONS = ("excellent", "good", "stressed", "injured", "deceased")

# Packing-water guard rails that apply whatever the species band says.
MAX_PACKING_AMMONIA_MG_L = 0.5
MIN_PACKING_OXYGEN_MG_L = 5.0
# Acclimation is complete once bag and tank nearly agree.
ACCLIMATION_TEMP_TOLERANCE_C = 0.5
ACCLIMATION_SALINITY_TOLERANCE_PPT = 1.0


def _date_or_today(value: str | None, field: str) -> str:
    return parse_date(value, field) if value else today_iso()


def _money(value: str | int | None, field: str) -> int:
    if value is None:
        return 0
    cents = parse_money_cents(value, field) if isinstance(value, str) else value
    return validate_int(cents, field, minimum=0)


def required_litres(species: Row, quantity: int) -> float:
    """Transport water an animal needs, scaled by adult size."""
    per_animal = max(3.0, float(species["adult_size_cm"]) * 0.5)
    return round(per_animal * quantity, 2)


# -- containers ------------------------------------------------------------------------


def create_container(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "box",
    volume_litres: float,
    max_animals: int = 1,
    oxygen_system: str = "air",
    insulated: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "container code")
    kind = validate_choice(kind, CONTAINER_KINDS, "kind")
    oxygen_system = validate_choice(oxygen_system, OXYGEN_SYSTEMS, "oxygen_system")
    volume = validate_float(volume_litres, "volume_litres", minimum=0.1)
    max_animals = validate_int(max_animals, "max_animals", minimum=1, maximum=1000)
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM transport_containers WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"container {code} already exists", code="container_exists"
            )
        conn.execute(
            "INSERT INTO transport_containers (code, name, kind,"
            " volume_litres, max_animals, oxygen_system, insulated,"
            " status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'available', ?, ?, ?)",
            (
                code,
                validate_text(name, "name"),
                kind,
                volume,
                max_animals,
                oxygen_system,
                1 if insulated else 0,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(conn, actor, "create", "transport_container", code, kind)
    return get_container(store, code)


def get_container(store: Store, code: str) -> Row:
    code = validate_code(code, "container code")
    row = store.one("SELECT * FROM transport_containers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"container {code} does not exist", code="container_not_found"
        )
    row = dict(row)
    row["live_animals"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(a.quantity), 0) FROM shipment_animals a"
            " JOIN transport_shipments s ON s.code = a.shipment_code"
            " WHERE a.container_code = ? AND s.status IN"
            " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
            (code,),
        )
        or 0
    )
    return row


def list_containers(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT code FROM transport_containers WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, CONTAINER_STATUSES, "status"))
    sql += " ORDER BY code"
    return [get_container(store, row["code"]) for row in store.all(sql, tuple(params))]


def set_container_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    container = get_container(store, code)
    status = validate_choice(status, CONTAINER_STATUSES, "status")
    if status == "in-use":
        raise ValidationError(
            "a container becomes in-use by packing animals into it",
            code="invalid_transition",
        )
    if container["status"] == "in-use" and container["live_animals"]:
        raise ConflictError(
            f"container {container['code']} is carrying"
            f" {container['live_animals']} animal(s) on a live shipment",
            code="container_in_use",
        )
    if container["status"] == "retired" and status != "retired":
        raise ConflictError(
            f"container {container['code']} is retired", code="container_retired"
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE transport_containers SET status = ?, updated_at = ?"
            " WHERE code = ?",
            (status, now_iso(), container["code"]),
        )
        store.audit(
            conn,
            actor,
            "container-status",
            "transport_container",
            str(container["code"]),
            f"{container['status']}->{status} {reason}".strip(),
        )
    return get_container(store, str(container["code"]))


# -- shipments -------------------------------------------------------------------------


def _check_institution(store: Store, code: str) -> Row:
    row = store.one("SELECT * FROM institutions WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"institution {code} does not exist", code="institution_not_found"
        )
    if row["status"] != "active":
        raise ConflictError(
            f"institution {code} is {row['status']}; animals do not"
            " travel to or from it",
            code="institution_not_active",
        )
    return row


def _check_permit(store: Store, code: str, *, valid_on: str) -> Row:
    row = store.one("SELECT * FROM permits WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"permit {code} does not exist", code="permit_not_found")
    if row["kind"] not in ("transport", "animal-collection"):
        raise ConflictError(
            f"permit {code} is a {row['kind']} permit; animal transport"
            " needs a transport or animal-collection permit",
            code="permit_wrong_kind",
        )
    if row["status"] != "active" or not (
        row["issued_on"] <= valid_on <= row["expires_on"]
    ):
        raise ConflictError(
            f"permit {code} is {row['status']} and runs"
            f" {row['issued_on']}..{row['expires_on']}, which does not"
            f" cover {valid_on}",
            code="permit_not_valid",
        )
    return row


def plan_shipment(
    store: Store,
    actor: str,
    *,
    code: str,
    direction: str,
    purpose: str,
    institution_code: str,
    departs_on: str,
    expected_arrival_on: str,
    permit_code: str | None = None,
    deaccession_code: str | None = None,
    destination_tank_code: str | None = None,
    carrier: str = "",
    transport_cost: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "shipment code")
    direction = validate_choice(direction, DIRECTIONS, "direction")
    purpose = validate_choice(purpose, PURPOSES, "purpose")
    if direction == "return" and purpose != "return":
        raise ValidationError(
            "a return shipment has purpose 'return'", code="invalid_purpose"
        )
    if direction == "outbound" and purpose == "return":
        raise ValidationError(
            "an outbound shipment cannot have purpose 'return'",
            code="invalid_purpose",
        )
    institution = _check_institution(
        store, validate_code(institution_code, "institution code")
    )
    departs = parse_date(departs_on, "departs_on")
    expected = parse_date(expected_arrival_on, "expected_arrival_on")
    if expected < departs:
        raise ValidationError(
            "expected arrival predates departure", code="invalid_range"
        )
    permit = None
    if permit_code:
        permit = _check_permit(
            store, validate_code(permit_code, "permit code"), valid_on=expected
        )
    deaccession = None
    if deaccession_code:
        deaccession = store.one(
            "SELECT * FROM deaccessions WHERE code = ?",
            (validate_code(deaccession_code, "deaccession code"),),
        )
        if deaccession is None:
            raise NotFoundError(
                f"deaccession {deaccession_code} does not exist",
                code="deaccession_not_found",
            )
        if deaccession["institution_code"] not in (None, institution["code"]):
            raise ConflictError(
                f"deaccession {deaccession['code']} is with"
                f" {deaccession['institution_code']}, not"
                f" {institution['code']}",
                code="deaccession_mismatch",
            )
        wanted = ("approved", "scheduled") if direction == "outbound" else ("departed",)
        if deaccession["status"] not in wanted:
            raise ConflictError(
                f"deaccession {deaccession['code']} is"
                f" {deaccession['status']}; a {direction} shipment needs"
                f" it {' or '.join(wanted)}",
                code="deaccession_not_ready",
            )
        if direction == "return" and deaccession["kind"] != "loan-out":
            raise ConflictError(
                "only a loan-out deaccession can come back",
                code="deaccession_mismatch",
            )
    destination = None
    if direction == "return":
        if not destination_tank_code:
            raise ValidationError(
                "returning animals need a destination quarantine tank",
                code="destination_required",
            )
        destination = tanks_mod.get_tank(store, destination_tank_code)
        if destination["status"] != "quarantine":
            raise ConflictError(
                f"returning animals go to a quarantine tank;"
                f" {destination['code']} is {destination['status']}",
                code="tank_not_quarantine",
            )
    elif destination_tank_code:
        raise ValidationError(
            "an outbound shipment has no destination tank here",
            code="invalid_destination",
        )
    cost_cents = _money(transport_cost, "transport_cost")
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM transport_shipments WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"shipment {code} already exists", code="shipment_exists"
            )
        conn.execute(
            "INSERT INTO transport_shipments (code, direction, purpose,"
            " institution_code, permit_code, deaccession_code,"
            " destination_tank_code, status, carrier, departs_on,"
            " expected_arrival_on, transport_cost_cents, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " 'planned', ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                direction,
                purpose,
                institution["code"],
                permit["code"] if permit else None,
                deaccession["code"] if deaccession else None,
                destination["code"] if destination else None,
                optional_text(carrier, "carrier", max_len=120),
                departs,
                expected,
                cost_cents,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "plan",
            "transport_shipment",
            code,
            f"{direction} {purpose} {institution['code']}" f" {departs}..{expected}",
        )
    return get_shipment(store, code)


def _shipment_extras(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    animals = store.all(
        "SELECT a.*, sp.species_code FROM shipment_animals a"
        " JOIN specimens sp ON sp.code = a.specimen_code"
        " WHERE a.shipment_code = ? ORDER BY a.specimen_code",
        (row["code"],),
    )
    row["animals"] = animals
    row["animal_count"] = sum(int(a["quantity"]) for a in animals)
    row["packed_count"] = sum(int(a["quantity"]) for a in animals if a["packed_on"])
    row["checkpoint_count"] = store.scalar(
        "SELECT COUNT(*) FROM transport_checkpoints WHERE shipment_code = ?",
        (row["code"],),
    )
    row["excursion_count"] = store.scalar(
        "SELECT COUNT(*) FROM transport_checkpoints"
        " WHERE shipment_code = ? AND excursion = 1",
        (row["code"],),
    )
    reference = as_of or today_iso()
    row["overdue"] = bool(
        row["status"] in ("packed", "in-transit")
        and reference > row["expected_arrival_on"]
    )
    row["days_overdue"] = (
        (
            date.fromisoformat(reference)
            - date.fromisoformat(row["expected_arrival_on"])
        ).days
        if row["overdue"]
        else 0
    )
    return row


def get_shipment(store: Store, code: str, *, as_of: str | None = None) -> Row:
    code = validate_code(code, "shipment code")
    row = store.one("SELECT * FROM transport_shipments WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"shipment {code} does not exist", code="shipment_not_found"
        )
    return _shipment_extras(store, row, as_of=as_of)


def list_shipments(
    store: Store,
    *,
    status: str | None = None,
    direction: str | None = None,
    institution_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM transport_shipments WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, SHIPMENT_STATUSES, "status"))
    if direction:
        sql += " AND direction = ?"
        params.append(validate_choice(direction, DIRECTIONS, "direction"))
    if institution_code:
        sql += " AND institution_code = ?"
        params.append(validate_code(institution_code, "institution code"))
    sql += " ORDER BY departs_on DESC, code"
    return [
        _shipment_extras(store, row, as_of=as_of)
        for row in store.all(sql, tuple(params))
    ]


# -- manifest and packing --------------------------------------------------------------


def _check_travel_fit(store: Store, shipment: Row, specimen: Row) -> None:
    """Refuse animals that must not travel, in either direction."""
    if shipment["direction"] == "outbound":
        if specimen["status"] == "quarantine":
            raise ConflictError(
                f"specimen {specimen['code']} is in quarantine and" " cannot travel",
                code="specimen_in_quarantine",
            )
        if specimen["status"] != "resident":
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " only a resident animal can ship outbound",
                code="specimen_not_live",
            )
        restrictions = biosecurity.tank_restrictions(store, str(specimen["tank_code"]))
        if restrictions:
            codes = ", ".join(str(r["code"]) for r in restrictions)
            raise ConflictError(
                f"tank {specimen['tank_code']} is biosecurity-restricted"
                f" by {codes}; its animals stay put",
                code="tank_restricted",
            )
    else:
        if specimen["status"] != "transferred-out":
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " only a transferred-out animal can ship back",
                code="specimen_not_away",
            )
    latest = store.one(
        "SELECT condition, checked_on FROM health_checks"
        " WHERE specimen_code = ? ORDER BY checked_on DESC, id DESC"
        " LIMIT 1",
        (specimen["code"],),
    )
    if latest and latest["condition"] in ("poor", "critical"):
        raise ConflictError(
            f"specimen {specimen['code']} was {latest['condition']} at"
            f" its {latest['checked_on']} health check; it does not travel",
            code="specimen_unfit",
        )
    active = store.scalar(
        "SELECT COUNT(*) FROM treatment_courses WHERE specimen_code = ?"
        " AND status = 'active'",
        (specimen["code"],),
    )
    if active:
        raise ConflictError(
            f"specimen {specimen['code']} has {active} active treatment"
            " course(s); finish treatment before travel",
            code="under_treatment",
        )


def add_animal(store: Store, actor: str, shipment_code: str, specimen_code: str) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "planned":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " the manifest is closed",
            code="manifest_closed",
        )
    specimen = specimens_mod.get_specimen(store, specimen_code)
    _check_travel_fit(store, shipment, specimen)
    if shipment["deaccession_code"]:
        deaccession = store.one(
            "SELECT specimen_code, quantity FROM deaccessions WHERE code = ?",
            (shipment["deaccession_code"],),
        )
        if deaccession and deaccession["specimen_code"] != specimen["code"]:
            raise ConflictError(
                f"shipment {shipment['code']} is linked to deaccession"
                f" {shipment['deaccession_code']} for"
                f" {deaccession['specimen_code']}, not {specimen['code']}",
                code="deaccession_mismatch",
            )
    now = now_iso()
    with store.mutate(actor) as conn:
        duplicate = conn.execute(
            "SELECT 1 FROM shipment_animals WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"specimen {specimen['code']} is already on shipment"
                f" {shipment['code']}",
                code="duplicate_animal",
            )
        elsewhere = conn.execute(
            "SELECT a.shipment_code FROM shipment_animals a"
            " JOIN transport_shipments s ON s.code = a.shipment_code"
            " WHERE a.specimen_code = ? AND s.status IN"
            " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
            (specimen["code"],),
        ).fetchone()
        if elsewhere:
            raise ConflictError(
                f"specimen {specimen['code']} is already travelling on"
                f" shipment {elsewhere[0]}",
                code="already_shipping",
            )
        conn.execute(
            "INSERT INTO shipment_animals (shipment_code, specimen_code,"
            " quantity, created_at) VALUES (?, ?, ?, ?)",
            (shipment["code"], specimen["code"], specimen["quantity"], now),
        )
        store.audit(
            conn,
            actor,
            "manifest",
            "transport_shipment",
            str(shipment["code"]),
            f"added {specimen['quantity']} x {specimen['code']}",
        )
    return get_shipment(store, str(shipment["code"]))


def remove_animal(
    store: Store, actor: str, shipment_code: str, specimen_code: str
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "planned":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " the manifest is closed",
            code="manifest_closed",
        )
    specimen = specimens_mod.get_specimen(store, specimen_code)
    with store.mutate(actor) as conn:
        row = conn.execute(
            "SELECT container_code, packed_on FROM shipment_animals"
            " WHERE shipment_code = ? AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"specimen {specimen['code']} is not on shipment"
                f" {shipment['code']}",
                code="animal_not_on_shipment",
            )
        conn.execute(
            "DELETE FROM shipment_animals WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        )
        if row[0]:
            _release_container(conn, str(row[0]))
        store.audit(
            conn,
            actor,
            "manifest",
            "transport_shipment",
            str(shipment["code"]),
            f"removed {specimen['code']}",
        )
    return get_shipment(store, str(shipment["code"]))


def _release_container(conn: object, container_code: str) -> None:
    """Free a container once no live shipment animal sits in it."""
    remaining = conn.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM shipment_animals a"
        " JOIN transport_shipments s ON s.code = a.shipment_code"
        " WHERE a.container_code = ? AND s.status IN"
        " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
        (container_code,),
    ).fetchone()[0]
    if not remaining:
        conn.execute(  # type: ignore[attr-defined]
            "UPDATE transport_containers SET status = 'available',"
            " updated_at = ? WHERE code = ? AND status = 'in-use'",
            (now_iso(), container_code),
        )


def pack_animal(
    store: Store,
    actor: str,
    shipment_code: str,
    specimen_code: str,
    *,
    container_code: str,
    temperature_c: float,
    ph: float,
    salinity_ppt: float,
    ammonia_mg_l: float = 0.0,
    dissolved_oxygen_mg_l: float = 7.0,
    packed_on: str | None = None,
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] not in ("planned", "packed"):
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " packing is closed",
            code="packing_closed",
        )
    specimen = specimens_mod.get_specimen(store, specimen_code)
    container = get_container(store, container_code)
    if container["status"] in ("maintenance", "retired"):
        raise ConflictError(
            f"container {container['code']} is {container['status']}",
            code="container_unavailable",
        )
    species = store.one(
        "SELECT * FROM species WHERE code = ?", (specimen["species_code"],)
    )
    if species is None:  # pragma: no cover - FK guarantees the species
        raise NotFoundError("species missing", code="species_not_found")
    temperature = validate_float(temperature_c, "temperature_c", minimum=-5, maximum=45)
    ph_value = validate_float(ph, "ph", minimum=0, maximum=14)
    salinity = validate_float(salinity_ppt, "salinity_ppt", minimum=0, maximum=60)
    ammonia = validate_float(ammonia_mg_l, "ammonia_mg_l", minimum=0)
    oxygen = validate_float(dissolved_oxygen_mg_l, "dissolved_oxygen_mg_l", minimum=0)
    problems: list[str] = []
    if not species["temp_min_c"] <= temperature <= species["temp_max_c"]:
        problems.append(
            f"temperature {temperature:g}C outside {species['code']} band"
            f" {species['temp_min_c']:g}..{species['temp_max_c']:g}C"
        )
    if not species["ph_min"] <= ph_value <= species["ph_max"]:
        problems.append(
            f"pH {ph_value:g} outside {species['code']} band"
            f" {species['ph_min']:g}..{species['ph_max']:g}"
        )
    if not species["salinity_min_ppt"] <= salinity <= species["salinity_max_ppt"]:
        problems.append(
            f"salinity {salinity:g}ppt outside {species['code']} band"
            f" {species['salinity_min_ppt']:g}.."
            f"{species['salinity_max_ppt']:g}ppt"
        )
    if ammonia > MAX_PACKING_AMMONIA_MG_L:
        problems.append(
            f"ammonia {ammonia:g} mg/L over the"
            f" {MAX_PACKING_AMMONIA_MG_L:g} mg/L packing ceiling"
        )
    if oxygen < MIN_PACKING_OXYGEN_MG_L:
        problems.append(
            f"dissolved oxygen {oxygen:g} mg/L under the"
            f" {MIN_PACKING_OXYGEN_MG_L:g} mg/L packing floor"
        )
    if problems:
        raise ConflictError(
            "packing water unfit: " + "; ".join(problems), code="packing_water"
        )
    packed = _date_or_today(packed_on, "packed_on")
    with store.mutate(actor) as conn:
        animal = conn.execute(
            "SELECT quantity, packed_on FROM shipment_animals"
            " WHERE shipment_code = ? AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        ).fetchone()
        if animal is None:
            raise NotFoundError(
                f"specimen {specimen['code']} is not on shipment"
                f" {shipment['code']}",
                code="animal_not_on_shipment",
            )
        if animal[1]:
            raise ConflictError(
                f"specimen {specimen['code']} is already packed",
                code="already_packed",
            )
        occupants = conn.execute(
            "SELECT a.specimen_code, a.quantity, sp.species_code"
            " FROM shipment_animals a"
            " JOIN specimens sp ON sp.code = a.specimen_code"
            " JOIN transport_shipments s ON s.code = a.shipment_code"
            " WHERE a.container_code = ? AND s.status IN"
            " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
            (container["code"],),
        ).fetchall()
        other_shipments = conn.execute(
            "SELECT COUNT(*) FROM shipment_animals a"
            " JOIN transport_shipments s ON s.code = a.shipment_code"
            " WHERE a.container_code = ? AND a.shipment_code != ?"
            " AND s.status IN"
            " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
            (container["code"], shipment["code"]),
        ).fetchone()[0]
        if other_shipments:
            raise ConflictError(
                f"container {container['code']} is already loaded for"
                " another shipment",
                code="container_in_use",
            )
        head_count = sum(int(o[1]) for o in occupants) + int(animal[0])
        if head_count > int(container["max_animals"]):
            raise ConflictError(
                f"container {container['code']} holds"
                f" {container['max_animals']} animal(s); packing"
                f" {specimen['code']} makes {head_count}",
                code="container_capacity",
            )
        litres = required_litres(species, int(animal[0]))
        for occupant in occupants:
            other_species = store.one(
                "SELECT * FROM species WHERE code = ?", (occupant[2],)
            )
            if other_species:
                litres += required_litres(other_species, int(occupant[1]))
        if litres > float(container["volume_litres"]):
            raise ConflictError(
                f"animals need {litres:g}L of transport water;"
                f" container {container['code']} holds"
                f" {container['volume_litres']:g}L",
                code="container_volume",
            )
        conn.execute(
            "UPDATE shipment_animals SET container_code = ?,"
            " packed_on = ?, pack_temperature_c = ?, pack_ph = ?,"
            " pack_salinity_ppt = ?, pack_ammonia_mg_l = ?,"
            " pack_oxygen_mg_l = ? WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (
                container["code"],
                packed,
                temperature,
                ph_value,
                salinity,
                ammonia,
                oxygen,
                shipment["code"],
                specimen["code"],
            ),
        )
        conn.execute(
            "UPDATE transport_containers SET status = 'in-use',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), container["code"]),
        )
        store.audit(
            conn,
            actor,
            "pack",
            "transport_shipment",
            str(shipment["code"]),
            f"{specimen['code']} into {container['code']}"
            f" at {temperature:g}C pH {ph_value:g}",
        )
    return get_shipment(store, str(shipment["code"]))


# -- journey ---------------------------------------------------------------------------


def _transition(
    store: Store,
    actor: str,
    shipment: Row,
    *,
    allowed: tuple[str, ...],
    target: str,
    on: str,
    detail: str,
    extra_sql: str = "",
    extra_params: tuple[object, ...] = (),
) -> None:
    if shipment["status"] not in allowed:
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            f" it cannot become {target}",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            # extra_sql is an internal constant fragment, never user input.
            "UPDATE transport_shipments SET status = ?, updated_at = ?"  # noqa: S608
            + extra_sql
            + " WHERE code = ?",
            (target, now_iso(), *extra_params, shipment["code"]),
        )
        store.audit(
            conn,
            actor,
            "shipment-status",
            "transport_shipment",
            str(shipment["code"]),
            f"{shipment['status']}->{target} on {on}: {detail}".strip(),
        )


def mark_packed(store: Store, actor: str, shipment_code: str) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "planned":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']}",
            code="invalid_transition",
        )
    if not shipment["animals"]:
        raise ConflictError(
            f"shipment {shipment['code']} has no animals on its manifest",
            code="manifest_empty",
        )
    unpacked = [a["specimen_code"] for a in shipment["animals"] if not a["packed_on"]]
    if unpacked:
        raise ConflictError(
            "unpacked animals remain: " + ", ".join(unpacked),
            code="not_all_packed",
        )
    _transition(
        store,
        actor,
        shipment,
        allowed=("planned",),
        target="packed",
        on=today_iso(),
        detail=f"{shipment['animal_count']} animal(s) packed",
    )
    return get_shipment(store, str(shipment["code"]))


def depart(
    store: Store, actor: str, shipment_code: str, *, on: str | None = None
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "packed":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " only a packed shipment departs",
            code="invalid_transition",
        )
    departed = _date_or_today(on, "on")
    if departed < shipment["departs_on"]:
        raise ValidationError(
            f"shipment {shipment['code']} is scheduled to depart"
            f" {shipment['departs_on']}, not {departed}",
            code="invalid_range",
        )
    _check_institution(store, str(shipment["institution_code"]))
    if shipment["permit_code"]:
        _check_permit(store, str(shipment["permit_code"]), valid_on=departed)
    for animal in shipment["animals"]:
        specimen = specimens_mod.get_specimen(store, str(animal["specimen_code"]))
        _check_travel_fit(store, shipment, specimen)
    stamp = now_iso()
    with store.mutate(actor) as conn:
        if shipment["direction"] == "outbound":
            for animal in shipment["animals"]:
                specimen = specimens_mod.get_specimen(
                    store, str(animal["specimen_code"])
                )
                conn.execute(
                    "UPDATE specimens SET status = 'transferred-out',"
                    " tank_code = NULL, updated_at = ? WHERE code = ?",
                    (stamp, specimen["code"]),
                )
                conn.execute(
                    "INSERT INTO transfers (specimen_code, from_tank_code,"
                    " to_tank_code, reason, actor, at)"
                    " VALUES (?, ?, NULL, ?, ?, ?)",
                    (
                        specimen["code"],
                        specimen["tank_code"],
                        f"{shipment['purpose']} shipment {shipment['code']}"
                        f" to {shipment['institution_code']}",
                        actor,
                        stamp,
                    ),
                )
            if shipment["deaccession_code"]:
                deaccession = store.one(
                    "SELECT kind FROM deaccessions WHERE code = ?",
                    (shipment["deaccession_code"],),
                )
                target = (
                    "departed"
                    if deaccession and deaccession["kind"] == "loan-out"
                    else "completed"
                )
                conn.execute(
                    "UPDATE deaccessions SET status = ?, departed_on = ?,"
                    " updated_at = ? WHERE code = ?",
                    (target, departed, stamp, shipment["deaccession_code"]),
                )
        conn.execute(
            "UPDATE transport_shipments SET status = 'in-transit',"
            " departed_on = ?, updated_at = ? WHERE code = ?",
            (departed, stamp, shipment["code"]),
        )
        store.audit(
            conn,
            actor,
            "depart",
            "transport_shipment",
            str(shipment["code"]),
            f"{shipment['animal_count']} animal(s) departed {departed}",
        )
    return get_shipment(store, str(shipment["code"]))


def record_checkpoint(
    store: Store,
    actor: str,
    shipment_code: str,
    *,
    location: str,
    temperature_c: float,
    oxygen_ok: bool = True,
    on: str | None = None,
    notes: str = "",
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "in-transit":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " checkpoints belong to the journey",
            code="not_in_transit",
        )
    temperature = validate_float(temperature_c, "temperature_c", minimum=-5, maximum=45)
    recorded = _date_or_today(on, "on")
    if shipment["departed_on"] and recorded < shipment["departed_on"]:
        raise ValidationError("checkpoint predates departure", code="invalid_range")
    bands = store.all(
        "SELECT DISTINCT s.code, s.temp_min_c, s.temp_max_c"
        " FROM shipment_animals a"
        " JOIN specimens sp ON sp.code = a.specimen_code"
        " JOIN species s ON s.code = sp.species_code"
        " WHERE a.shipment_code = ?",
        (shipment["code"],),
    )
    excursion = (
        any(
            not band["temp_min_c"] <= temperature <= band["temp_max_c"]
            for band in bands
        )
        or not oxygen_ok
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        cur = conn.execute(
            "INSERT INTO transport_checkpoints (shipment_code,"
            " recorded_on, location, temperature_c, oxygen_ok, excursion,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                shipment["code"],
                recorded,
                validate_text(location, "location", max_len=200),
                temperature,
                1 if oxygen_ok else 0,
                1 if excursion else 0,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        checkpoint_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "checkpoint",
            "transport_shipment",
            str(shipment["code"]),
            f"{location} {temperature:g}C" + (" EXCURSION" if excursion else ""),
        )
    row = store.one(
        "SELECT * FROM transport_checkpoints WHERE id = ?", (checkpoint_id,)
    )
    return row or {}


def list_checkpoints(store: Store, shipment_code: str) -> list[Row]:
    shipment = get_shipment(store, shipment_code)
    return store.all(
        "SELECT * FROM transport_checkpoints WHERE shipment_code = ?"
        " ORDER BY recorded_on, id",
        (shipment["code"],),
    )


def arrive(
    store: Store, actor: str, shipment_code: str, *, on: str | None = None
) -> Row:
    shipment = get_shipment(store, shipment_code)
    arrived = _date_or_today(on, "on")
    if shipment["departed_on"] and arrived < shipment["departed_on"]:
        raise ValidationError("arrival predates departure", code="invalid_range")
    target = "acclimating" if shipment["direction"] == "return" else "arrived"
    _transition(
        store,
        actor,
        shipment,
        allowed=("in-transit",),
        target=target,
        on=arrived,
        detail=f"arrived {arrived}",
        extra_sql=", arrived_on = ?",
        extra_params=(arrived,),
    )
    return get_shipment(store, str(shipment["code"]))


def record_arrival_condition(
    store: Store,
    actor: str,
    shipment_code: str,
    specimen_code: str,
    *,
    condition: str,
    notes: str = "",
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] not in ("arrived", "acclimating"):
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " arrival conditions come after arrival",
            code="not_arrived",
        )
    condition = validate_choice(condition, ARRIVAL_CONDITIONS, "condition")
    specimen = specimens_mod.get_specimen(store, specimen_code)
    with store.mutate(actor) as conn:
        animal = conn.execute(
            "SELECT quantity FROM shipment_animals WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        ).fetchone()
        if animal is None:
            raise NotFoundError(
                f"specimen {specimen['code']} is not on shipment"
                f" {shipment['code']}",
                code="animal_not_on_shipment",
            )
        conn.execute(
            "UPDATE shipment_animals SET arrival_condition = ?,"
            " arrival_notes = ? WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (
                condition,
                optional_text(notes, "notes"),
                shipment["code"],
                specimen["code"],
            ),
        )
        store.audit(
            conn,
            actor,
            "arrival-condition",
            "transport_shipment",
            str(shipment["code"]),
            f"{specimen['code']} arrived {condition}",
        )
    return get_shipment(store, str(shipment["code"]))


# -- acclimation and completion --------------------------------------------------------


def record_acclimation(
    store: Store,
    actor: str,
    shipment_code: str,
    specimen_code: str,
    *,
    bag_temperature_c: float,
    tank_temperature_c: float,
    bag_salinity_ppt: float,
    tank_salinity_ppt: float,
    minutes: int = 0,
    on: str | None = None,
    notes: str = "",
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if shipment["status"] != "acclimating":
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " acclimation happens after a return arrival",
            code="not_acclimating",
        )
    specimen = specimens_mod.get_specimen(store, specimen_code)
    bag_temp = validate_float(
        bag_temperature_c, "bag_temperature_c", minimum=-5, maximum=45
    )
    tank_temp = validate_float(
        tank_temperature_c, "tank_temperature_c", minimum=-5, maximum=45
    )
    bag_sal = validate_float(
        bag_salinity_ppt, "bag_salinity_ppt", minimum=0, maximum=60
    )
    tank_sal = validate_float(
        tank_salinity_ppt, "tank_salinity_ppt", minimum=0, maximum=60
    )
    minutes = validate_int(minutes, "minutes", minimum=0, maximum=100_000)
    recorded = _date_or_today(on, "on")
    temp_delta = round(abs(bag_temp - tank_temp), 2)
    sal_delta = round(abs(bag_sal - tank_sal), 2)
    within = (
        temp_delta <= ACCLIMATION_TEMP_TOLERANCE_C
        and sal_delta <= ACCLIMATION_SALINITY_TOLERANCE_PPT
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        animal = conn.execute(
            "SELECT 1 FROM shipment_animals WHERE shipment_code = ?"
            " AND specimen_code = ?",
            (shipment["code"], specimen["code"]),
        ).fetchone()
        if animal is None:
            raise NotFoundError(
                f"specimen {specimen['code']} is not on shipment"
                f" {shipment['code']}",
                code="animal_not_on_shipment",
            )
        cur = conn.execute(
            "INSERT INTO acclimation_steps (shipment_code, specimen_code,"
            " recorded_on, bag_temperature_c, tank_temperature_c,"
            " bag_salinity_ppt, tank_salinity_ppt, minutes, within_tolerance,"
            " recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                shipment["code"],
                specimen["code"],
                recorded,
                bag_temp,
                tank_temp,
                bag_sal,
                tank_sal,
                minutes,
                1 if within else 0,
                actor,
                optional_text(notes, "notes"),
                now,
            ),
        )
        step_id = int(cur.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "acclimation",
            "transport_shipment",
            str(shipment["code"]),
            f"{specimen['code']} dT {temp_delta:g}C dS {sal_delta:g}ppt"
            + (" within tolerance" if within else ""),
        )
    row = store.one("SELECT * FROM acclimation_steps WHERE id = ?", (step_id,)) or {}
    row["temperature_delta_c"] = temp_delta
    row["salinity_delta_ppt"] = sal_delta
    return row


def list_acclimation(store: Store, shipment_code: str) -> list[Row]:
    shipment = get_shipment(store, shipment_code)
    return store.all(
        "SELECT * FROM acclimation_steps WHERE shipment_code = ?"
        " ORDER BY recorded_on, id",
        (shipment["code"],),
    )


def complete(
    store: Store,
    actor: str,
    shipment_code: str,
    *,
    on: str | None = None,
    quarantine_days: int | None = None,
) -> Row:
    shipment = get_shipment(store, shipment_code)
    completed = _date_or_today(on, "on")
    if quarantine_days is not None:
        quarantine_days = validate_int(
            quarantine_days, "quarantine_days", minimum=1, maximum=365
        )
    missing_condition = [
        a["specimen_code"] for a in shipment["animals"] if not a["arrival_condition"]
    ]
    if shipment["direction"] == "outbound":
        if shipment["status"] != "arrived":
            raise ConflictError(
                f"shipment {shipment['code']} is {shipment['status']};"
                " only an arrived shipment completes",
                code="invalid_transition",
            )
        if missing_condition:
            raise ConflictError(
                "arrival condition missing for: " + ", ".join(missing_condition),
                code="arrival_condition_required",
            )
    else:
        if shipment["status"] != "acclimating":
            raise ConflictError(
                f"shipment {shipment['code']} is {shipment['status']};"
                " only an acclimating return completes",
                code="invalid_transition",
            )
        if missing_condition:
            raise ConflictError(
                "arrival condition missing for: " + ", ".join(missing_condition),
                code="arrival_condition_required",
            )
        for animal in shipment["animals"]:
            if animal["arrival_condition"] == "deceased":
                continue
            latest = store.one(
                "SELECT within_tolerance FROM acclimation_steps"
                " WHERE shipment_code = ? AND specimen_code = ?"
                " ORDER BY recorded_on DESC, id DESC LIMIT 1",
                (shipment["code"], animal["specimen_code"]),
            )
            if latest is None:
                raise ConflictError(
                    f"specimen {animal['specimen_code']} has no"
                    " acclimation readings; equalise before release",
                    code="acclimation_required",
                )
            if not latest["within_tolerance"]:
                raise ConflictError(
                    f"specimen {animal['specimen_code']} is not yet"
                    " within acclimation tolerance"
                    f" ({ACCLIMATION_TEMP_TOLERANCE_C:g}C /"
                    f" {ACCLIMATION_SALINITY_TOLERANCE_PPT:g}ppt)",
                    code="acclimation_incomplete",
                )
    stamp = now_iso()
    with store.mutate(actor) as conn:
        for animal in shipment["animals"]:
            specimen = specimens_mod.get_specimen(store, str(animal["specimen_code"]))
            if animal["arrival_condition"] == "deceased":
                conn.execute(
                    "INSERT INTO mortality_records (specimen_code,"
                    " quantity, died_on, cause, necropsy, actor, at)"
                    " VALUES (?, ?, ?, ?, '', ?, ?)",
                    (
                        specimen["code"],
                        animal["quantity"],
                        completed,
                        f"died in transit on shipment {shipment['code']}",
                        actor,
                        stamp,
                    ),
                )
                conn.execute(
                    "UPDATE specimens SET status = 'deceased',"
                    " tank_code = NULL, updated_at = ? WHERE code = ?",
                    (stamp, specimen["code"]),
                )
            elif shipment["direction"] == "return":
                species = store.one(
                    "SELECT * FROM species WHERE code = ?",
                    (specimen["species_code"],),
                )
                tank = tanks_mod.get_tank(store, str(shipment["destination_tank_code"]))
                if species is not None:
                    specimens_mod.check_placement(
                        store,
                        species,
                        tank,
                        int(animal["quantity"]),
                        quarantine=True,
                    )
                days = quarantine_days or (
                    specimens_mod.default_observation_days(species)
                    if species is not None
                    else 30
                )
                conn.execute(
                    "UPDATE specimens SET status = 'quarantine',"
                    " tank_code = ?, updated_at = ? WHERE code = ?",
                    (tank["code"], stamp, specimen["code"]),
                )
                conn.execute(
                    "INSERT INTO quarantine_cases (specimen_code,"
                    " tank_code, intake_on, observation_days, status,"
                    " created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, 'observing', ?, ?)",
                    (specimen["code"], tank["code"], completed, days, stamp, stamp),
                )
                conn.execute(
                    "INSERT INTO transfers (specimen_code, from_tank_code,"
                    " to_tank_code, reason, actor, at)"
                    " VALUES (?, NULL, ?, ?, ?, ?)",
                    (
                        specimen["code"],
                        tank["code"],
                        f"return shipment {shipment['code']} from"
                        f" {shipment['institution_code']}",
                        actor,
                        stamp,
                    ),
                )
            if animal["container_code"]:
                _release_container_after(
                    conn, str(animal["container_code"]), str(shipment["code"])
                )
        if shipment["direction"] == "return" and shipment["deaccession_code"]:
            conn.execute(
                "UPDATE deaccessions SET status = 'returned',"
                " returned_on = ?, updated_at = ? WHERE code = ?",
                (completed, stamp, shipment["deaccession_code"]),
            )
        conn.execute(
            "UPDATE transport_shipments SET status = 'completed',"
            " completed_on = ?, updated_at = ? WHERE code = ?",
            (completed, stamp, shipment["code"]),
        )
        store.audit(
            conn,
            actor,
            "complete",
            "transport_shipment",
            str(shipment["code"]),
            f"{shipment['direction']} completed {completed}",
        )
    return get_shipment(store, str(shipment["code"]))


def _release_container_after(
    conn: object, container_code: str, shipment_code: str
) -> None:
    """Free a container when its shipment completes (status not yet flipped)."""
    remaining = conn.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM shipment_animals a"
        " JOIN transport_shipments s ON s.code = a.shipment_code"
        " WHERE a.container_code = ? AND s.code != ? AND s.status IN"
        " ('planned', 'packed', 'in-transit', 'arrived', 'acclimating')",
        (container_code, shipment_code),
    ).fetchone()[0]
    if not remaining:
        conn.execute(  # type: ignore[attr-defined]
            "UPDATE transport_containers SET status = 'available',"
            " updated_at = ? WHERE code = ? AND status = 'in-use'",
            (now_iso(), container_code),
        )


def cancel(
    store: Store, actor: str, shipment_code: str, *, reason: str, on: str | None = None
) -> Row:
    shipment = get_shipment(store, shipment_code)
    if not reason.strip():
        raise ValidationError(
            "cancelling a shipment needs a reason", code="reason_required"
        )
    if shipment["status"] not in ("planned", "packed"):
        raise ConflictError(
            f"shipment {shipment['code']} is {shipment['status']};"
            " animals already travelling cannot be cancelled",
            code="invalid_transition",
        )
    cancelled = _date_or_today(on, "on")
    with store.mutate(actor) as conn:
        for animal in shipment["animals"]:
            if animal["container_code"]:
                _release_container_after(
                    conn, str(animal["container_code"]), str(shipment["code"])
                )
        conn.execute(
            "UPDATE transport_shipments SET status = 'cancelled',"
            " completed_on = ?, updated_at = ? WHERE code = ?",
            (cancelled, now_iso(), shipment["code"]),
        )
        store.audit(
            conn,
            actor,
            "cancel",
            "transport_shipment",
            str(shipment["code"]),
            reason.strip(),
        )
    return get_shipment(store, str(shipment["code"]))


# -- report ----------------------------------------------------------------------------


def transport_report(store: Store, *, as_of: str | None = None) -> Row:
    as_of = _date_or_today(as_of, "as_of")
    shipments = list_shipments(store, as_of=as_of)
    live = [s for s in shipments if s["status"] in LIVE_SHIPMENT_STATUSES]
    overdue = [s for s in shipments if s["overdue"]]
    conditions: dict[str, int] = {}
    for row in store.all(
        "SELECT arrival_condition, COUNT(*) AS n FROM shipment_animals"
        " WHERE arrival_condition IS NOT NULL GROUP BY arrival_condition"
    ):
        conditions[str(row["arrival_condition"])] = int(row["n"])
    return {
        "as_of": as_of,
        "shipments_by_status": {
            status: sum(1 for s in shipments if s["status"] == status)
            for status in SHIPMENT_STATUSES
            if any(s["status"] == status for s in shipments)
        },
        "live_shipments": live,
        "overdue_shipments": overdue,
        "animals_in_transit": sum(
            s["animal_count"] for s in shipments if s["status"] == "in-transit"
        ),
        "containers_available": store.scalar(
            "SELECT COUNT(*) FROM transport_containers" " WHERE status = 'available'"
        ),
        "containers_in_use": store.scalar(
            "SELECT COUNT(*) FROM transport_containers WHERE status = 'in-use'"
        ),
        "checkpoint_excursions": store.scalar(
            "SELECT COUNT(*) FROM transport_checkpoints WHERE excursion = 1"
        ),
        "arrival_conditions": conditions,
        "transport_cost_cents": int(
            store.scalar(
                "SELECT COALESCE(SUM(transport_cost_cents), 0)"
                " FROM transport_shipments WHERE status != 'cancelled'"
            )
            or 0
        ),
    }
