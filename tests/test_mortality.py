"""Mortality review: classification floors, necropsy, four eyes."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import health, keepers, mortality, ops, specimens, water
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seeded() -> Store:
    store = make_store()
    seed_tank(store)
    seed_species(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="VET", name="Vera", role="vet-tech")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=10,
    )
    return store


def death_id(store: Store, **kwargs: object) -> int:
    specimens.record_death(store, ACTOR, "CLOWNS-A", **kwargs)  # type: ignore[arg-type]
    row = store.one("SELECT MAX(id) AS id FROM mortality_records")
    assert row is not None
    return int(row["id"])


def test_migration_56_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 56
    assert store.table_exists("mortality_reviews")


def test_expected_death_full_walk_and_preventive_task() -> None:
    store = seeded()
    mid = death_id(
        store,
        quantity=1,
        died_on="2026-01-10",
        cause="old age",
        necropsy="senescent changes",
    )
    review = mortality.open_review(
        store,
        ACTOR,
        code="MR-1",
        mortality_id=mid,
        reviewer_code="EVE",
        opened_on="2026-01-11",
    )
    assert review["classification"] == "expected"
    assert review["due_on"] == "2026-02-10"
    assert review["tank_code"] == "REEF-1"
    assert review["cluster_deaths_14d"] == 1
    # Expected cases may conclude straight from triaged.
    mortality.triage(store, ACTOR, "MR-1")
    done = mortality.conclude(
        store,
        ACTOR,
        "MR-1",
        cause_category="senescence",
        findings="age-related decline confirmed",
        concluded_by="EVE",
        preventive_action="review senior diet",
        action_owner="ANA",
        action_due_on="2026-02-01",
        concluded_on="2026-01-20",
    )
    assert done["status"] == "concluded"
    assert done["preventive_task_id"] is not None
    task = store.one(
        "SELECT * FROM keeper_tasks WHERE id = ?", (done["preventive_task_id"],)
    )
    assert task is not None
    assert task["keeper_code"] == "ANA"
    assert task["tank_code"] == "REEF-1"
    assert "senior diet" in task["title"]
    assert ops.domain_violations(store) == []


def test_classification_floor_for_unexplained_and_threatened() -> None:
    store = seeded()
    seed_species(
        store,
        code="TURTLE",
        common_name="Hawksbill",
        scientific_name="Eretmochelys imbricata",
        min_group_size=1,
        conservation_status="critically-endangered",
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TURTLE-1",
        species_code="TURTLE",
        tank_code="REEF-1",
        quantity=1,
    )
    specimens.record_death(
        store,
        ACTOR,
        "TURTLE-1",
        died_on="2026-01-10",
        cause="entanglement",
        necropsy="line marks",
    )
    row = store.one("SELECT MAX(id) AS id FROM mortality_records")
    assert row is not None
    with pytest.raises(ValidationError) as exc:
        mortality.open_review(
            store,
            ACTOR,
            code="MR-T",
            mortality_id=int(row["id"]),
            reviewer_code="ANA",
            classification="expected",
            opened_on="2026-01-11",
        )
    assert exc.value.code == "classification_below_floor"
    review = mortality.open_review(
        store,
        ACTOR,
        code="MR-T",
        mortality_id=int(row["id"]),
        reviewer_code="ANA",
        opened_on="2026-01-11",
    )
    assert review["classification"] == "unexpected"
    assert review["tank_code"] is None  # sole animal: tank cleared


def test_cluster_floor_necropsy_and_four_eyes() -> None:
    store = seeded()
    health.record_check(
        store, ACTOR, "CLOWNS-A", condition="poor", checked_on="2026-01-05"
    )
    water.record_test(store, ACTOR, "REEF-1", tested_on="2026-01-09", ammonia=0.5)
    mid = death_id(store, quantity=3, died_on="2026-01-10")
    review = mortality.open_review(
        store,
        ACTOR,
        code="MR-C",
        mortality_id=mid,
        reviewer_code="EVE",
        opened_on="2026-01-10",
    )
    assert review["classification"] == "suspicious"
    assert review["cluster_deaths_14d"] == 3
    assert review["due_on"] == "2026-01-17"
    assert review["last_health_condition"] == "poor"
    assert review["open_water_alerts"] >= 1
    mortality.triage(store, ACTOR, "MR-C")
    # Suspicious cases must investigate before concluding.
    with pytest.raises(ConflictError) as exc:
        mortality.conclude(
            store,
            ACTOR,
            "MR-C",
            cause_category="disease",
            findings="x",
            concluded_by="ANA",
            concluded_on="2026-01-12",
        )
    assert exc.value.code == "invalid_transition"
    mortality.investigate(store, ACTOR, "MR-C")
    with pytest.raises(ConflictError) as exc:
        mortality.conclude(
            store,
            ACTOR,
            "MR-C",
            cause_category="disease",
            findings="x",
            concluded_by="ANA",
            concluded_on="2026-01-12",
        )
    assert exc.value.code == "necropsy_required"
    # A plain keeper cannot record necropsy findings.
    with pytest.raises(ConflictError) as exc:
        mortality.record_necropsy(
            store,
            ACTOR,
            "MR-C",
            findings="gill lesions",
            performed_by="EVE",
            performed_on="2026-01-11",
        )
    assert exc.value.code == "necropsy_role_required"
    mortality.record_necropsy(
        store,
        ACTOR,
        "MR-C",
        findings="gill lesions, bacterial culture sent",
        performed_by="VET",
        performed_on="2026-01-11",
    )
    legacy = store.one("SELECT necropsy FROM mortality_records WHERE id = ?", (mid,))
    assert legacy is not None and "gill lesions" in legacy["necropsy"]
    # Four eyes: the reviewer cannot conclude their own suspicious case.
    with pytest.raises(ConflictError) as exc:
        mortality.conclude(
            store,
            ACTOR,
            "MR-C",
            cause_category="unknown",
            findings="inconclusive",
            concluded_by="EVE",
            concluded_on="2026-01-12",
        )
    assert exc.value.code == "four_eyes_required"
    # Unknown cause on a suspicious case needs a preventive action.
    with pytest.raises(ValidationError) as exc:
        mortality.conclude(
            store,
            ACTOR,
            "MR-C",
            cause_category="unknown",
            findings="inconclusive",
            concluded_by="ANA",
            concluded_on="2026-01-12",
        )
    assert exc.value.code == "preventive_action_required"
    done = mortality.conclude(
        store,
        ACTOR,
        "MR-C",
        cause_category="unknown",
        findings="inconclusive; cultures negative",
        concluded_by="ANA",
        preventive_action="quarantine new arrivals 30 days",
        concluded_on="2026-01-12",
    )
    assert done["status"] == "concluded"
    assert ops.domain_violations(store) == []


def test_opening_guards() -> None:
    store = seeded()
    mid = death_id(store, quantity=1, died_on="2026-01-10", cause="x", necropsy="y")
    with pytest.raises(NotFoundError):
        mortality.open_review(
            store, ACTOR, code="MR-X", mortality_id=999, reviewer_code="ANA"
        )
    with pytest.raises(ValidationError):
        mortality.open_review(
            store,
            ACTOR,
            code="MR-X",
            mortality_id=mid,
            reviewer_code="ANA",
            opened_on="2026-01-09",
        )
    mortality.open_review(
        store,
        ACTOR,
        code="MR-1",
        mortality_id=mid,
        reviewer_code="ANA",
        opened_on="2026-01-11",
    )
    with pytest.raises(ConflictError) as exc:
        mortality.open_review(
            store, ACTOR, code="MR-1", mortality_id=mid, reviewer_code="ANA"
        )
    assert exc.value.code == "duplicate"
    with pytest.raises(ConflictError) as exc:
        mortality.open_review(
            store, ACTOR, code="MR-2", mortality_id=mid, reviewer_code="ANA"
        )
    assert exc.value.code == "mortality_already_reviewed"
    with pytest.raises(NotFoundError):
        mortality.get_review(store, "MR-NOPE")


def test_triage_raise_pulls_due_in_and_escalation() -> None:
    store = seeded()
    mid = death_id(store, quantity=1, died_on="2026-01-10")
    review = mortality.open_review(
        store,
        ACTOR,
        code="MR-1",
        mortality_id=mid,
        reviewer_code="EVE",
        opened_on="2026-01-10",
    )
    assert review["classification"] == "unexpected"  # no cause/necropsy
    assert review["due_on"] == "2026-01-24"
    with pytest.raises(ValidationError):
        mortality.triage(store, ACTOR, "MR-1", classification="expected")
    triaged = mortality.triage(
        store, ACTOR, "MR-1", classification="infectious-suspected"
    )
    assert triaged["due_on"] == "2026-01-13"
    escalated = mortality.escalate(
        store,
        ACTOR,
        "MR-1",
        reason="second tank affected",
        escalated_on="2026-01-12",
    )
    assert escalated["status"] == "escalated"
    assert escalated["escalation_count"] == 1
    assert escalated["due_on"] == "2026-01-13"
    back = mortality.investigate(store, ACTOR, "MR-1")
    assert back["status"] == "investigating"
    with pytest.raises(ConflictError):
        mortality.triage(store, ACTOR, "MR-1")


def test_due_unreviewed_clusters_and_report() -> None:
    store = seeded()
    first = death_id(store, quantity=2, died_on="2026-01-02")
    death_id(store, quantity=2, died_on="2026-01-10", cause="x", necropsy="y")
    mortality.open_review(
        store,
        ACTOR,
        code="MR-1",
        mortality_id=first,
        reviewer_code="EVE",
        opened_on="2026-01-03",
    )
    backlog = mortality.unreviewed(store, as_of="2026-01-20")
    assert len(backlog) == 1
    assert backlog[0]["age_days"] == 10
    assert backlog[0]["cluster_deaths_14d"] == 4
    assert backlog[0]["classification_floor"] == "suspicious"
    due = mortality.due(store, as_of="2026-01-20")
    assert [r["code"] for r in due] == ["MR-1"]
    assert due[0]["days_overdue"] == 3  # unexpected: opened +14d
    found = mortality.clusters(store, as_of="2026-01-15")
    assert len(found) == 1
    assert found[0]["species_code"] == "CLOWN"
    assert found[0]["deaths"] == 4
    report = mortality.report(store, as_of="2026-01-20")
    assert report["reviews"] == 1
    assert report["deaths_recorded"] == 4
    assert report["deaths_reviewed"] == 2
    assert report["unreviewed_records"] == 1
    assert report["overdue_live"] == 1
    assert report["by_classification"]["unexpected"] == 1
    listed = mortality.list_reviews(store, status="open", species_code="CLOWN")
    assert [r["code"] for r in listed] == ["MR-1"]


def test_conclude_action_task_guards() -> None:
    store = seeded()
    mid = death_id(store, quantity=1, died_on="2026-01-10", cause="x", necropsy="y")
    mortality.open_review(
        store,
        ACTOR,
        code="MR-1",
        mortality_id=mid,
        reviewer_code="EVE",
        opened_on="2026-01-11",
    )
    mortality.triage(store, ACTOR, "MR-1")
    with pytest.raises(ValidationError) as exc:
        mortality.conclude(
            store,
            ACTOR,
            "MR-1",
            cause_category="trauma",
            findings="x",
            concluded_by="EVE",
            preventive_action="pad the intake",
            action_owner="ANA",
            concluded_on="2026-01-12",
        )
    assert exc.value.code == "action_task_incomplete"
    with pytest.raises(ValidationError):
        mortality.conclude(
            store,
            ACTOR,
            "MR-1",
            cause_category="trauma",
            findings="x",
            concluded_by="EVE",
            action_owner="ANA",
            action_due_on="2026-02-01",
            concluded_on="2026-01-12",
        )


def test_cli_mortality_round_trip(capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from reefly.cli import main

    store = seeded()
    mid = death_id(store, quantity=1, died_on="2026-01-10", cause="x", necropsy="y")
    store.close()
    # Rebuild on disk through the CLI helpers used elsewhere: use a
    # fresh file database seeded via domain calls.
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "r.db")
        file_store = Store(db)
        seed_tank(file_store)
        seed_species(file_store)
        keepers.create_keeper(file_store, ACTOR, code="EVE", name="Eve", role="keeper")
        specimens.create_specimen(
            file_store,
            ACTOR,
            code="CLOWNS-A",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=4,
        )
        specimens.record_death(
            file_store,
            ACTOR,
            "CLOWNS-A",
            died_on="2026-01-10",
            cause="x",
            necropsy="y",
        )
        file_store.close()
        assert mid >= 1
        rc = main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "mortality",
                "open",
                "MR-1",
                "--mortality-id",
                "1",
                "--reviewer",
                "EVE",
                "--opened-on",
                "2026-01-11",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["classification"] == "expected"
        rc = main(["--db", db, "--actor", ACTOR, "mortality", "report"])
        assert rc == 0
        assert "reviews" in capsys.readouterr().out
        rc = main(["--db", db, "--actor", ACTOR, "mortality", "unreviewed"])
        assert rc == 0
        capsys.readouterr()
