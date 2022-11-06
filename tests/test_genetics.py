"""Genetics: pedigree guards, kinship arithmetic and population plans."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import genetics, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store, min_group_size=1)
    return store


def animal(store, code, sex, acquired="2020-01-01", **kwargs):
    return specimens.create_specimen(
        store,
        ACTOR,
        code=code,
        species_code="CLOWN",
        tank_code="REEF-1",
        sex=sex,
        acquired_on=acquired,
        **kwargs,
    )


def family(store):
    """Two founders, two full siblings, a half sibling and a cousin line."""
    animal(store, "SIRE-1", "male", "2019-01-01")
    animal(store, "DAM-1", "female", "2019-01-01")
    animal(store, "DAM-2", "female", "2019-06-01")
    animal(store, "KID-M", "male", "2021-01-01")
    animal(store, "KID-F", "female", "2021-01-01")
    animal(store, "HALF-F", "female", "2021-06-01")
    for kid in ("KID-M", "KID-F"):
        genetics.set_parents(store, ACTOR, kid, sire_code="SIRE-1", dam_code="DAM-1")
    genetics.set_parents(store, ACTOR, "HALF-F", sire_code="SIRE-1", dam_code="DAM-2")
    return store


def test_kinship_known_coefficients():
    store = family(seeded())
    assert genetics.kinship(store, "SIRE-1", "DAM-1")["kinship"] == 0.0
    assert genetics.kinship(store, "SIRE-1", "KID-M")["kinship"] == 0.25
    assert genetics.kinship(store, "KID-M", "KID-F")["kinship"] == 0.25
    assert genetics.kinship(store, "KID-M", "HALF-F")["kinship"] == 0.125
    assert genetics.kinship(store, "KID-M", "KID-M")["kinship"] == 0.5
    result = genetics.kinship(store, "KID-M", "KID-F")
    assert result["shared_ancestors"] == ["DAM-1", "SIRE-1"]
    assert "full-sibling" in result["relationship"]


def test_inbreeding_of_full_sibling_mating_and_cousins():
    store = family(seeded())
    animal(store, "INBRED-1", "female", "2023-01-01")
    genetics.set_parents(store, ACTOR, "INBRED-1", sire_code="KID-M", dam_code="KID-F")
    assert genetics.inbreeding(store, "INBRED-1") == 0.25
    assert genetics.get_pedigree(store, "INBRED-1")["inbreeding"] == 0.25
    # Self-kinship rises with inbreeding: (1 + 0.25) / 2.
    assert genetics.kinship(store, "INBRED-1", "INBRED-1")["kinship"] == 0.625
    # First cousins: children of KID-M and of KID-F with unrelated mates.
    animal(store, "MATE-F", "female", "2020-01-01")
    animal(store, "MATE-M", "male", "2020-01-01")
    animal(store, "COUSIN-M", "male", "2023-06-01")
    animal(store, "COUSIN-F", "female", "2023-06-01")
    genetics.set_parents(store, ACTOR, "COUSIN-M", sire_code="KID-M", dam_code="MATE-F")
    genetics.set_parents(store, ACTOR, "COUSIN-F", sire_code="MATE-M", dam_code="KID-F")
    assert genetics.kinship(store, "COUSIN-M", "COUSIN-F")["kinship"] == 0.0625


def test_pedigree_guards():
    store = family(seeded())
    with pytest.raises(ValidationError):
        genetics.set_parents(store, ACTOR, "KID-M")
    with pytest.raises(ConflictError, match="own sire"):
        genetics.set_parents(store, ACTOR, "KID-M", sire_code="KID-M")
    with pytest.raises(ConflictError, match="must be male"):
        genetics.set_parents(store, ACTOR, "KID-M", sire_code="DAM-1")
    with pytest.raises(ConflictError, match="cycle"):
        genetics.set_parents(store, ACTOR, "SIRE-1", dam_code="KID-F")
    # A group cannot join the studbook.
    specimens.create_specimen(
        store,
        ACTOR,
        code="SCHOOL-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=8,
        sex="mixed",
    )
    with pytest.raises(ConflictError, match="individually managed"):
        genetics.get_pedigree(store, "SCHOOL-1")
    with pytest.raises(NotFoundError):
        genetics.get_pedigree(store, "NOPE-1")


def test_parent_acquired_after_offspring_needs_probable():
    store = seeded()
    animal(store, "YOUNG-SIRE", "male", "2024-01-01")
    animal(store, "OLD-KID", "female", "2020-01-01")
    with pytest.raises(ConflictError, match="probable"):
        genetics.set_parents(store, ACTOR, "OLD-KID", sire_code="YOUNG-SIRE")
    row = genetics.set_parents(
        store, ACTOR, "OLD-KID", sire_code="YOUNG-SIRE", certainty="probable"
    )
    assert row["certainty"] == "probable"
    assert row["sire_code"] == "YOUNG-SIRE"
    assert row["dam_code"] is None


def test_pedigree_correction_keeps_other_parent():
    store = family(seeded())
    animal(store, "DAM-3", "female", "2019-03-01")
    row = genetics.set_parents(store, ACTOR, "KID-M", dam_code="DAM-3")
    assert row["sire_code"] == "SIRE-1"
    assert row["dam_code"] == "DAM-3"
    # Now KID-M and KID-F are half siblings.
    assert genetics.kinship(store, "KID-M", "KID-F")["kinship"] == 0.125


def test_ancestors_and_descendants():
    store = family(seeded())
    animal(store, "GRANDKID", "female", "2023-01-01")
    genetics.set_parents(store, ACTOR, "GRANDKID", sire_code="KID-M", dam_code="HALF-F")
    tree = genetics.ancestors(store, "GRANDKID", generations=2)
    assert tree["sire"]["code"] == "KID-M"
    assert tree["sire"]["sire"]["code"] == "SIRE-1"
    assert tree["dam"]["dam"]["code"] == "DAM-2"
    codes = [r["code"] for r in genetics.descendants(store, "SIRE-1")]
    assert codes == ["GRANDKID", "HALF-F", "KID-F", "KID-M"]
    pedigree = genetics.get_pedigree(store, "SIRE-1")
    assert pedigree["founder"] is True
    assert pedigree["offspring"] == codes


def test_assess_pair_verdicts():
    store = family(seeded())
    assert genetics.assess_pair(store, "SIRE-1", "DAM-2")["verdict"] in (
        "recommended",
        "caution",
        "not-recommended",
    )
    animal(store, "NEW-F", "female", "2020-01-01")
    good = genetics.assess_pair(store, "KID-M", "NEW-F")
    assert good["verdict"] == "recommended"
    assert good["expected_inbreeding"] == 0.0
    assert good["same_tank"] is True
    half = genetics.assess_pair(store, "KID-M", "HALF-F")
    assert half["expected_inbreeding"] == 0.125
    assert half["verdict"] == "caution"
    full = genetics.assess_pair(store, "KID-M", "KID-F")
    assert full["expected_inbreeding"] == 0.25
    assert full["verdict"] == "not-recommended"
    wrong = genetics.assess_pair(store, "KID-F", "KID-M")
    assert wrong["verdict"] == "not-possible"
    assert wrong["problems"]


def test_pairing_lifecycle_and_ceiling_override():
    store = family(seeded())
    animal(store, "NEW-F", "female", "2020-01-01")
    with pytest.raises(ConflictError, match="ceiling"):
        genetics.create_pairing(
            store,
            ACTOR,
            code="PAIR-X",
            male_code="KID-M",
            female_code="KID-F",
        )
    pairing = genetics.create_pairing(
        store, ACTOR, code="PAIR-1", male_code="KID-M", female_code="NEW-F"
    )
    assert pairing["status"] == "proposed"
    with pytest.raises(ConflictError, match="live pairing"):
        genetics.create_pairing(
            store,
            ACTOR,
            code="PAIR-2",
            male_code="KID-M",
            female_code="HALF-F",
        )
    with pytest.raises(ConflictError, match="cannot move"):
        genetics.set_pairing_status(store, ACTOR, "PAIR-1", "active")
    genetics.set_pairing_status(store, ACTOR, "PAIR-1", "approved")
    active = genetics.set_pairing_status(store, ACTOR, "PAIR-1", "active")
    assert active["status"] == "active"
    genetics.set_pairing_status(store, ACTOR, "PAIR-1", "ended", reason="season over")
    # After ending, the male may be paired again -- with an override
    # for the full-sibling match, recorded on the pairing.
    override = genetics.create_pairing(
        store,
        ACTOR,
        code="PAIR-3",
        male_code="KID-M",
        female_code="KID-F",
        override_reason="last founder line",
    )
    assert override["override_reason"] == "last founder line"
    assert override["expected_inbreeding"] == 0.25
    assert [p["code"] for p in genetics.list_pairings(store)] == [
        "PAIR-1",
        "PAIR-3",
    ]
    assert genetics.list_pairings(store, status="proposed")[0]["code"] == "PAIR-3"
    with pytest.raises(NotFoundError):
        genetics.get_pairing(store, "PAIR-99")


def test_population_plan_and_report():
    store = family(seeded())
    with pytest.raises(NotFoundError):
        genetics.get_population_plan(store, "CLOWN")
    plan = genetics.set_population_plan(
        store,
        ACTOR,
        "CLOWN",
        target_males=2,
        target_females=3,
        max_inbreeding=0.0625,
        min_gene_diversity=0.85,
    )
    assert plan["target_males"] == 2
    # A stricter ceiling turns the half-sibling pairing not-recommended.
    assert genetics.assess_pair(store, "KID-M", "HALF-F")["verdict"] == (
        "not-recommended"
    )
    report = genetics.population_report(store, "CLOWN")
    assert report["living_individuals"] == 6
    assert report["males"] == 2
    assert report["females"] == 4
    assert report["founders"] == 3
    assert report["pedigree_completeness_percent"] == 50.0
    assert report["mean_inbreeding"] == 0.0
    assert 0.0 < report["gene_diversity"] < 1.0
    assert report["effective_population_size"] == round(4 * 2 * 4 / 6, 2)
    assert report["target_males_met"] is True
    assert report["lowest_mean_kinship"]
    # Updating the plan replaces it in place.
    genetics.set_population_plan(store, ACTOR, "CLOWN", target_males=5)
    assert genetics.get_population_plan(store, "CLOWN")["target_males"] == 5
    assert genetics.population_report(store, "CLOWN")["target_males_met"] is False


def test_genetics_report_and_species_mismatch():
    store = family(seeded())
    seed_species(
        store,
        code="TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TANG-1",
        species_code="TANG",
        tank_code="REEF-1",
        sex="male",
    )
    with pytest.raises(ConflictError, match="within a species"):
        genetics.kinship(store, "KID-M", "TANG-1")
    with pytest.raises(ConflictError, match="is TANG"):
        genetics.set_parents(store, ACTOR, "KID-M", sire_code="TANG-1")
    report = genetics.genetics_report(store)
    assert report["species_managed"] == 2
    assert report["pedigree_links"] == 3
    assert report["living_individuals"] == 7
