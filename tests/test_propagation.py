"""Propagation: colonies, cutting rails, grow-out, readiness, sales."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, propagation, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"
HEALED = "2023-08-24"  # DAY + 21 healing days


def seeded():
    store = make_store()
    seed_tank(store)  # REEF-1, 120k litres
    seed_tank(store, code="FRAG-1", name="Frag Tank", volume_litres=1000)
    seed_species(
        store,
        code="ACRO",
        common_name="Staghorn Coral",
        scientific_name="Acropora cervicornis",
        diet="carnivore",
        temperament="peaceful",
        min_group_size=1,
        adult_size_cm=60,
        bioload_kg=2,
        conservation_status="critically-endangered",
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="ACRO-1",
        species_code="ACRO",
        tank_code="REEF-1",
        quantity=1,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    propagation.create_colony(
        store,
        ACTOR,
        code="MOTHER-1",
        specimen_code="ACRO-1",
        growth_form="branching",
        max_frags_per_cutting=10,
        recovery_days=90,
        enrolled_on=DAY,
    )
    return store


def cut(store, code="BATCH-1", frags=4, on=DAY, **kwargs):
    return propagation.cut_batch(
        store,
        ACTOR,
        code=code,
        colony_code="MOTHER-1",
        keeper_code="ANA",
        grow_out_tank_code="FRAG-1",
        frag_count=frags,
        cut_on=on,
        **kwargs,
    )


def observe_all(store, on=HEALED, size=3.5, **kwargs):
    for frag in propagation.list_frags(store, batch_code="BATCH-1", as_of=on):
        if frag["status"] in propagation.LIVE_FRAG_STATUSES:
            propagation.record_observation(
                store,
                ACTOR,
                frag["id"],
                keeper_code="ANA",
                size_cm=size,
                observed_on=on,
                **kwargs,
            )


def test_colony_enrolment_guards():
    store = seeded()
    colony = propagation.get_colony(store, "MOTHER-1", as_of=DAY)
    assert colony["cuttable"] is True
    assert colony["species_code"] == "ACRO"
    with pytest.raises(ConflictError) as exc:
        propagation.create_colony(
            store,
            ACTOR,
            code="MOTHER-2",
            specimen_code="ACRO-1",
            growth_form="plating",
        )
    assert exc.value.code == "colony_exists"
    with pytest.raises(ValidationError):
        propagation.create_colony(
            store,
            ACTOR,
            code="MOTHER-3",
            specimen_code="ACRO-1",
            growth_form="spiky",
        )
    with pytest.raises(NotFoundError):
        propagation.get_colony(store, "NOPE")
    assert len(propagation.list_colonies(store, cuttable_only=True, as_of=DAY)) == 1


def test_cut_creates_labelled_frags_and_starts_recovery():
    store = seeded()
    batch = cut(store)
    assert batch["status"] == "healing"
    assert batch["healed_on"] == HEALED
    assert batch["frags"] == 4
    labels = [frag["label"] for frag in batch["frags_detail"]]
    assert labels == ["F-01", "F-02", "F-03", "F-04"]
    colony = propagation.get_colony(store, "MOTHER-1", as_of=DAY)
    assert colony["last_cut_on"] == DAY
    assert colony["next_cut_on"] == "2023-11-01"
    assert colony["recovering"] is True
    assert colony["cuttable"] is False
    assert colony["frags_cut"] == 4
    with pytest.raises(ConflictError) as exc:
        cut(store, code="BATCH-2", on="2023-09-01")
    assert exc.value.code == "colony_recovering"
    # After recovery the mother may be cut again.
    batch2 = cut(store, code="BATCH-2", frags=2, on="2023-11-01")
    assert batch2["frags"] == 2


def test_cut_rails_cap_health_rack_and_tank_fit():
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        cut(store, frags=11)
    assert exc.value.code == "frag_cap_exceeded"
    propagation.set_colony_health(
        store,
        ACTOR,
        "MOTHER-1",
        health="diseased",
        assessed_by="BEN",
        assessed_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        cut(store)
    assert exc.value.code == "colony_unhealthy"
    propagation.set_colony_health(
        store,
        ACTOR,
        "MOTHER-1",
        health="stable",
        assessed_by="BEN",
        assessed_on=DAY,
    )
    # FRAG-1 is 1000 L: 20 rack slots at 50 L per frag.
    cut(store, frags=10)
    colony2_store = seeded()
    seed_tank(colony2_store, code="TINY-1", name="Tiny", volume_litres=100)
    with pytest.raises(ConflictError) as exc:
        propagation.cut_batch(
            colony2_store,
            ACTOR,
            code="BATCH-T",
            colony_code="MOTHER-1",
            keeper_code="ANA",
            grow_out_tank_code="TINY-1",
            frag_count=3,
            cut_on=DAY,
        )
    assert exc.value.code == "rack_full"
    seed_tank(
        colony2_store,
        code="FRESH-1",
        name="Fresh",
        salinity_class="fresh",
        temp_min_c=20,
        temp_max_c=28,
    )
    with pytest.raises(ConflictError) as exc:
        propagation.cut_batch(
            colony2_store,
            ACTOR,
            code="BATCH-F",
            colony_code="MOTHER-1",
            keeper_code="ANA",
            grow_out_tank_code="FRESH-1",
            frag_count=2,
            cut_on=DAY,
        )
    assert exc.value.code == "tank_fit"
    with pytest.raises(ValidationError):
        cut(store, code="BATCH-X", initial_size_cm=5, ready_size_cm=3)


def test_observations_growth_and_disease_override():
    store = seeded()
    cut(store)
    frag = propagation.list_frags(store, batch_code="BATCH-1")[0]
    observed = propagation.record_observation(
        store,
        ACTOR,
        frag["id"],
        keeper_code="ANA",
        size_cm=2.5,
        polyp_extension=4,
        observed_on="2023-08-13",
    )
    assert observed["status"] == "healing"
    assert observed["growth_mm_per_month"] == 15.0
    # Heavy tissue loss is disease whatever the keeper claimed.
    observed = propagation.record_observation(
        store,
        ACTOR,
        frag["id"],
        keeper_code="ANA",
        size_cm=2.4,
        tissue_loss_percent=60,
        health="thriving",
        observed_on=HEALED,
    )
    assert observed["last_health"] == "diseased"
    assert observed["status"] == "growing"
    with pytest.raises(ValidationError):
        propagation.record_observation(
            store,
            ACTOR,
            frag["id"],
            keeper_code="ANA",
            size_cm=2.4,
            observed_on="2023-08-20",
        )
    with pytest.raises(ValidationError):
        propagation.record_observation(
            store,
            ACTOR,
            frag["id"],
            keeper_code="ANA",
            size_cm=2.4,
            polyp_extension=9,
            observed_on=HEALED,
        )
    batch = propagation.get_batch(store, "BATCH-1", as_of=HEALED)
    assert batch["status"] == "grow-out"


def test_readiness_criteria_and_promotion():
    store = seeded()
    cut(store)
    # Too early, too small, unobserved: nothing promotes.
    result = propagation.mark_ready(
        store, ACTOR, batch_code="BATCH-1", as_of="2023-08-10"
    )
    assert result["promoted_count"] == 0
    assert len(result["blocked"]) == 4
    observe_all(store, size=2.5)  # healed but under ready size
    result = propagation.mark_ready(store, ACTOR, batch_code="BATCH-1", as_of=HEALED)
    assert result["promoted_count"] == 0
    assert "under ready size" in result["blocked"][0]["blockers"][0]
    observe_all(store, on="2023-09-07", size=3.4, polyp_extension=4)
    result = propagation.mark_ready(
        store, ACTOR, batch_code="BATCH-1", as_of="2023-09-07"
    )
    assert result["promoted_count"] == 4
    frags = propagation.list_frags(store, status="ready", as_of="2023-09-07")
    assert len(frags) == 4
    with pytest.raises(ConflictError) as exc:
        propagation.mark_ready(store, ACTOR, frag_id=frags[0]["id"], as_of="2023-09-07")
    assert exc.value.code == "no_change"
    with pytest.raises(ValidationError):
        propagation.mark_ready(store, ACTOR, as_of=HEALED)


def test_diseased_ready_frag_drops_back():
    store = seeded()
    cut(store)
    observe_all(store)
    propagation.mark_ready(store, ACTOR, batch_code="BATCH-1", as_of=HEALED)
    frag = propagation.list_frags(store, status="ready")[0]
    observed = propagation.record_observation(
        store,
        ACTOR,
        frag["id"],
        keeper_code="ANA",
        size_cm=3.5,
        tissue_loss_percent=80,
        observed_on="2023-08-25",
    )
    assert observed["status"] == "growing"
    assert observed["ready_eligible"] is False


def test_disposition_rules_and_batch_closure():
    store = seeded()
    cut(store)
    frags = propagation.list_frags(store, batch_code="BATCH-1")
    with pytest.raises(ConflictError) as exc:
        propagation.dispose_frag(
            store,
            ACTOR,
            frags[0]["id"],
            disposition="sold",
            keeper_code="ANA",
            disposed_on=DAY,
            price="25.00",
            recipient="City Aquatics",
        )
    assert exc.value.code == "frag_not_ready"
    with pytest.raises(ValidationError):
        propagation.dispose_frag(
            store,
            ACTOR,
            frags[0]["id"],
            disposition="dead",
            keeper_code="ANA",
            disposed_on=DAY,
        )
    observe_all(store)
    propagation.mark_ready(store, ACTOR, batch_code="BATCH-1", as_of=HEALED)
    with pytest.raises(ValidationError):
        propagation.dispose_frag(
            store,
            ACTOR,
            frags[0]["id"],
            disposition="sold",
            keeper_code="ANA",
            disposed_on=HEALED,
            recipient="City Aquatics",
        )
    sold = propagation.dispose_frag(
        store,
        ACTOR,
        frags[0]["id"],
        disposition="sold",
        keeper_code="ANA",
        disposed_on=HEALED,
        price="25.50",
        recipient="City Aquatics",
    )
    assert sold["sale_price_cents"] == 2550
    propagation.dispose_frag(
        store,
        ACTOR,
        frags[1]["id"],
        disposition="transferred",
        keeper_code="ANA",
        disposed_on=HEALED,
        recipient="Partner Aquarium",
    )
    propagation.dispose_frag(
        store,
        ACTOR,
        frags[2]["id"],
        disposition="dead",
        keeper_code="ANA",
        disposed_on=HEALED,
        reason="RTN overnight",
    )
    batch = propagation.get_batch(store, "BATCH-1", as_of=HEALED)
    assert batch["status"] == "grow-out"
    assert batch["revenue_cents"] == 2550
    assert batch["survival_percent"] == 66.7
    propagation.dispose_frag(
        store,
        ACTOR,
        frags[3]["id"],
        disposition="discarded",
        keeper_code="ANA",
        disposed_on=HEALED,
        reason="aiptasia on plug",
    )
    batch = propagation.get_batch(store, "BATCH-1", as_of=HEALED)
    assert batch["status"] == "closed"
    assert batch["closed_on"] == HEALED
    colony = propagation.get_colony(store, "MOTHER-1", as_of=HEALED)
    assert colony["frags_dispositioned"] == 2
    assert colony["frags_lost"] == 2
    assert colony["survival_percent"] == 50.0
    assert ops.domain_violations(store) == []
    with pytest.raises(ConflictError):
        propagation.dispose_frag(
            store,
            ACTOR,
            frags[0]["id"],
            disposition="dead",
            keeper_code="ANA",
            disposed_on=HEALED,
            reason="again",
        )


def test_retired_colony_cannot_be_cut():
    store = seeded()
    propagation.retire_colony(store, ACTOR, "MOTHER-1", reason="broodstock replaced")
    with pytest.raises(ConflictError) as exc:
        cut(store)
    assert exc.value.code == "colony_retired"
    with pytest.raises(ConflictError):
        propagation.retire_colony(store, ACTOR, "MOTHER-1", reason="again")


def test_due_observations_and_report():
    store = seeded()
    cut(store)
    assert propagation.due_observations(store, as_of="2023-08-10") == []
    due = propagation.due_observations(store, as_of="2023-09-01")
    assert len(due) == 4
    assert due[0]["overdue_days"] == 15
    observe_all(store, on="2023-09-01")
    assert propagation.due_observations(store, as_of="2023-09-01") == []
    propagation.mark_ready(store, ACTOR, batch_code="BATCH-1", as_of="2023-09-01")
    frag = propagation.list_frags(store, status="ready")[0]
    propagation.dispose_frag(
        store,
        ACTOR,
        frag["id"],
        disposition="sold",
        keeper_code="ANA",
        disposed_on="2023-09-02",
        price="40.00",
        recipient="Reef Shop",
    )
    report = propagation.propagation_report(store, as_of="2023-09-02", days=90)
    assert report["colonies"] == 1
    assert report["colonies_recovering"] == 1
    assert report["batches_cut"] == 1
    assert report["frags"] == 4
    assert report["ready_inventory"] == 3
    assert report["revenue_cents"] == 4000
    assert report["average_sale_cents"] == 4000
    assert report["by_species"][0]["species_code"] == "ACRO"
    assert report["mean_growth_mm_per_month"] is not None


def test_cli_coral_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef",
                "--visitor-capacity",
                "100",
            ]
        )
        == 0
    )
    for code, volume in (("REEF-1", "120000"), ("FRAG-1", "5000")):
        assert (
            main(
                base
                + [
                    "tank",
                    "create",
                    code,
                    "--exhibit",
                    "REEF",
                    "--name",
                    code,
                    "--volume-litres",
                    volume,
                    "--salinity-class",
                    "marine",
                    "--temp-min-c",
                    "23",
                    "--temp-max-c",
                    "27",
                    "--bioload-capacity-kg",
                    "250",
                ]
            )
            == 0
        )
    assert (
        main(
            base
            + [
                "species",
                "create",
                "ACRO",
                "--common-name",
                "Staghorn",
                "--scientific-name",
                "Acropora cervicornis",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "24",
                "--temp-max-c",
                "26",
                "--ph-min",
                "7.9",
                "--ph-max",
                "8.4",
                "--salinity-min-ppt",
                "30",
                "--salinity-max-ppt",
                "36",
                "--diet",
                "carnivore",
                "--temperament",
                "peaceful",
                "--adult-size-cm",
                "60",
                "--min-group-size",
                "1",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "specimen",
                "create",
                "ACRO-1",
                "--species",
                "ACRO",
                "--tank",
                "REEF-1",
                "--quantity",
                "1",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "keeper",
                "create",
                "ANA",
                "--name",
                "Ana",
                "--role",
                "keeper",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coral",
                "colony-create",
                "MOTHER-1",
                "--specimen",
                "ACRO-1",
                "--growth-form",
                "branching",
                "--enrolled-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coral",
                "cut",
                "BATCH-1",
                "--colony",
                "MOTHER-1",
                "--keeper",
                "ANA",
                "--grow-out-tank",
                "FRAG-1",
                "--frags",
                "2",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    assert main(base + ["coral", "frags", "--batch", "BATCH-1"]) == 0
    for frag_id in ("1", "2"):
        assert (
            main(
                base
                + [
                    "coral",
                    "observe",
                    frag_id,
                    "--keeper",
                    "ANA",
                    "--size-cm",
                    "3.5",
                    "--polyp-extension",
                    "4",
                    "--on",
                    HEALED,
                ]
            )
            == 0
        )
    assert (
        main(
            base
            + [
                "coral",
                "ready",
                "--batch",
                "BATCH-1",
                "--as-of",
                HEALED,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coral",
                "dispose",
                "1",
                "--disposition",
                "sold",
                "--keeper",
                "ANA",
                "--on",
                HEALED,
                "--price",
                "30.00",
                "--recipient",
                "Reef Shop",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert '"sale_price_cents": 3000' in out
    assert main(base + ["coral", "colonies", "--as-of", HEALED]) == 0
    assert main(base + ["coral", "batches", "--as-of", HEALED]) == 0
    assert main(base + ["coral", "due", "--as-of", HEALED]) == 0
    assert main(base + ["coral", "report", "--as-of", HEALED]) == 0
    assert main(base + ["coral", "colony-show", "NOPE"]) == 1
    assert main(base + ["validate"]) == 0


def test_migration_34_tables_exist():
    store = make_store()
    assert store.schema_version() >= 34
    for table in (
        "coral_colonies",
        "frag_batches",
        "frags",
        "frag_observations",
    ):
        assert store.table_exists(table)
