"""Species profiles: water-parameter ranges, diet, temperament.

A profile is the husbandry contract for a species. Tank placement and
water-test alerting both compare against these ranges, so they are
validated hard at creation: salinity class must agree with the salinity
range, pH must be physical, and temperature rails catch typos.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError
from reefly.store import Row, Store
from reefly.tanks import SALINITY_CLASSES
from reefly.values import (
    now_iso,
    optional_text,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_range,
    validate_text,
)

DIETS = ("herbivore", "carnivore", "omnivore", "planktivore", "detritivore")
TEMPERAMENTS = ("peaceful", "semi-aggressive", "aggressive", "territorial")
CONSERVATION = (
    "least-concern",
    "near-threatened",
    "vulnerable",
    "endangered",
    "critically-endangered",
    "extinct-in-wild",
    "data-deficient",
)
# Salinity (ppt) band each class may claim. Brackish overlaps both ends
# deliberately: estuarine species tolerate wide swings.
SALINITY_BANDS = {
    "fresh": (0.0, 1.0),
    "brackish": (0.5, 30.0),
    "marine": (25.0, 45.0),
}


def get_species(store: Store, code: str) -> Row:
    code = validate_code(code, "species code")
    row = store.one("SELECT * FROM species WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"species {code} does not exist", code="species_not_found")
    return row


def create_species(
    store: Store,
    actor: str,
    *,
    code: str,
    common_name: str,
    scientific_name: str,
    salinity_class: str,
    temp_min_c: float,
    temp_max_c: float,
    ph_min: float,
    ph_max: float,
    salinity_min_ppt: float,
    salinity_max_ppt: float,
    diet: str,
    temperament: str,
    adult_size_cm: float,
    conservation_status: str = "least-concern",
    min_group_size: int = 1,
    bioload_kg: float = 0.1,
    notes: str = "",
) -> Row:
    code = validate_code(code, "species code")
    common_name = validate_text(common_name, "common_name")
    scientific_name = validate_text(scientific_name, "scientific_name")
    salinity_class = validate_choice(salinity_class, SALINITY_CLASSES, "salinity_class")
    temp_min_c = validate_float(temp_min_c, "temp_min_c", minimum=0, maximum=35)
    temp_max_c = validate_float(temp_max_c, "temp_max_c", minimum=0, maximum=35)
    validate_range(temp_min_c, temp_max_c, "temperature")
    ph_min = validate_float(ph_min, "ph_min", minimum=0, maximum=14)
    ph_max = validate_float(ph_max, "ph_max", minimum=0, maximum=14)
    validate_range(ph_min, ph_max, "pH")
    salinity_min_ppt = validate_float(
        salinity_min_ppt, "salinity_min_ppt", minimum=0, maximum=60
    )
    salinity_max_ppt = validate_float(
        salinity_max_ppt, "salinity_max_ppt", minimum=0, maximum=60
    )
    validate_range(salinity_min_ppt, salinity_max_ppt, "salinity", allow_equal=True)
    band_low, band_high = SALINITY_BANDS[salinity_class]
    if salinity_min_ppt < band_low or salinity_max_ppt > band_high:
        raise ConflictError(
            f"{salinity_class} species salinity range must sit within "
            f"{band_low}-{band_high} ppt; got "
            f"{salinity_min_ppt}-{salinity_max_ppt}",
            code="salinity_class_mismatch",
        )
    diet = validate_choice(diet, DIETS, "diet")
    temperament = validate_choice(temperament, TEMPERAMENTS, "temperament")
    adult_size_cm = validate_float(
        adult_size_cm, "adult_size_cm", minimum=0.1, maximum=2000
    )
    conservation_status = validate_choice(
        conservation_status, CONSERVATION, "conservation_status"
    )
    min_group_size = validate_int(min_group_size, "min_group_size", minimum=1)
    bioload_kg = validate_float(bioload_kg, "bioload_kg", minimum=0.001)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM species WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"species {code} already exists", code="duplicate")
        clash = conn.execute(
            "SELECT code FROM species WHERE lower(scientific_name) = lower(?)",
            (scientific_name,),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"scientific name {scientific_name!r} already belongs to "
                f"{clash[0]}",
                code="duplicate_scientific_name",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO species (code, common_name, scientific_name,"
            " salinity_class, temp_min_c, temp_max_c, ph_min, ph_max,"
            " salinity_min_ppt, salinity_max_ppt, diet, temperament,"
            " adult_size_cm, conservation_status, min_group_size, bioload_kg,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                common_name,
                scientific_name,
                salinity_class,
                temp_min_c,
                temp_max_c,
                ph_min,
                ph_max,
                salinity_min_ppt,
                salinity_max_ppt,
                diet,
                temperament,
                adult_size_cm,
                conservation_status,
                min_group_size,
                bioload_kg,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(conn, actor, "create", "species", code, scientific_name)
    return get_species(store, code)


def list_species(
    store: Store,
    *,
    salinity_class: str | None = None,
    conservation_status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if salinity_class is not None:
        clauses.append("salinity_class = ?")
        params.append(
            validate_choice(salinity_class, SALINITY_CLASSES, "salinity_class")
        )
    if conservation_status is not None:
        clauses.append("conservation_status = ?")
        params.append(
            validate_choice(conservation_status, CONSERVATION, "conservation_status")
        )
    sql = "SELECT * FROM species"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def add_incompatibility(
    store: Store, actor: str, species_a: str, species_b: str, *, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        first = get_species(store, species_a)
        second = get_species(store, species_b)
        if first["code"] == second["code"]:
            raise ConflictError(
                "a species cannot be incompatible with itself",
                code="self_incompatibility",
            )
        low, high = _pair(str(first["code"]), str(second["code"]))
        if conn.execute(
            "SELECT 1 FROM species_incompatibilities"
            " WHERE species_a = ? AND species_b = ?",
            (low, high),
        ).fetchone():
            raise ConflictError(
                f"{low} and {high} are already marked incompatible",
                code="duplicate",
            )
        conn.execute(
            "INSERT INTO species_incompatibilities"
            " (species_a, species_b, reason, created_at) VALUES (?, ?, ?, ?)",
            (low, high, reason, now_iso()),
        )
        store.audit(
            conn, actor, "incompatible", "species", low, f"with {high}: {reason}"
        )
    return {"species_a": low, "species_b": high, "reason": reason}


def remove_incompatibility(
    store: Store, actor: str, species_a: str, species_b: str
) -> Row:
    with store.mutate(actor) as conn:
        first = get_species(store, species_a)
        second = get_species(store, species_b)
        low, high = _pair(str(first["code"]), str(second["code"]))
        cursor = conn.execute(
            "DELETE FROM species_incompatibilities"
            " WHERE species_a = ? AND species_b = ?",
            (low, high),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"{low} and {high} are not marked incompatible",
                code="incompatibility_not_found",
            )
        store.audit(conn, actor, "compatible", "species", low, f"with {high}")
    return {"species_a": low, "species_b": high}


def incompatibilities(store: Store, code: str) -> list[Row]:
    row = get_species(store, code)
    return store.all(
        "SELECT * FROM species_incompatibilities"
        " WHERE species_a = ? OR species_b = ? ORDER BY species_a, species_b",
        (row["code"], row["code"]),
    )


def are_incompatible(store: Store, species_a: str, species_b: str) -> str | None:
    """Return the recorded reason if the pair must not share a tank."""
    low, high = _pair(species_a, species_b)
    row = store.one(
        "SELECT reason FROM species_incompatibilities"
        " WHERE species_a = ? AND species_b = ?",
        (low, high),
    )
    return str(row["reason"]) if row else None


def check_tank_fit(species: Row, tank: Row) -> list[str]:
    """Reasons a species cannot live in a tank; empty means it fits."""
    problems: list[str] = []
    if species["salinity_class"] != tank["salinity_class"]:
        problems.append(
            f"salinity class {species['salinity_class']} does not match "
            f"tank class {tank['salinity_class']}"
        )
    if float(species["temp_min_c"]) < float(tank["temp_min_c"]) or float(
        species["temp_max_c"]
    ) > float(tank["temp_max_c"]):
        problems.append(
            f"species temperature {species['temp_min_c']}-"
            f"{species['temp_max_c']}C is outside tank band "
            f"{tank['temp_min_c']}-{tank['temp_max_c']}C"
        )
    return problems
