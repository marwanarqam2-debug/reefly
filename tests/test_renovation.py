"""Renovation: decant gates, phases, budget and recommissioning."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import cli, keepers, renovation, specimens, tanks, water
from reefly.errors import ConflictError, NotFoundError, ValidationError

START = "2026-08-01"


def seeded():
    store = make_store()
    seed_tank(store)  # REEF-1, the habitat being renovated
    seed_tank(store, code="HOLD-1", name="Holding One")
    seed_tank(store, code="HOLD-2", name="Holding Two")
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
    )
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben Keeper")
    renovation.create_project(
        store,
        ACTOR,
        code="REN-1",
        tank_code="REEF-1",
        title="Reef retheme",
        kind="retheme",
        budget="50000.00",
        planned_start_on=START,
        planned_end_on="2026-10-01",
    )
    return store


def planned(store):
    """Project with phases and a complete decant plan."""
    renovation.add_phase(
        store,
        ACTOR,
        "REN-1",
        seq=1,
        title="Catch and decant",
        kind="decant",
        owner_keeper_code="BEN",
        budget="2000.00",
        planned_start_on=START,
        planned_due_on="2026-08-05",
    )
    renovation.add_phase(
        store,
        ACTOR,
        "REN-1",
        seq=2,
        title="Strip rockwork",
        kind="works",
        depends_on_seq=1,
        budget="20000.00",
        planned_start_on="2026-08-06",
        planned_due_on="2026-08-20",
    )
    renovation.add_phase(
        store,
        ACTOR,
        "REN-1",
        seq=3,
        title="Cycle and prove water",
        kind="recommissioning",
        depends_on_seq=2,
        planned_due_on="2026-09-15",
    )
    renovation.add_phase(
        store,
        ACTOR,
        "REN-1",
        seq=4,
        title="Return animals",
        kind="restocking",
        depends_on_seq=3,
        planned_due_on="2026-09-20",
    )
    m1 = renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "HOLD-1")
    m2 = renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-2", "HOLD-1")
    return m1, m2


def decanted(store):
    m1, m2 = planned(store)
    renovation.start_decanting(store, ACTOR, "REN-1", on=START)
    phase1 = renovation.list_phases(store, "REN-1")[0]
    renovation.start_phase(store, ACTOR, phase1["id"], on=START)
    renovation.execute_decant(store, ACTOR, m1["id"], on="2026-08-02")
    renovation.execute_decant(store, ACTOR, m2["id"], on="2026-08-02")
    renovation.complete_phase(store, ACTOR, phase1["id"], on="2026-08-03")
    return m1, m2


def in_works(store):
    moves = decanted(store)
    renovation.start_works(store, ACTOR, "REN-1", on="2026-08-06")
    return moves


def recommissioning(store):
    moves = in_works(store)
    phase2 = renovation.list_phases(store, "REN-1")[1]
    renovation.start_phase(store, ACTOR, phase2["id"], on="2026-08-06")
    renovation.complete_phase(store, ACTOR, phase2["id"], on="2026-08-20")
    renovation.start_recommissioning(store, ACTOR, "REN-1", on="2026-08-21")
    return moves


def good_test(store, on="2026-08-25", **overrides):
    readings = {
        "temperature": 25.0,
        "ph": 8.1,
        "ammonia": 0.0,
        "nitrite": 0.0,
        "nitrate": 10.0,
        "salinity": 34.0,
        "dissolved_oxygen": 7.0,
    }
    readings.update(overrides)
    return water.record_test(store, ACTOR, "REEF-1", tested_on=on, **readings)


def restocking(store):
    moves = recommissioning(store)
    good_test(store)
    check = renovation.run_recommissioning_check(store, ACTOR, "REN-1", on="2026-08-26")
    assert check["outcome"] == "pass", check["failures"]
    renovation.start_restocking(store, ACTOR, "REN-1", on="2026-08-27")
    return moves


def test_project_creation_rules():
    store = seeded()
    project = renovation.get_project(store, "REN-1", as_of=START)
    assert project["status"] == "planned"
    assert project["budget_cents"] == 5_000_000
    assert project["residents_remaining"] == 3
    assert project["decant_total"] == 0
    with pytest.raises(ConflictError, match="already has live"):
        renovation.create_project(
            store,
            ACTOR,
            code="REN-2",
            tank_code="REEF-1",
            title="Second",
            planned_start_on=START,
        )
    with pytest.raises(ConflictError, match="already exists"):
        renovation.create_project(
            store,
            ACTOR,
            code="REN-1",
            tank_code="HOLD-1",
            title="Duplicate",
            planned_start_on=START,
        )
    with pytest.raises(ValidationError):
        renovation.create_project(
            store,
            ACTOR,
            code="REN-3",
            tank_code="HOLD-1",
            title="Backwards",
            planned_start_on="2026-08-10",
            planned_end_on="2026-08-01",
        )
    with pytest.raises(NotFoundError):
        renovation.get_project(store, "NOPE-1")
    tanks.set_tank_status(store, ACTOR, "HOLD-2", "decommissioned")
    with pytest.raises(ConflictError, match="decommissioned"):
        renovation.create_project(
            store,
            ACTOR,
            code="REN-4",
            tank_code="HOLD-2",
            title="Too late",
            planned_start_on=START,
        )
    listed = renovation.list_projects(store, live_only=True, as_of=START)
    assert [p["code"] for p in listed] == ["REN-1"]
    assert renovation.list_projects(store, status="complete") == []
    assert renovation.list_projects(store, tank_code="REEF-1")


def test_phase_rules_and_dependencies():
    store = seeded()
    planned(store)
    with pytest.raises(ConflictError, match="already has a phase"):
        renovation.add_phase(store, ACTOR, "REN-1", seq=1, title="Again")
    with pytest.raises(ValidationError, match="earlier phase"):
        renovation.add_phase(
            store, ACTOR, "REN-1", seq=5, title="Loop", depends_on_seq=5
        )
    with pytest.raises(NotFoundError, match="no phase 9"):
        renovation.add_phase(
            store, ACTOR, "REN-1", seq=10, title="Orphan", depends_on_seq=9
        )
    with pytest.raises(ConflictError, match="phase budgets"):
        renovation.add_phase(
            store,
            ACTOR,
            "REN-1",
            seq=5,
            title="Gold taps",
            budget="40000.00",
        )
    with pytest.raises(ValidationError):
        renovation.add_phase(
            store,
            ACTOR,
            "REN-1",
            seq=5,
            title="Backwards",
            planned_start_on="2026-09-10",
            planned_due_on="2026-09-01",
        )
    phases = renovation.list_phases(store, "REN-1")
    assert phases[1]["depends_on"]["seq"] == 1
    # A works phase cannot start while the project is still planned,
    # and its dependency is open anyway.
    with pytest.raises(ConflictError, match="runs while"):
        renovation.start_phase(store, ACTOR, phases[1]["id"], on=START)
    # Completing a phase that never started is refused.
    with pytest.raises(ConflictError, match="cannot become done"):
        renovation.complete_phase(store, ACTOR, phases[0]["id"], on=START)
    # Skipping needs a reason.
    with pytest.raises(ValidationError, match="needs a reason"):
        renovation.skip_phase(store, ACTOR, phases[0]["id"], reason="")
    with pytest.raises(NotFoundError):
        renovation.get_phase(store, 9999)
    overdue = renovation.overdue_phases(store, as_of="2026-08-10")
    assert [p["seq"] for p in overdue] == [1]
    assert overdue[0]["days_overdue"] == 5


def test_decant_plan_coverage_and_cumulative_holding():
    store = seeded()
    coverage = renovation.decant_coverage(store, "REN-1")
    assert coverage["complete"] is False
    assert coverage["uncovered"] == ["CLOWN-1", "CLOWN-2"]
    with pytest.raises(ConflictError, match="no decant plan"):
        renovation.start_decanting(store, ACTOR, "REN-1", on=START)
    with pytest.raises(ConflictError, match="cannot be the tank"):
        renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "REEF-1")
    move = renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "HOLD-1")
    with pytest.raises(ConflictError, match="already has a decant"):
        renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "HOLD-2")
    cancelled = renovation.cancel_decant_plan(
        store, ACTOR, move["id"], reason="better tank found"
    )
    assert cancelled["status"] == "cancelled"
    # A tiny holding tank cannot take both groups once the first is
    # promised to it, even though neither has moved yet.
    seed_tank(store, code="HOLD-S", name="Small Holding", bioload_capacity_kg=0.12)
    renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "HOLD-S")
    with pytest.raises(ConflictError, match="already promised"):
        renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-2", "HOLD-S")
    renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-2", "HOLD-1")
    assert renovation.decant_coverage(store, "REN-1")["complete"] is True
    with pytest.raises(NotFoundError):
        renovation.get_decant_move(store, 9999)


def test_works_refused_until_tank_empty():
    store = seeded()
    m1, m2 = planned(store)
    renovation.start_decanting(store, ACTOR, "REN-1", on=START)
    with pytest.raises(ConflictError, match="animals remain"):
        renovation.start_works(store, ACTOR, "REN-1", on="2026-08-04")
    renovation.execute_decant(store, ACTOR, m1["id"], on="2026-08-02")
    assert specimens.get_specimen(store, "CLOWN-1")["tank_code"] == "HOLD-1"
    with pytest.raises(ConflictError, match="animals remain"):
        renovation.start_works(store, ACTOR, "REN-1", on="2026-08-04")
    renovation.execute_decant(store, ACTOR, m2["id"], on="2026-08-03")
    project = renovation.start_works(store, ACTOR, "REN-1", on="2026-08-06")
    assert project["status"] == "works"
    assert tanks.get_tank(store, "REEF-1")["status"] == "maintenance"
    # The decant plan is closed once works begin.
    with pytest.raises(ConflictError, match="decant plan is closed"):
        renovation.plan_decant(store, ACTOR, "REN-1", "CLOWN-1", "HOLD-2")
    # Moves cannot be re-executed.
    with pytest.raises(ConflictError):
        renovation.execute_decant(store, ACTOR, m1["id"], on="2026-08-07")
    transfers = store.all("SELECT * FROM transfers WHERE specimen_code = 'CLOWN-1'")
    assert len(transfers) == 1
    assert "decant for renovation REN-1" in transfers[0]["reason"]


def test_costs_commitments_and_overrun_override():
    store = seeded()
    planned(store)
    phase2 = renovation.list_phases(store, "REN-1")[1]
    commitment = renovation.record_cost(
        store,
        ACTOR,
        "REN-1",
        entry_kind="committed",
        description="Rockwork contractor",
        amount="18000.00",
        category="contractor",
        phase_id=phase2["id"],
        incurred_on="2026-08-01",
        supplier="ReefWorks",
    )
    with pytest.raises(ConflictError, match="commitments would reach"):
        renovation.record_cost(
            store,
            ACTOR,
            "REN-1",
            entry_kind="committed",
            description="Too much",
            amount="40000.00",
        )
    renovation.record_cost(
        store,
        ACTOR,
        "REN-1",
        entry_kind="spent",
        description="First invoice",
        amount="10000.00",
        category="contractor",
        phase_id=phase2["id"],
        commitment_id=commitment["id"],
        incurred_on="2026-08-15",
    )
    with pytest.raises(ConflictError, match="spending against commitment"):
        renovation.record_cost(
            store,
            ACTOR,
            "REN-1",
            entry_kind="spent",
            description="Second invoice",
            amount="9000.00",
            commitment_id=commitment["id"],
        )
    with pytest.raises(ValidationError, match="only a spent entry"):
        renovation.record_cost(
            store,
            ACTOR,
            "REN-1",
            entry_kind="committed",
            description="Nonsense",
            amount="1.00",
            commitment_id=commitment["id"],
        )
    with pytest.raises(NotFoundError):
        renovation.record_cost(
            store,
            ACTOR,
            "REN-1",
            entry_kind="spent",
            description="Ghost",
            amount="1.00",
            commitment_id=9999,
        )
    project = renovation.get_project(store, "REN-1")
    assert project["committed_cents"] == 1_800_000
    assert project["spent_cents"] == 1_000_000
    assert project["spent_percent"] == 20.0
    phase = renovation.get_phase(store, phase2["id"])
    assert phase["spent_cents"] == 1_000_000
    # Spending past the whole budget needs an override reason.
    with pytest.raises(ConflictError, match="override reason"):
        renovation.record_cost(
            store,
            ACTOR,
            "REN-1",
            entry_kind="spent",
            description="Surprise",
            amount="45000.00",
        )
    renovation.record_cost(
        store,
        ACTOR,
        "REN-1",
        entry_kind="spent",
        description="Surprise",
        amount="45000.00",
        override_reason="structural damage found, board approved",
    )
    project = renovation.get_project(store, "REN-1")
    assert project["over_budget"] is True
    costs = renovation.list_costs(store, "REN-1", entry_kind="spent")
    assert len(costs) == 2


def test_recommissioning_gate_failures_then_pass():
    store = seeded()
    recommissioning(store)
    # No test since recommissioning began.
    check = renovation.run_recommissioning_check(store, ACTOR, "REN-1", on="2026-08-22")
    assert check["outcome"] == "fail"
    assert "no water test" in check["failures"]
    with pytest.raises(ConflictError, match="passing recommissioning"):
        renovation.start_restocking(store, ACTOR, "REN-1", on="2026-08-22")
    # Dirty water: ammonia and a temperature the clowns cannot take.
    good_test(store, on="2026-08-23", ammonia=0.2, temperature=28.0)
    check = renovation.run_recommissioning_check(store, ACTOR, "REN-1", on="2026-08-23")
    assert check["outcome"] == "fail"
    assert "ammonia" in check["failures"]
    assert "CLOWN" in check["failures"]
    # Missing measurements fail too.
    water.record_test(store, ACTOR, "REEF-1", tested_on="2026-08-24", temperature=25.0)
    check = renovation.run_recommissioning_check(store, ACTOR, "REN-1", on="2026-08-24")
    assert check["outcome"] == "fail"
    assert "not measured" in check["failures"]
    # Clean, complete, in-range water passes. The earlier critical
    # ammonia alert must be resolved by the clean test first.
    good_test(store, on="2026-08-25")
    check = renovation.run_recommissioning_check(store, ACTOR, "REN-1", on="2026-08-26")
    assert check["outcome"] == "pass", check["failures"]
    assert len(renovation.list_checks(store, "REN-1")) == 4
    # But a pass goes stale after a week.
    with pytest.raises(ConflictError, match="re-check"):
        renovation.start_restocking(store, ACTOR, "REN-1", on="2026-09-05")
    project = renovation.start_restocking(store, ACTOR, "REN-1", on="2026-08-27")
    assert project["status"] == "restocking"
    assert tanks.get_tank(store, "REEF-1")["status"] == "active"


def test_full_lifecycle_and_completion():
    store = seeded()
    m1, m2 = restocking(store)
    phase3 = renovation.list_phases(store, "REN-1")[2]
    phase4 = renovation.list_phases(store, "REN-1")[3]
    # Completion refuses while animals are still in holding.
    with pytest.raises(ConflictError, match="unreturned specimens"):
        renovation.complete_project(store, ACTOR, "REN-1", on="2026-08-28")
    renovation.return_decant(store, ACTOR, m1["id"], on="2026-08-28")
    renovation.return_decant(store, ACTOR, m2["id"], on="2026-08-28")
    assert specimens.get_specimen(store, "CLOWN-1")["tank_code"] == "REEF-1"
    renovation.skip_phase(
        store,
        ACTOR,
        phase3["id"],
        reason="water proven by the recommissioning check",
        on="2026-08-28",
    )
    renovation.start_phase(store, ACTOR, phase4["id"], on="2026-08-28")
    renovation.complete_phase(store, ACTOR, phase4["id"], on="2026-08-29")
    project = renovation.complete_project(store, ACTOR, "REN-1", on="2026-08-29")
    assert project["status"] == "complete"
    assert project["decant_returned"] == 2
    assert project["completed_on"] == "2026-08-29"
    report = renovation.renovation_report(store, as_of="2026-08-30")
    assert report["completed_projects"] == 1
    assert report["live_projects"] == []
    # A completed tank can host a new project.
    renovation.create_project(
        store,
        ACTOR,
        code="REN-9",
        tank_code="REEF-1",
        title="Next time",
        planned_start_on="2027-01-01",
    )


def test_completion_waiver_and_cancellation():
    store = seeded()
    m1, m2 = restocking(store)
    renovation.return_decant(store, ACTOR, m1["id"], on="2026-08-28")
    project = renovation.complete_project(
        store,
        ACTOR,
        "REN-1",
        on="2026-08-30",
        waiver_reason="CLOWN-2 stays in holding as a breeding pair",
    )
    assert project["status"] == "complete"
    assert project["waiver_reason"]
    move = renovation.get_decant_move(store, m2["id"])
    assert move["status"] == "waived"
    assert all(
        p["status"] in ("done", "skipped")
        for p in renovation.list_phases(store, "REN-1")
    )

    store = seeded()
    m1, m2 = decanted(store)
    result = renovation.cancel_project(
        store, ACTOR, "REN-1", reason="funding withdrawn", on="2026-08-10"
    )
    assert result["status"] == "cancelled"
    assert result["still_in_holding"] == 2
    with pytest.raises(ConflictError, match="cannot"):
        renovation.cancel_project(store, ACTOR, "REN-1", reason="again")
    report = renovation.renovation_report(store, as_of="2026-08-11")
    assert report["cancelled_projects"] == 1


def test_waive_decant_rules_and_report():
    store = seeded()
    m1, m2 = planned(store)
    # Cannot waive a planned move while the animal is still in the tank.
    with pytest.raises(ConflictError, match="still in"):
        renovation.waive_decant(store, ACTOR, m1["id"], reason="keep it")
    renovation.start_decanting(store, ACTOR, "REN-1", on=START)
    renovation.execute_decant(store, ACTOR, m1["id"], on="2026-08-02")
    waived = renovation.waive_decant(
        store, ACTOR, m1["id"], reason="permanent new home in HOLD-1"
    )
    assert waived["status"] == "waived"
    renovation.execute_decant(store, ACTOR, m2["id"], on="2026-08-02")
    renovation.start_works(store, ACTOR, "REN-1", on="2026-08-06")
    report = renovation.renovation_report(store, as_of="2026-08-25")
    assert report["projects_by_status"] == {"works": 1}
    assert report["animals_in_holding"] == 1
    assert report["total_budget_cents"] == 5_000_000
    assert report["overdue_phases"]
    live = report["live_projects"][0]
    assert live["code"] == "REN-1"
    assert live["residents_remaining"] == 0


def test_stage_transition_guards():
    store = seeded()
    with pytest.raises(ConflictError, match="can only move"):
        renovation.start_works(store, ACTOR, "REN-1", on=START)
    with pytest.raises(ConflictError, match="only a restocking"):
        renovation.complete_project(store, ACTOR, "REN-1", on=START)
    with pytest.raises(ConflictError, match="recommissioning checks run"):
        renovation.run_recommissioning_check(store, ACTOR, "REN-1", on=START)
    # Works phases still open block recommissioning.
    in_works(store)
    with pytest.raises(ConflictError, match="works phases still open"):
        renovation.start_recommissioning(store, ACTOR, "REN-1", on="2026-08-10")
    phase2 = renovation.list_phases(store, "REN-1")[1]
    renovation.start_phase(store, ACTOR, phase2["id"], on="2026-08-06")
    renovation.skip_phase(
        store,
        ACTOR,
        phase2["id"],
        reason="rockwork kept as-is",
        on="2026-08-07",
    )
    project = renovation.start_recommissioning(store, ACTOR, "REN-1", on="2026-08-08")
    assert project["status"] == "recommissioning"


def test_cli_renovation_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*argv):
        assert cli.main([*base, *argv]) == 0
        return capsys.readouterr().out

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef Gallery")
    for code in ("REEF-1", "HOLD-1"):
        run(
            "tank",
            "create",
            code,
            "--exhibit",
            "REEF",
            "--name",
            code,
            "--volume-litres",
            "10000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "50",
        )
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
        "peaceful",
        "--adult-size-cm",
        "11",
        "--min-group-size",
        "1",
    )
    run("specimen", "create", "CLOWN-1", "--species", "CLOWN", "--tank", "REEF-1")
    out = run(
        "renovation",
        "create",
        "REN-1",
        "--tank",
        "REEF-1",
        "--title",
        "Retheme",
        "--budget",
        "10000.00",
        "--planned-start-on",
        START,
        "--planned-end-on",
        "2026-09-01",
    )
    assert "REN-1" in out
    run(
        "renovation",
        "phase-add",
        "REN-1",
        "--seq",
        "1",
        "--title",
        "Decant",
        "--kind",
        "decant",
        "--planned-due-on",
        "2026-08-05",
    )
    run("renovation", "decant-plan", "REN-1", "CLOWN-1", "--holding-tank", "HOLD-1")
    assert "complete" in run("renovation", "decant-coverage", "REN-1")
    run("renovation", "start-decanting", "REN-1", "--on", START)
    run("renovation", "phase-start", "1", "--on", START)
    run("renovation", "decant-move", "1", "--on", "2026-08-02")
    run("renovation", "phase-done", "1", "--on", "2026-08-02")
    run("renovation", "start-works", "REN-1", "--on", "2026-08-03")
    run(
        "renovation",
        "cost",
        "REN-1",
        "--kind",
        "spent",
        "--description",
        "Paint",
        "--amount",
        "250.00",
        "--category",
        "materials",
    )
    assert "Paint" in run("renovation", "costs", "REN-1")
    run("renovation", "start-recommissioning", "REN-1", "--on", "2026-08-10")
    run(
        "water",
        "record",
        "REEF-1",
        "--temperature",
        "25",
        "--ph",
        "8.1",
        "--ammonia",
        "0",
        "--nitrite",
        "0",
        "--nitrate",
        "10",
        "--salinity",
        "34",
        "--dissolved-oxygen",
        "7",
    )
    out = run("renovation", "recommissioning-check", "REN-1")
    assert "pass" in out
    run("renovation", "start-restocking", "REN-1")
    run("renovation", "decant-return", "1")
    out = run("renovation", "complete", "REN-1")
    assert "complete" in out
    assert "REN-1" in run("renovation", "list")
    assert "REN-1" in run("renovation", "show", "REN-1")
    assert "completed_projects" in run("renovation", "report")
    assert "(none)" in run("renovation", "overdue-phases")
