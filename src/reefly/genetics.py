"""Genetics and studbook: pedigree, kinship and population management.

Managed breeding is arithmetic before it is optimism. This module
keeps the studbook for individually managed animals and answers the
questions a population manager actually asks:

* Who are this animal's parents, ancestors and descendants? Pedigree
  links are guarded: both parents must be individually managed
  (quantity one) members of the same species, the sire male and the
  dam female, neither may be the animal itself or one of its own
  descendants, and a parent cannot be acquired after its offspring
  unless the link is only ``probable`` (historical records are messy;
  confirmed ones may not be).
* How related are two animals? The kinship (coancestry) coefficient
  is computed by the standard recursive definition over the recorded
  pedigree: founders are assumed unrelated and non-inbred, an
  animal's inbreeding is the kinship of its parents, and self-kinship
  is ``(1 + F) / 2``. Parent-offspring and full siblings score 0.25,
  half siblings 0.125, first cousins 0.0625.
* Is this pairing wise? ``assess_pair`` reports the expected
  inbreeding of offspring, the shared ancestors behind it, and a
  verdict against the species population plan's ceiling. Pairings are
  recorded through a state machine (proposed, approved, active,
  ended, rejected); an animal may hold only one live pairing, and a
  pairing over the inbreeding ceiling needs an explicit override
  reason that lands in the audit log.
* How healthy is the population? ``population_report`` rolls up the
  living individually managed animals of a species: sex and life
  stage structure, founder count, pedigree completeness, mean
  inbreeding, mean kinship and the gene diversity it implies
  (``1 - mean kinship``), a sex-ratio effective population size, and
  progress against the population plan's targets.
"""

from __future__ import annotations

from reefly import species as species_mod
from reefly import specimens as specimens_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    percent,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
)

CERTAINTIES = ("confirmed", "probable")
PAIRING_STATUSES = ("proposed", "approved", "active", "ended", "rejected")
PAIRING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("approved", "rejected"),
    "approved": ("active", "ended", "rejected"),
    "active": ("ended",),
    "ended": (),
    "rejected": (),
}
LIVE_PAIRING_STATUSES = ("proposed", "approved", "active")
BREEDING_STAGES = ("subadult", "adult", "senior")
DEFAULT_MAX_INBREEDING = 0.125
# Verdict bands on expected offspring inbreeding when no plan overrides.
CAUTION_INBREEDING = 0.0625


# -- pedigree links ---------------------------------------------------------------


def _individual(store: Store, code: str, role: str) -> Row:
    row = specimens_mod.get_specimen(store, code)
    if row["quantity"] != 1:
        raise ConflictError(
            f"{role} {row['code']} is a group of {row['quantity']};"
            " the studbook only tracks individually managed animals",
            code="not_individual",
        )
    return row


def _parents_map(store: Store) -> dict[str, tuple[str | None, str | None]]:
    rows = store.all("SELECT specimen_code, sire_code, dam_code FROM pedigree_links")
    return {r["specimen_code"]: (r["sire_code"], r["dam_code"]) for r in rows}


def _ancestor_codes(
    parents: dict[str, tuple[str | None, str | None]], code: str
) -> set[str]:
    seen: set[str] = set()
    stack = [code]
    while stack:
        current = stack.pop()
        for parent in parents.get(current, (None, None)):
            if parent and parent not in seen:
                seen.add(parent)
                stack.append(parent)
    return seen


def set_parents(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    sire_code: str | None = None,
    dam_code: str | None = None,
    certainty: str = "confirmed",
    notes: str = "",
) -> Row:
    """Record (or correct) the sire and dam of an individual animal."""
    certainty = validate_choice(certainty, CERTAINTIES, "certainty")
    if not sire_code and not dam_code:
        raise ValidationError(
            "name at least one parent (--sire or --dam)", code="parent_required"
        )
    animal = _individual(store, specimen_code, "specimen")
    parents = _parents_map(store)
    checked: dict[str, Row | None] = {}
    for role, code, sex in (
        ("sire", sire_code, "male"),
        ("dam", dam_code, "female"),
    ):
        if not code:
            checked[role] = None
            continue
        parent = _individual(store, code, role)
        if parent["code"] == animal["code"]:
            raise ConflictError(
                f"{animal['code']} cannot be its own {role}",
                code="self_parent",
            )
        if parent["species_code"] != animal["species_code"]:
            raise ConflictError(
                f"{role} {parent['code']} is {parent['species_code']};"
                f" {animal['code']} is {animal['species_code']}",
                code="species_mismatch",
            )
        if parent["sex"] != sex:
            raise ConflictError(
                f"{role} {parent['code']} is recorded as {parent['sex']};"
                f" a {role} must be {sex}",
                code="parent_sex",
            )
        if parent["code"] in _descendants(parents, animal["code"]):
            raise ConflictError(
                f"{role} {parent['code']} is a descendant of"
                f" {animal['code']}; the pedigree would cycle",
                code="pedigree_cycle",
            )
        if certainty == "confirmed" and parent["acquired_on"] > animal["acquired_on"]:
            raise ConflictError(
                f"{role} {parent['code']} was acquired"
                f" {parent['acquired_on']}, after {animal['code']}"
                f" ({animal['acquired_on']}); record it as probable"
                " if the dates are historical estimates",
                code="parent_younger",
            )
        checked[role] = parent
    if (
        checked["sire"] is not None
        and checked["dam"] is not None
        and checked["sire"]["code"] == checked["dam"]["code"]
    ):
        raise ConflictError(
            "sire and dam cannot be the same animal", code="same_parent"
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        existing = conn.execute(
            "SELECT specimen_code FROM pedigree_links WHERE specimen_code = ?",
            (animal["code"],),
        ).fetchone()
        sire = checked["sire"]["code"] if checked["sire"] else None
        dam = checked["dam"]["code"] if checked["dam"] else None
        if existing:
            # A correction naming one parent keeps the other on file.
            row = store.one(
                "SELECT sire_code, dam_code FROM pedigree_links"
                " WHERE specimen_code = ?",
                (animal["code"],),
            )
            assert row is not None  # noqa: S101 - link checked above
            sire = sire if sire is not None else row["sire_code"]
            dam = dam if dam is not None else row["dam_code"]
            if sire is not None and sire == dam:
                raise ConflictError(
                    "sire and dam cannot be the same animal", code="same_parent"
                )
            conn.execute(
                "UPDATE pedigree_links SET sire_code = ?, dam_code = ?,"
                " certainty = ?, notes = ?, updated_at = ?"
                " WHERE specimen_code = ?",
                (
                    sire,
                    dam,
                    certainty,
                    optional_text(notes, "notes"),
                    now,
                    animal["code"],
                ),
            )
            action = "pedigree-correct"
        else:
            conn.execute(
                "INSERT INTO pedigree_links (specimen_code, sire_code,"
                " dam_code, certainty, recorded_by, notes, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    animal["code"],
                    sire,
                    dam,
                    certainty,
                    actor,
                    optional_text(notes, "notes"),
                    now,
                    now,
                ),
            )
            action = "pedigree"
        store.audit(
            conn,
            actor,
            action,
            "specimen",
            animal["code"],
            f"sire={sire or '-'} dam={dam or '-'} {certainty}",
        )
    return get_pedigree(store, animal["code"])


def _descendants(
    parents: dict[str, tuple[str | None, str | None]], code: str
) -> set[str]:
    children: dict[str, list[str]] = {}
    for child, (sire, dam) in parents.items():
        for parent in (sire, dam):
            if parent:
                children.setdefault(parent, []).append(child)
    seen: set[str] = set()
    stack = list(children.get(code, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(children.get(current, []))
    return seen


def get_pedigree(store: Store, specimen_code: str) -> Row:
    animal = _individual(store, specimen_code, "specimen")
    link = store.one(
        "SELECT * FROM pedigree_links WHERE specimen_code = ?",
        (animal["code"],),
    )
    parents = _parents_map(store)
    sire, dam = parents.get(animal["code"], (None, None))
    return {
        "specimen_code": animal["code"],
        "species_code": animal["species_code"],
        "sex": animal["sex"],
        "life_stage": animal["life_stage"],
        "status": animal["status"],
        "sire_code": sire,
        "dam_code": dam,
        "certainty": link["certainty"] if link else None,
        "founder": sire is None and dam is None,
        "inbreeding": round(inbreeding(store, animal["code"]), 6),
        "ancestor_count": len(_ancestor_codes(parents, animal["code"])),
        "offspring": sorted(_descendants(parents, animal["code"])),
        "notes": link["notes"] if link else "",
    }


def ancestors(store: Store, specimen_code: str, *, generations: int = 3) -> Row:
    """Nested ancestor tree up to ``generations`` deep."""
    animal = _individual(store, specimen_code, "specimen")
    generations = validate_int(generations, "generations", minimum=1, maximum=10)
    parents = _parents_map(store)

    def build(code: str | None, depth: int) -> Row | None:
        if code is None:
            return None
        row = store.one(
            "SELECT code, sex, life_stage, status, species_code"
            " FROM specimens WHERE code = ?",
            (code,),
        )
        node: Row = dict(row) if row else {"code": code}
        if depth < generations:
            sire, dam = parents.get(code, (None, None))
            node["sire"] = build(sire, depth + 1)
            node["dam"] = build(dam, depth + 1)
        return node

    sire, dam = parents.get(animal["code"], (None, None))
    return {
        "specimen_code": animal["code"],
        "generations": generations,
        "sire": build(sire, 1),
        "dam": build(dam, 1),
    }


def descendants(store: Store, specimen_code: str) -> list[Row]:
    animal = _individual(store, specimen_code, "specimen")
    parents = _parents_map(store)
    codes = set(_descendants(parents, animal["code"]))
    rows = store.all(
        "SELECT code, species_code, sex, life_stage, status, tank_code"
        " FROM specimens ORDER BY code"
    )
    return [row for row in rows if row["code"] in codes]


# -- kinship arithmetic -------------------------------------------------------------


class _Kinship:
    """Memoised recursive kinship over one pedigree snapshot."""

    def __init__(self, parents: dict[str, tuple[str | None, str | None]]) -> None:
        self.parents = parents
        self._depth: dict[str, int] = {}
        self._phi: dict[tuple[str, str], float] = {}
        self._inbreeding: dict[str, float] = {}

    def depth(self, code: str) -> int:
        if code not in self._depth:
            sire, dam = self.parents.get(code, (None, None))
            known = [p for p in (sire, dam) if p]
            self._depth[code] = (
                0 if not known else 1 + max(self.depth(p) for p in known)
            )
        return self._depth[code]

    def inbreeding(self, code: str) -> float:
        if code not in self._inbreeding:
            sire, dam = self.parents.get(code, (None, None))
            self._inbreeding[code] = self.phi(sire, dam) if sire and dam else 0.0
        return self._inbreeding[code]

    def phi(self, a: str, b: str) -> float:
        if a == b:
            return (1.0 + self.inbreeding(a)) / 2.0
        key = (a, b) if a < b else (b, a)
        if key in self._phi:
            return self._phi[key]
        # Expand the deeper animal (the younger generation); founders
        # are unrelated to everyone but themselves.
        if self.depth(a) < self.depth(b):
            a, b = b, a
        sire, dam = self.parents.get(a, (None, None))
        if sire is None and dam is None:
            result = 0.0
        else:
            result = (
                (self.phi(sire, b) if sire else 0.0)
                + (self.phi(dam, b) if dam else 0.0)
            ) / 2.0
        self._phi[key] = result
        return result


def kinship(store: Store, code_a: str, code_b: str) -> Row:
    """Kinship coefficient between two individually managed animals."""
    a = _individual(store, code_a, "specimen")
    b = _individual(store, code_b, "specimen")
    if a["species_code"] != b["species_code"]:
        raise ConflictError(
            f"{a['code']} is {a['species_code']} and {b['code']} is"
            f" {b['species_code']}; kinship is within a species",
            code="species_mismatch",
        )
    engine = _Kinship(_parents_map(store))
    value = engine.phi(a["code"], b["code"])
    parents = engine.parents
    shared = sorted(
        _ancestor_codes(parents, a["code"]) & _ancestor_codes(parents, b["code"])
    )
    return {
        "specimen_a": a["code"],
        "specimen_b": b["code"],
        "species_code": a["species_code"],
        "kinship": round(value, 6),
        "relationship": _relationship_label(value, a["code"] == b["code"]),
        "shared_ancestors": shared,
    }


def _relationship_label(value: float, same: bool) -> str:
    if same:
        return "self"
    if value <= 0:
        return "unrelated (on recorded pedigree)"
    if value >= 0.25:
        return "parent-offspring / full-sibling level"
    if value >= 0.125:
        return "half-sibling level"
    if value >= 0.0625:
        return "first-cousin level"
    return "distant relatives"


def inbreeding(store: Store, specimen_code: str) -> float:
    animal = _individual(store, specimen_code, "specimen")
    return _Kinship(_parents_map(store)).inbreeding(animal["code"])


# -- population plans -----------------------------------------------------------------


def set_population_plan(
    store: Store,
    actor: str,
    species_code: str,
    *,
    target_males: int = 0,
    target_females: int = 0,
    max_inbreeding: float = DEFAULT_MAX_INBREEDING,
    min_gene_diversity: float = 0.9,
    notes: str = "",
) -> Row:
    species = species_mod.get_species(store, species_code)
    target_males = validate_int(target_males, "target_males", minimum=0)
    target_females = validate_int(target_females, "target_females", minimum=0)
    max_inbreeding = validate_float(
        max_inbreeding, "max_inbreeding", minimum=0.0, maximum=0.5
    )
    min_gene_diversity = validate_float(
        min_gene_diversity, "min_gene_diversity", minimum=0.0, maximum=1.0
    )
    now = now_iso()
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO population_plans (species_code, target_males,"
            " target_females, max_inbreeding, min_gene_diversity, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (species_code) DO UPDATE SET"
            " target_males = excluded.target_males,"
            " target_females = excluded.target_females,"
            " max_inbreeding = excluded.max_inbreeding,"
            " min_gene_diversity = excluded.min_gene_diversity,"
            " notes = excluded.notes, updated_at = excluded.updated_at",
            (
                species["code"],
                target_males,
                target_females,
                max_inbreeding,
                min_gene_diversity,
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "population-plan",
            "species",
            species["code"],
            f"targets {target_males}M/{target_females}F"
            f" maxF={max_inbreeding} minGD={min_gene_diversity}",
        )
    return get_population_plan(store, species["code"])


def get_population_plan(store: Store, species_code: str) -> Row:
    species = species_mod.get_species(store, species_code)
    row = store.one(
        "SELECT * FROM population_plans WHERE species_code = ?",
        (species["code"],),
    )
    if row is None:
        raise NotFoundError(
            f"no population plan for {species['code']}",
            code="population_plan_not_found",
        )
    return row


def _plan_or_default(store: Store, species_code: str) -> Row:
    row = store.one(
        "SELECT * FROM population_plans WHERE species_code = ?",
        (species_code,),
    )
    if row is not None:
        return row
    return {
        "species_code": species_code,
        "target_males": 0,
        "target_females": 0,
        "max_inbreeding": DEFAULT_MAX_INBREEDING,
        "min_gene_diversity": 0.9,
        "notes": "",
    }


# -- pair assessment and pairings ------------------------------------------------------


def assess_pair(store: Store, male_code: str, female_code: str) -> Row:
    """Expected offspring inbreeding and a verdict for a proposed pair."""
    male = _individual(store, male_code, "male")
    female = _individual(store, female_code, "female")
    problems: list[str] = []
    if male["sex"] != "male":
        problems.append(f"{male['code']} is recorded as {male['sex']}, not male")
    if female["sex"] != "female":
        problems.append(f"{female['code']} is recorded as {female['sex']}, not female")
    if male["species_code"] != female["species_code"]:
        problems.append(
            f"different species ({male['species_code']} x" f" {female['species_code']})"
        )
    for animal in (male, female):
        if animal["status"] not in specimens_mod.LIVE_STATUSES:
            problems.append(f"{animal['code']} is {animal['status']}")
        if animal["life_stage"] not in BREEDING_STAGES:
            problems.append(
                f"{animal['code']} is a {animal['life_stage']}," " not of breeding age"
            )
        if animal["status"] == "quarantine":
            problems.append(f"{animal['code']} is still in quarantine")
    plan = _plan_or_default(store, male["species_code"])
    expected = 0.0
    shared: list[str] = []
    if male["species_code"] == female["species_code"]:
        engine = _Kinship(_parents_map(store))
        expected = engine.phi(male["code"], female["code"])
        shared = sorted(
            _ancestor_codes(engine.parents, male["code"])
            & _ancestor_codes(engine.parents, female["code"])
        )
    ceiling = float(plan["max_inbreeding"])
    if problems:
        verdict = "not-possible"
    elif expected > ceiling:
        verdict = "not-recommended"
    elif expected > CAUTION_INBREEDING:
        verdict = "caution"
    else:
        verdict = "recommended"
    return {
        "male_code": male["code"],
        "female_code": female["code"],
        "species_code": male["species_code"],
        "expected_inbreeding": round(expected, 6),
        "max_inbreeding": ceiling,
        "shared_ancestors": shared,
        "same_tank": male["tank_code"] is not None
        and male["tank_code"] == female["tank_code"],
        "problems": problems,
        "verdict": verdict,
    }


def create_pairing(
    store: Store,
    actor: str,
    *,
    code: str,
    male_code: str,
    female_code: str,
    override_reason: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "pairing code")
    assessment = assess_pair(store, male_code, female_code)
    if assessment["verdict"] == "not-possible":
        raise ConflictError(
            "pairing is not possible: " + "; ".join(assessment["problems"]),
            code="pairing_not_possible",
        )
    if assessment["verdict"] == "not-recommended" and not override_reason.strip():
        raise ConflictError(
            f"expected offspring inbreeding"
            f" {assessment['expected_inbreeding']} exceeds the plan"
            f" ceiling {assessment['max_inbreeding']}; pass an override"
            " reason to record this pairing anyway",
            code="inbreeding_ceiling",
        )
    now = now_iso()
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT 1 FROM breeding_pairings WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"pairing {code} already exists", code="pairing_exists")
        for animal in (assessment["male_code"], assessment["female_code"]):
            live = conn.execute(
                "SELECT code FROM breeding_pairings WHERE status IN"
                " ('proposed', 'approved', 'active')"
                " AND (male_code = ? OR female_code = ?)",
                (animal, animal),
            ).fetchone()
            if live:
                raise ConflictError(
                    f"{animal} already has live pairing {live[0]}",
                    code="pairing_conflict",
                )
        conn.execute(
            "INSERT INTO breeding_pairings (code, species_code, male_code,"
            " female_code, status, expected_inbreeding, override_reason,"
            " notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'proposed', ?, ?, ?, ?, ?)",
            (
                code,
                assessment["species_code"],
                assessment["male_code"],
                assessment["female_code"],
                assessment["expected_inbreeding"],
                optional_text(override_reason, "override_reason"),
                optional_text(notes, "notes"),
                now,
                now,
            ),
        )
        store.audit(
            conn,
            actor,
            "pairing",
            "breeding_pairing",
            code,
            f"{assessment['male_code']} x {assessment['female_code']}"
            f" F={assessment['expected_inbreeding']}"
            + (f" override: {override_reason}" if override_reason else ""),
        )
    return get_pairing(store, code)


def get_pairing(store: Store, code: str) -> Row:
    code = validate_code(code, "pairing code")
    row = store.one("SELECT * FROM breeding_pairings WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"pairing {code} does not exist", code="pairing_not_found")
    return row


def list_pairings(
    store: Store,
    *,
    status: str | None = None,
    species_code: str | None = None,
) -> list[Row]:
    sql = "SELECT * FROM breeding_pairings WHERE 1 = 1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(validate_choice(status, PAIRING_STATUSES, "status"))
    if species_code:
        sql += " AND species_code = ?"
        params.append(species_mod.get_species(store, species_code)["code"])
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def set_pairing_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    pairing = get_pairing(store, code)
    status = validate_choice(status, PAIRING_STATUSES, "status")
    allowed = PAIRING_TRANSITIONS[pairing["status"]]
    if status not in allowed:
        raise ConflictError(
            f"pairing {pairing['code']} cannot move from"
            f" {pairing['status']} to {status}"
            + (f"; allowed: {', '.join(allowed)}" if allowed else "; it is final"),
            code="pairing_transition",
        )
    if status == "active":
        # Re-check the animals are still here and of breeding age.
        assessment = assess_pair(store, pairing["male_code"], pairing["female_code"])
        if assessment["verdict"] == "not-possible":
            raise ConflictError(
                "pairing can no longer be activated: "
                + "; ".join(assessment["problems"]),
                code="pairing_not_possible",
            )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE breeding_pairings SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), pairing["code"]),
        )
        store.audit(
            conn,
            actor,
            "pairing-status",
            "breeding_pairing",
            pairing["code"],
            f"{pairing['status']}->{status} {reason}".strip(),
        )
    return get_pairing(store, pairing["code"])


# -- population reporting ------------------------------------------------------


def _living_individuals(store: Store, species_code: str) -> list[Row]:
    return store.all(
        "SELECT * FROM specimens WHERE species_code = ? AND quantity = 1"
        " AND status IN ('resident', 'quarantine') ORDER BY code",
        (species_code,),
    )


def population_report(store: Store, species_code: str) -> Row:
    species = species_mod.get_species(store, species_code)
    plan = _plan_or_default(store, species["code"])
    living = _living_individuals(store, species["code"])
    parents = _parents_map(store)
    engine = _Kinship(parents)
    codes = [r["code"] for r in living]
    males = [r for r in living if r["sex"] == "male"]
    females = [r for r in living if r["sex"] == "female"]
    breeding_males = [r for r in males if r["life_stage"] in BREEDING_STAGES]
    breeding_females = [r for r in females if r["life_stage"] in BREEDING_STAGES]
    founders = [c for c in codes if parents.get(c, (None, None)) == (None, None)]
    known_parents = sum(
        1 for c in codes for parent in parents.get(c, (None, None)) if parent
    )
    inbreeding_values = [engine.inbreeding(c) for c in codes]
    mean_kinship: dict[str, float] = {}
    for code in codes:
        mean_kinship[code] = (
            sum(engine.phi(code, other) for other in codes) / len(codes)
            if codes
            else 0.0
        )
    population_mk = (
        sum(mean_kinship.values()) / len(mean_kinship) if mean_kinship else 0.0
    )
    gene_diversity = 1.0 - population_mk if codes else 0.0
    nm, nf = len(breeding_males), len(breeding_females)
    effective_size = round(4 * nm * nf / (nm + nf), 2) if nm and nf else 0.0
    ranked = sorted(mean_kinship.items(), key=lambda item: item[1])
    return {
        "species_code": species["code"],
        "common_name": species["common_name"],
        "conservation_status": species["conservation_status"],
        "living_individuals": len(living),
        "males": len(males),
        "females": len(females),
        "unsexed": len(living) - len(males) - len(females),
        "breeding_males": nm,
        "breeding_females": nf,
        "by_life_stage": {
            stage: sum(1 for r in living if r["life_stage"] == stage)
            for stage in specimens_mod.LIFE_STAGES
            if any(r["life_stage"] == stage for r in living)
        },
        "founders": len(founders),
        "pedigree_completeness_percent": percent(known_parents, 2 * len(codes)),
        "mean_inbreeding": round(sum(inbreeding_values) / len(inbreeding_values), 6)
        if inbreeding_values
        else 0.0,
        "max_inbreeding": round(max(inbreeding_values), 6)
        if inbreeding_values
        else 0.0,
        "mean_kinship": round(population_mk, 6),
        "gene_diversity": round(gene_diversity, 6),
        "effective_population_size": effective_size,
        "lowest_mean_kinship": [
            {"code": code, "mean_kinship": round(value, 6)}
            for code, value in ranked[:5]
        ],
        "plan": plan,
        "target_males_met": len(males) >= int(plan["target_males"]),
        "target_females_met": len(females) >= int(plan["target_females"]),
        "gene_diversity_met": gene_diversity >= float(plan["min_gene_diversity"]),
        "live_pairings": list_pairings(store, species_code=species["code"]),
    }


def genetics_report(store: Store) -> Row:
    rows = store.all(
        "SELECT DISTINCT species_code FROM specimens WHERE quantity = 1"
        " AND status IN ('resident', 'quarantine') ORDER BY species_code"
    )
    populations = [population_report(store, row["species_code"]) for row in rows]
    return {
        "species_managed": len(populations),
        "living_individuals": sum(p["living_individuals"] for p in populations),
        "pedigree_links": store.scalar("SELECT COUNT(*) FROM pedigree_links"),
        "live_pairings": store.scalar(
            "SELECT COUNT(*) FROM breeding_pairings WHERE status IN"
            " ('proposed', 'approved', 'active')"
        ),
        "populations_below_gene_diversity": [
            p["species_code"] for p in populations if not p["gene_diversity_met"]
        ],
        "populations": populations,
    }
