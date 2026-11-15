"""Enrichment programme: approvals, rotation variety, care loop."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import enrichment, keepers, ops, specimens, welfare
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    seed_species(
        store,
        code="GOBY",
        common_name="Watchman Goby",
        scientific_name="Cryptocentrus cinctus",
        temperament="peaceful",
        adult_size_cm=8,
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on="2023-01-10",
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    for code, kind in (
        ("PUZZLE-1", "food-puzzle"),
        ("MIRROR-1", "visual"),
        ("SCENT-1", "scent"),
        ("TOY-1", "toy"),
    ):
        welfare.create_item(
            store,
            ACTOR,
            code=code,
            name=code.title(),
            kind=kind,
            tank_code="REEF-1",
            introduced_on="2023-07-01",
        )
        enrichment.approve_item(
            store,
            ACTOR,
            item_code=code,
            species_code="CLOWN",
            keeper_code="ANA",
            on=DAY,
        )
    enrichment.create_plan(
        store,
        ACTOR,
        code="PLAN-1",
        tank_code="REEF-1",
        name="Reef rotation",
        variety_window_days=7,
        min_kinds=3,
        min_avg_engagement=2.5,
        starts_on=DAY,
    )
    return store


def schedule(store, item="PUZZLE-1", on=DAY, plan="PLAN-1"):
    return enrichment.schedule_slot(
        store, ACTOR, plan, item_code=item, keeper_code="ANA", scheduled_on=on
    )


def test_approval_rules() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        enrichment.approve_item(
            store,
            ACTOR,
            item_code="PUZZLE-1",
            species_code="CLOWN",
            keeper_code="ANA",
        )
    assert exc.value.code == "already_approved"
    with pytest.raises(NotFoundError):
        enrichment.approve_item(
            store,
            ACTOR,
            item_code="PUZZLE-1",
            species_code="GHOST",
            keeper_code="ANA",
        )
    approval = enrichment.approve_item(
        store,
        ACTOR,
        item_code="PUZZLE-1",
        species_code="GOBY",
        keeper_code="BEN",
        conditions="supervised only",
    )
    assert approval["conditions"] == "supervised only"
    suspended = enrichment.suspend_approval(
        store,
        ACTOR,
        item_code="PUZZLE-1",
        species_code="GOBY",
        reason="goby stressed",
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(ConflictError):
        enrichment.suspend_approval(
            store,
            ACTOR,
            item_code="PUZZLE-1",
            species_code="GOBY",
            reason="again",
        )
    # Re-approval after suspension works.
    again = enrichment.approve_item(
        store, ACTOR, item_code="PUZZLE-1", species_code="GOBY", keeper_code="ANA"
    )
    assert again["status"] == "approved" and again["suspended_reason"] == ""
    assert len(enrichment.list_approvals(store, species_code="CLOWN")) == 4


def test_schedule_requires_approved_resident_species() -> None:
    store = seeded()
    welfare.create_item(
        store,
        ACTOR,
        code="LASER-1",
        name="Laser pointer",
        kind="visual",
        tank_code="REEF-1",
        introduced_on="2023-07-01",
    )
    with pytest.raises(ConflictError) as exc:
        schedule(store, item="LASER-1")
    assert exc.value.code == "item_not_approved"
    # Approved only for a species that does not live in the tank.
    enrichment.approve_item(
        store, ACTOR, item_code="LASER-1", species_code="GOBY", keeper_code="ANA"
    )
    with pytest.raises(ConflictError) as exc:
        schedule(store, item="LASER-1")
    assert exc.value.code == "item_not_approved"
    specimens.create_specimen(
        store,
        ACTOR,
        code="GOBY-1",
        species_code="GOBY",
        tank_code="REEF-1",
        acquired_on="2023-02-01",
    )
    slot = schedule(store, item="LASER-1")
    assert slot["status"] == "scheduled"
    assert ops.domain_violations(store) == []


def test_variety_window() -> None:
    store = seeded()
    schedule(store, on=DAY)
    with pytest.raises(ConflictError) as exc:
        schedule(store, on="2023-08-09")
    assert exc.value.code == "variety_window"
    # Exactly one window later is allowed; a different item any day.
    schedule(store, item="MIRROR-1", on="2023-08-04")
    later = schedule(store, on="2023-08-10")
    assert later["scheduled_on"] == "2023-08-10"
    with pytest.raises(ValidationError):
        schedule(store, item="SCENT-1", on="2023-08-01")
    assert ops.domain_violations(store) == []


def test_complete_slot_and_care_loop() -> None:
    store = seeded()
    slot = schedule(store)
    with pytest.raises(ValidationError):
        enrichment.complete_slot(
            store, ACTOR, slot["id"], keeper_code="ANA", engagement=0, on=DAY
        )
    with pytest.raises(ValidationError):
        enrichment.complete_slot(
            store,
            ACTOR,
            slot["id"],
            keeper_code="ANA",
            engagement=5,
            outcome="aggressive",
            on=DAY,
        )
    done = enrichment.complete_slot(
        store,
        ACTOR,
        slot["id"],
        keeper_code="ANA",
        engagement=4,
        outcome="engaged",
        specimen_code="CLOWNS-1",
        on=DAY,
    )
    assert done["status"] == "done" and done["response_score"] == 6
    assert done["session_id"] is not None
    state = enrichment.get_item_state(store, "PUZZLE-1", as_of=DAY)
    assert state["state"] == "needs-cleaning"
    # Not schedulable until cleaned, even outside the variety window.
    with pytest.raises(ConflictError) as exc:
        schedule(store, on="2023-08-20")
    assert exc.value.code == "item_not_available"
    cleaned = enrichment.item_care(
        store, ACTOR, "PUZZLE-1", kind="cleaning", keeper_code="BEN", on="2023-08-04"
    )
    assert cleaned["state"] == "available"
    schedule(store, on="2023-08-20")
    assert ops.domain_violations(store) == []


def test_repair_and_quarantine_states() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        enrichment.item_care(
            store, ACTOR, "TOY-1", kind="repair-flag", keeper_code="ANA", on=DAY
        )
    assert exc.value.code == "reason_required"
    flagged = enrichment.item_care(
        store,
        ACTOR,
        "TOY-1",
        kind="repair-flag",
        keeper_code="ANA",
        on=DAY,
        reason="cracked shell",
    )
    assert flagged["state"] == "in-repair"
    with pytest.raises(ConflictError):
        enrichment.item_care(
            store, ACTOR, "TOY-1", kind="cleaning", keeper_code="ANA", on=DAY
        )
    repaired = enrichment.item_care(
        store, ACTOR, "TOY-1", kind="repair-done", keeper_code="BEN", on="2023-08-06"
    )
    # Repair returns to needs-cleaning, never straight into a tank.
    assert repaired["state"] == "needs-cleaning"
    enrichment.item_care(
        store,
        ACTOR,
        "TOY-1",
        kind="quarantine",
        keeper_code="ANA",
        on="2023-08-06",
        reason="suspect contamination",
    )
    released = enrichment.item_care(
        store, ACTOR, "TOY-1", kind="release", keeper_code="BEN", on="2023-08-08"
    )
    assert released["state"] == "needs-cleaning"
    history = enrichment.get_item_state(store, "TOY-1")["care_history"]
    assert [row["kind"] for row in history] == [
        "release",
        "quarantine",
        "repair-done",
        "repair-flag",
    ]
    states = enrichment.list_item_states(store, state="needs-cleaning", as_of=DAY)
    assert [row["item_code"] for row in states] == ["TOY-1"]


def test_plan_status_and_skip() -> None:
    store = seeded()
    slot = schedule(store, on="2023-08-05")
    skipped = enrichment.skip_slot(
        store, ACTOR, slot["id"], reason="tank works", on="2023-08-05"
    )
    assert skipped["status"] == "skipped"
    future = schedule(store, item="MIRROR-1", on="2023-08-06")
    paused = enrichment.set_plan_status(
        store, ACTOR, "PLAN-1", "paused", reason="refurbishment", on=DAY
    )
    assert paused["status"] == "paused"
    assert enrichment.get_slot(store, future["id"])["status"] == "cancelled"
    with pytest.raises(ConflictError) as exc:
        schedule(store, item="SCENT-1", on="2023-08-07")
    assert exc.value.code == "plan_not_active"
    enrichment.set_plan_status(
        store, ACTOR, "PLAN-1", "active", reason="works done", on=DAY
    )
    schedule(store, item="SCENT-1", on="2023-08-07")
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = seeded()
    # One low-engagement session, then nothing scheduled.
    slot = schedule(store, on=DAY)
    enrichment.complete_slot(
        store,
        ACTOR,
        slot["id"],
        keeper_code="ANA",
        engagement=1,
        outcome="ignored",
        on=DAY,
    )
    due = enrichment.due_enrichment(store, as_of="2023-08-12")
    kinds = {row["kind"] for row in due}
    assert "plan-unscheduled" in kinds
    assert "variety-below-target" in kinds
    assert "engagement-below-target" in kinds
    assert "cleaning-stale" in kinds
    plan = enrichment.get_plan(store, "PLAN-1", as_of="2023-08-12")
    assert plan["window_kinds"] == 0  # session fell out of the window
    report = enrichment.enrichment_report(store, as_of="2023-08-12", days=30)
    assert report["done"] == 1 and report["avg_engagement"] == 1.0
    assert report["items_needs_cleaning"] == 1
    assert report["by_kind"][0]["kind"] == "food-puzzle"
    assert ops.domain_violations(store) == []


def test_variety_met_with_rotation() -> None:
    store = seeded()
    for offset, item in enumerate(("PUZZLE-1", "MIRROR-1", "SCENT-1")):
        slot = schedule(store, item=item, on=f"2023-08-0{3 + offset}")
        enrichment.complete_slot(
            store,
            ACTOR,
            slot["id"],
            keeper_code="ANA",
            engagement=4,
            on=f"2023-08-0{3 + offset}",
        )
        enrichment.item_care(
            store,
            ACTOR,
            item,
            kind="cleaning",
            keeper_code="BEN",
            on=f"2023-08-0{3 + offset}",
        )
    plan = enrichment.get_plan(store, "PLAN-1", as_of="2023-08-05")
    assert plan["window_kinds"] == 3 and plan["variety_met"] is True
    assert plan["engagement_met"] is True
    assert ops.domain_violations(store) == []


def test_enrichment_cli(tmp_path, capsys) -> None:
    db = str(tmp_path / "reefly.db")

    def run(*args: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *args])

    assert run("init") == 0
    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    assert (
        run(
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Main",
            "--volume-litres",
            "120000",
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
        )
        == 0
    )
    assert (
        run("specimen", "create", "CLOWNS-1", "--species", "CLOWN", "--tank", "REEF-1")
        == 0
    )
    assert run("keeper", "create", "ANA", "--name", "Ana") == 0
    assert (
        run(
            "welfare",
            "item-create",
            "PUZZLE-1",
            "--name",
            "Feeding puzzle",
            "--kind",
            "food-puzzle",
            "--tank",
            "REEF-1",
        )
        == 0
    )
    assert (
        run(
            "enrichment",
            "approve",
            "PUZZLE-1",
            "--species",
            "CLOWN",
            "--keeper",
            "ANA",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("enrichment", "approvals", "--species", "CLOWN") == 0
    assert (
        run(
            "enrichment",
            "plan-create",
            "PLAN-1",
            "--tank",
            "REEF-1",
            "--name",
            "Reef rotation",
            "--starts-on",
            DAY,
        )
        == 0
    )
    assert (
        run(
            "enrichment",
            "schedule",
            "PLAN-1",
            "--item",
            "PUZZLE-1",
            "--keeper",
            "ANA",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("enrichment", "slots", "--plan", "PLAN-1") == 0
    assert (
        run(
            "enrichment",
            "complete",
            "1",
            "--keeper",
            "ANA",
            "--engagement",
            "4",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("enrichment", "item-states", "--state", "needs-cleaning") == 0
    assert (
        run(
            "enrichment",
            "care",
            "PUZZLE-1",
            "--kind",
            "cleaning",
            "--keeper",
            "ANA",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("enrichment", "plans", "--as-of", DAY) == 0
    assert run("enrichment", "plan-show", "PLAN-1", "--as-of", DAY) == 0
    assert run("enrichment", "due", "--as-of", DAY) == 0
    assert run("enrichment", "report", "--as-of", DAY) == 0
    assert run("enrichment", "plan-show", "NOPE") == 1
    capsys.readouterr()
