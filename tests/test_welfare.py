"""Welfare: behaviour ethogram, enrichment, five-domain assessments."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import specimens, welfare
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def _specimen(store, code="CLOWNS-1"):
    seed_tank(store)
    seed_species(store)
    return specimens.create_specimen(
        store,
        ACTOR,
        code=code,
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )


def test_shannon_diversity():
    assert welfare.shannon_diversity({}) == 0.0
    assert welfare.shannon_diversity({"swimming": 10}) == 0.0
    even = welfare.shannon_diversity({"a": 5, "b": 5})
    skewed = welfare.shannon_diversity({"a": 9, "b": 1})
    assert even > skewed > 0


def test_overall_and_grade():
    perfect = {d: 5 for d in welfare.DOMAINS}
    assert welfare.welfare_overall(perfect) == 5.0
    assert welfare.welfare_grade(5.0, perfect) == "A"
    poor = {d: 1 for d in welfare.DOMAINS}
    assert welfare.welfare_grade(welfare.welfare_overall(poor), poor) == "E"
    # One domain at 1 caps an otherwise good score at D.
    capped = dict(perfect, health=1)
    overall = welfare.welfare_overall(capped)
    assert overall >= 3.8
    assert welfare.welfare_grade(overall, capped) == "D"


def test_record_observation_and_summary_flags():
    store = make_store()
    _specimen(store)
    for _ in range(3):
        welfare.record_observation(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            behavior="stereotypy",
            duration_minutes=10,
            on="2023-07-01",
        )
    welfare.record_observation(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        behavior="feeding",
        on="2023-07-01",
    )
    summary = welfare.behavior_summary(store, "CLOWNS-1", days=7, as_of="2023-07-02")
    assert summary["observations"] == 4
    assert summary["stereotypy_percent"] == 75.0
    assert summary["status"] == "flagged"
    assert any("stereotypy" in f for f in summary["flags"])
    assert len(welfare.list_observations(store, behavior="stereotypy")) == 3
    with pytest.raises(ValidationError):
        welfare.record_observation(
            store, ACTOR, specimen_code="CLOWNS-1", behavior="dancing"
        )
    with pytest.raises(NotFoundError):
        welfare.record_observation(
            store, ACTOR, specimen_code="NOPE-1", behavior="feeding"
        )


def test_summary_no_observations():
    store = make_store()
    _specimen(store)
    summary = welfare.behavior_summary(store, "CLOWNS-1")
    assert summary["observations"] == 0
    assert summary["status"] == "flagged"


def test_enrichment_item_rotation():
    store = make_store()
    seed_tank(store)
    item = welfare.create_item(
        store,
        ACTOR,
        code="PUZZLE-1",
        name="Feeding puzzle",
        kind="food-puzzle",
        tank_code="REEF-1",
        rotation_days=7,
        introduced_on="2023-07-01",
    )
    assert item["next_rotation_on"] == "2023-07-08"
    due = welfare.list_items(store, rotation_due=True, as_of="2023-07-09")
    assert [i["code"] for i in due] == ["PUZZLE-1"]
    rotated = welfare.rotate_item(store, ACTOR, "PUZZLE-1", on="2023-07-09")
    assert rotated["next_rotation_on"] == "2023-07-16"
    assert welfare.list_items(store, rotation_due=True, as_of="2023-07-09") == []
    with pytest.raises(ConflictError):
        welfare.create_item(store, ACTOR, code="PUZZLE-1", name="dup", kind="toy")
    with pytest.raises(ValidationError):
        welfare.set_item_status(store, ACTOR, "PUZZLE-1", status="retired")
    welfare.set_item_status(
        store, ACTOR, "PUZZLE-1", status="retired", reason="chewed through"
    )
    with pytest.raises(ConflictError):
        welfare.rotate_item(store, ACTOR, "PUZZLE-1")


def test_enrichment_sessions():
    store = make_store()
    _specimen(store)
    welfare.create_item(
        store,
        ACTOR,
        code="KELP-1",
        name="Kelp forest",
        kind="structure",
        tank_code="REEF-1",
    )
    session = welfare.record_session(
        store,
        ACTOR,
        item_code="KELP-1",
        specimen_code="CLOWNS-1",
        engagement=4,
        duration_minutes=20,
    )
    assert session["tank_code"] == "REEF-1"
    item = welfare.get_item(store, "KELP-1")
    assert item["sessions"] == 1
    assert item["avg_engagement"] == 4.0
    with pytest.raises(ValidationError):
        welfare.record_session(
            store, ACTOR, item_code="KELP-1", engagement=0, outcome="engaged"
        )
    seed_tank(store, code="REEF-2")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-2",
        species_code="CLOWN",
        tank_code="REEF-2",
        quantity=2,
    )
    with pytest.raises(ConflictError):
        welfare.record_session(
            store,
            ACTOR,
            item_code="KELP-1",
            specimen_code="CLOWNS-2",
            engagement=3,
        )
    assert len(welfare.list_sessions(store, item_code="KELP-1")) == 1


def test_assessment_spawns_actions_for_low_domains():
    store = make_store()
    _specimen(store)
    result = welfare.assess_welfare(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        nutrition=4,
        environment=2,
        health=4,
        behavior=4,
        mental_state=4,
        on="2023-07-01",
        action_owner="ana",
    )
    assert result["low_domains"] == ["environment"]
    assert len(result["action_ids"]) == 1
    actions = welfare.list_actions(store, status="open")
    assert actions[0]["owner"] == "ana"
    assert actions[0]["due_on"] == "2023-07-15"
    done = welfare.set_action_status(
        store, ACTOR, actions[0]["id"], status="done", on="2023-07-10"
    )
    assert done["completed_on"] == "2023-07-10"
    with pytest.raises(ConflictError):
        welfare.set_action_status(store, ACTOR, actions[0]["id"], status="done")


def test_assessment_grade_sets_reassessment_date():
    store = make_store()
    _specimen(store)
    good = welfare.assess_welfare(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        nutrition=5,
        environment=5,
        health=5,
        behavior=5,
        mental_state=5,
        on="2023-07-01",
    )
    assert good["grade"] == "A"
    assert good["next_due_on"] == "2023-09-29"  # +90 days
    poor = welfare.assess_welfare(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        nutrition=1,
        environment=1,
        health=1,
        behavior=1,
        mental_state=1,
        on="2023-07-02",
    )
    assert poor["grade"] == "E"
    assert poor["next_due_on"] == "2023-07-09"  # +7 days
    assert len(poor["action_ids"]) == 5
    with pytest.raises(ValidationError):
        welfare.assess_welfare(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            nutrition=6,
            environment=5,
            health=5,
            behavior=5,
            mental_state=5,
        )


def test_overdue_assessments_and_actions():
    store = make_store()
    _specimen(store)
    overdue = welfare.overdue_assessments(store, as_of="2023-07-01")
    assert overdue[0]["reason"] == "never assessed"
    welfare.assess_welfare(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        nutrition=5,
        environment=5,
        health=5,
        behavior=5,
        mental_state=5,
        on="2023-01-01",
    )
    assert welfare.overdue_assessments(store, as_of="2023-02-01") == []
    overdue = welfare.overdue_assessments(store, as_of="2023-07-01")
    assert overdue[0]["reason"] == "reassessment overdue"
    action = welfare.add_action(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        title="Add hiding places",
        due_on="2023-06-01",
    )
    assert welfare.get_action(store, action["id"], as_of="2023-07-01")["overdue"]
    assert len(welfare.list_actions(store, overdue_only=True, as_of="2023-07-01")) == 1


def test_welfare_report():
    store = make_store()
    _specimen(store)
    welfare.record_observation(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        behavior="stereotypy",
        on="2023-07-01",
    )
    welfare.assess_welfare(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        nutrition=3,
        environment=3,
        health=3,
        behavior=3,
        mental_state=3,
        on="2023-07-01",
    )
    report = welfare.welfare_report(store, as_of="2023-07-02", days=7)
    assert report["assessments"] == 1
    assert report["grades"] == {"C": 1}
    assert report["domain_averages"]["overall"] == 3.0
    assert report["stereotypy_specimens"][0]["specimen_code"] == "CLOWNS-1"
    assert report["observations_in_window"] == 1


def test_welfare_cli(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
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
                "10",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "tank",
                "create",
                "REEF-1",
                "--exhibit",
                "REEF",
                "--name",
                "Main",
                "--volume-litres",
                "1000",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "23",
                "--temp-max-c",
                "27",
                "--bioload-capacity-kg",
                "50",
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
                "CLOWNS-1",
                "--species",
                "CLOWN",
                "--tank",
                "REEF-1",
                "--quantity",
                "2",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "welfare",
                "observe",
                "CLOWNS-1",
                "--behavior",
                "feeding",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "welfare",
                "assess",
                "CLOWNS-1",
                "--nutrition",
                "4",
                "--environment",
                "4",
                "--health",
                "5",
                "--behavior",
                "4",
                "--mental-state",
                "4",
            ]
        )
        == 0
    )
    assert main(base + ["--json", "welfare", "report"]) == 0
    out = capsys.readouterr().out
    assert "assessments" in out
