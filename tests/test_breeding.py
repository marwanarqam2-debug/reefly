"""Breeding: groups, spawning rest, cohorts, graduation."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import breeding, specimens
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seed_pair(store: Store) -> None:
    seed_tank(store)
    seed_tank(store, code="LARVAL-1", name="Larval system", volume_litres=2000)
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-M",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="male",
        quantity=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-F",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="female",
        quantity=1,
    )


def seed_group(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "PAIR-1",
        "species_code": "CLOWN",
        "tank_code": "REEF-1",
        "male_specimen_code": "CLOWN-M",
        "female_specimen_code": "CLOWN-F",
        "rest_days": 14,
        "started_on": "2023-06-01",
    }
    kwargs.update(overrides)
    return breeding.create_group(store, ACTOR, **kwargs)


def test_group_validation() -> None:
    store = make_store()
    seed_pair(store)
    group = seed_group(store)
    assert group["status"] == "conditioning"
    with pytest.raises(ConflictError) as exc:  # broodstock already used
        seed_group(store, code="PAIR-2")
    assert exc.value.code == "broodstock_busy"
    with pytest.raises(ValidationError):
        breeding.create_group(
            store,
            ACTOR,
            code="PAIR-3",
            species_code="CLOWN",
            tank_code="REEF-1",
        )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-J",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="unknown",
        life_stage="juvenile",
        quantity=6,
    )
    with pytest.raises(ConflictError) as exc:
        breeding.create_group(
            store,
            ACTOR,
            code="PAIR-4",
            species_code="CLOWN",
            tank_code="REEF-1",
            group_specimen_code="CLOWN-J",
        )
    assert exc.value.code == "specimen_too_young"
    with pytest.raises(ConflictError):
        breeding.set_group_status(store, ACTOR, "PAIR-1", "resting")
    breeding.set_group_status(store, ACTOR, "PAIR-1", "paired")
    assert breeding.list_groups(store, status="paired")


def test_spawning_rest_and_hatch() -> None:
    store = make_store()
    seed_pair(store)
    seed_group(store)
    with pytest.raises(ConflictError) as exc:
        breeding.record_spawning(store, ACTOR, "PAIR-1", spawned_on="2023-06-10")
    assert exc.value.code == "group_not_paired"
    breeding.set_group_status(store, ACTOR, "PAIR-1", "paired")
    spawn = breeding.record_spawning(
        store,
        ACTOR,
        "PAIR-1",
        spawned_on="2023-06-10",
        egg_count=400,
        fertilisation_percent=85,
        incubation_days=8,
    )
    assert spawn["expected_hatch_on"] == "2023-06-18"
    assert breeding.get_group(store, "PAIR-1")["status"] == "resting"
    summary = breeding.group_summary(store, "PAIR-1", on="2023-06-15")
    assert summary["rest_until"] == "2023-06-24"
    assert summary["rest_days_remaining"] == 9
    assert breeding.overdue_hatches(store, on="2023-06-20")[0]["days_overdue"] == 2
    with pytest.raises(ConflictError):
        breeding.hatch_spawning(
            store,
            ACTOR,
            int(spawn["id"]),
            larval_tank_code="LARVAL-1",
            initial_count=401,
            hatched_on="2023-06-18",
        )
    cohort = breeding.hatch_spawning(
        store,
        ACTOR,
        int(spawn["id"]),
        larval_tank_code="LARVAL-1",
        initial_count=300,
        hatched_on="2023-06-18",
    )
    assert cohort["stage"] == "larva"
    assert cohort["hatch_rate_percent"] == 75.0
    # Rest enforcement: re-pair and try to spawn too soon.
    breeding.set_group_status(store, ACTOR, "PAIR-1", "paired")
    with pytest.raises(ConflictError) as exc:
        breeding.record_spawning(store, ACTOR, "PAIR-1", spawned_on="2023-06-20")
    assert exc.value.code == "group_resting"
    second = breeding.record_spawning(
        store, ACTOR, "PAIR-1", spawned_on="2023-06-24", egg_count=100
    )
    failed = breeding.fail_spawning(
        store, ACTOR, int(second["id"]), reason="fungal infection"
    )
    assert failed["status"] == "failed"
    assert breeding.list_spawnings(store, status="hatched")


def test_cohort_stages_counts_and_graduation() -> None:
    store = make_store()
    seed_pair(store)
    seed_group(store)
    breeding.set_group_status(store, ACTOR, "PAIR-1", "paired")
    spawn = breeding.record_spawning(
        store,
        ACTOR,
        "PAIR-1",
        spawned_on="2023-06-10",
        egg_count=400,
        incubation_days=8,
    )
    cohort = breeding.hatch_spawning(
        store,
        ACTOR,
        int(spawn["id"]),
        larval_tank_code="LARVAL-1",
        initial_count=300,
        hatched_on="2023-06-18",
    )
    cid = int(cohort["id"])
    with pytest.raises(ConflictError):  # cannot skip fry
        breeding.advance_cohort(store, ACTOR, cid, stage="juvenile", on="2023-07-01")
    adjusted = breeding.adjust_cohort_count(
        store,
        ACTOR,
        cid,
        kind="mortality",
        quantity=60,
        on="2023-06-25",
        reason="first-feeding losses",
    )
    assert adjusted["current_count"] == 240
    assert adjusted["survival_percent"] == 80.0
    with pytest.raises(ConflictError):
        breeding.adjust_cohort_count(
            store, ACTOR, cid, kind="cull", quantity=999, reason="too many"
        )
    recount = breeding.adjust_cohort_count(
        store,
        ACTOR,
        cid,
        kind="recount",
        quantity=235,
        on="2023-06-26",
        reason="census",
    )
    assert recount["current_count"] == 235
    breeding.advance_cohort(store, ACTOR, cid, stage="fry", on="2023-07-05")
    with pytest.raises(ConflictError) as exc:
        breeding.graduate_cohort(
            store,
            ACTOR,
            cid,
            specimen_code="CLOWN-BRED",
            destination_tank_code="REEF-1",
            on="2023-07-06",
        )
    assert exc.value.code == "cohort_not_juvenile"
    breeding.advance_cohort(store, ACTOR, cid, stage="juvenile", on="2023-08-01")
    graduated = breeding.graduate_cohort(
        store,
        ACTOR,
        cid,
        specimen_code="CLOWN-BRED",
        destination_tank_code="REEF-1",
        quantity=100,
        on="2023-08-02",
    )
    assert graduated["current_count"] == 135
    assert graduated["specimen"]["quantity"] == 100
    assert graduated["specimen"]["life_stage"] == "juvenile"
    rest = breeding.graduate_cohort(
        store,
        ACTOR,
        cid,
        specimen_code="CLOWN-BRED-2",
        destination_tank_code="REEF-1",
        on="2023-08-03",
    )
    assert rest["stage"] == "graduated"
    assert rest["current_count"] == 0
    with pytest.raises(ConflictError):
        breeding.adjust_cohort_count(
            store, ACTOR, cid, kind="mortality", quantity=1, reason="late"
        )
    report = breeding.breeding_report(store, on="2023-08-10")
    assert report["by_species"]["CLOWN"]["hatched"] == 1
    assert report["cohorts_by_stage"]["graduated"]["cohorts"] == 1
    assert breeding.list_cohorts(store, stage="graduated")


def test_cohort_lost_and_group_retire() -> None:
    store = make_store()
    seed_pair(store)
    seed_group(store)
    breeding.set_group_status(store, ACTOR, "PAIR-1", "paired")
    spawn = breeding.record_spawning(
        store, ACTOR, "PAIR-1", spawned_on="2023-06-10", egg_count=50
    )
    cohort = breeding.hatch_spawning(
        store,
        ACTOR,
        int(spawn["id"]),
        larval_tank_code="LARVAL-1",
        initial_count=40,
        hatched_on="2023-06-17",
    )
    lost = breeding.adjust_cohort_count(
        store,
        ACTOR,
        int(cohort["id"]),
        kind="mortality",
        quantity=40,
        on="2023-06-20",
        reason="system crash",
    )
    assert lost["stage"] == "lost"
    with pytest.raises(ValidationError):
        breeding.set_group_status(store, ACTOR, "PAIR-1", "retired")
    retired = breeding.set_group_status(
        store, ACTOR, "PAIR-1", "retired", reason="pair split"
    )
    assert retired["status"] == "retired"


def test_breeding_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "reefly.db"

    def run(*argv: str) -> int:
        return main(["--db", str(db), "--actor", "ana", *argv])

    assert (
        run("exhibit", "create", "REEF", "--name", "Reef", "--visitor-capacity", "400")
        == 0
    )
    for code, vol in (("REEF-1", "120000"), ("LARVAL-1", "2000")):
        assert (
            run(
                "tank",
                "create",
                code,
                "--exhibit",
                "REEF",
                "--name",
                code,
                "--volume-litres",
                vol,
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "23",
                "--temp-max-c",
                "27",
                "--bioload-capacity-kg",
                "250",
            )
            == 0
        )
    assert (
        run(
            "species",
            "create",
            "CLOWN",
            "--common-name",
            "Clownfish",
            "--scientific-name",
            "Amphiprion ocellaris",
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
            "omnivore",
            "--temperament",
            "semi-aggressive",
            "--adult-size-cm",
            "11",
            "--min-group-size",
            "1",
        )
        == 0
    )
    assert (
        run(
            "specimen",
            "create",
            "CLOWN-M",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
            "--sex",
            "male",
        )
        == 0
    )
    assert (
        run(
            "specimen",
            "create",
            "CLOWN-F",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
            "--sex",
            "female",
        )
        == 0
    )
    assert (
        run(
            "breeding",
            "group",
            "PAIR-1",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
            "--male",
            "CLOWN-M",
            "--female",
            "CLOWN-F",
            "--rest-days",
            "14",
        )
        == 0
    )
    assert run("breeding", "groups") == 0
    assert run("breeding", "show", "PAIR-1") == 0
    assert run("breeding", "status", "PAIR-1", "paired") == 0
    assert (
        run(
            "breeding",
            "spawn",
            "PAIR-1",
            "--spawned-on",
            "2023-06-10",
            "--egg-count",
            "400",
            "--incubation-days",
            "8",
        )
        == 0
    )
    assert run("breeding", "spawnings") == 0
    assert (
        run(
            "breeding",
            "hatch",
            "1",
            "--larval-tank",
            "LARVAL-1",
            "--initial-count",
            "300",
            "--hatched-on",
            "2023-06-18",
        )
        == 0
    )
    assert run("cohort", "list") == 0
    assert run("cohort", "show", "1") == 0
    assert (
        run(
            "cohort",
            "adjust",
            "1",
            "--kind",
            "mortality",
            "--quantity",
            "50",
            "--reason",
            "losses",
        )
        == 0
    )
    assert run("cohort", "advance", "1", "--stage", "fry", "--on", "2023-07-05") == 0
    assert (
        run("cohort", "advance", "1", "--stage", "juvenile", "--on", "2023-08-01") == 0
    )
    assert (
        run(
            "cohort",
            "graduate",
            "1",
            "--specimen",
            "CLOWN-BRED",
            "--to",
            "REEF-1",
            "--on",
            "2023-08-02",
        )
        == 0
    )
    assert run("breeding", "overdue-hatches") == 0
    assert run("breeding", "report") == 0
    out = capsys.readouterr().out
    assert "PAIR-1" in out
