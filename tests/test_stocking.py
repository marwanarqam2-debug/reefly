"""What-if stocking simulator: projection, findings, decisions."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import ops, species, specimens, stocking
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)  # REEF-1 marine 23-27C, 250 kg
    seed_species(store)  # CLOWN semi-aggressive, min group 2
    seed_species(
        store,
        code="TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        temperament="peaceful",
        adult_size_cm=30,
        min_group_size=1,
        bioload_kg=0.4,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=6,
        acquired_on=day(-90),
    )
    return store


def scenario(store, code="PLAN-A"):  # type: ignore[no-untyped-def]
    return stocking.create_scenario(
        store, ACTOR, code=code, tank_code="REEF-1", title="Add tangs"
    )


def test_migration_65_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 65
    for table in ("stocking_scenarios", "stocking_changes", "stocking_findings"):
        assert store.table_exists(table)


def test_migration_65_upgrades_a_64_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (64)")
    for version, sql in MIGRATIONS:
        if version <= 64:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as store:
        assert store.schema_version() >= 65
        assert store.table_exists("stocking_scenarios")


def test_simulate_ok_projection_saves_nothing() -> None:
    store = seeded()
    result = stocking.simulate(store, "REEF-1", [("TANG", "add", 3)])
    assert result["verdict"] == "ok"
    assert result["projected_count"] == 9
    assert result["current_bioload_kg"] == pytest.approx(0.3)
    assert result["projected_bioload_kg"] == pytest.approx(1.5)
    assert result["windows"]["temperature_c"] == [24.0, 26.0]
    assert stocking.list_scenarios(store) == []
    # Residents untouched by the simulation.
    assert specimens.get_specimen(store, "CLOWNS-1")["quantity"] == 6


def test_simulate_blockers_capacity_group_incompatible_window() -> None:
    store = seeded()
    seed_species(
        store,
        code="SHARK",
        common_name="Blacktip Reef Shark",
        scientific_name="Carcharhinus melanopterus",
        temperament="aggressive",
        adult_size_cm=160,
        min_group_size=1,
        bioload_kg=30,
        temp_min_c=24,
        temp_max_c=27,
    )
    species.add_incompatibility(store, ACTOR, "SHARK", "CLOWN", reason="predation")
    result = stocking.simulate(store, "REEF-1", [("SHARK", "add", 10)])
    kinds = {f["kind"] for f in result["findings"] if f["severity"] == "blocker"}
    assert result["verdict"] == "blocked"
    assert "bioload-over-capacity" in kinds
    assert "incompatible" in kinds

    result = stocking.simulate(store, "REEF-1", [("CLOWN", "remove", 5)])
    assert any(f["kind"] == "min-group-size" for f in result["findings"])

    result = stocking.simulate(store, "REEF-1", [("TANG", "remove", 2)])
    assert any(f["kind"] == "remove-exceeds-held" for f in result["findings"])

    seed_species(
        store,
        code="COD",
        common_name="Atlantic Cod",
        scientific_name="Gadus morhua",
        temp_min_c=23,
        temp_max_c=23.5,
        min_group_size=1,
    )
    result = stocking.simulate(store, "REEF-1", [("COD", "add", 2)])
    assert any(f["kind"] == "parameter-window-empty" for f in result["findings"])


def test_simulate_warnings_temperament_threatened_tight() -> None:
    store = seeded()
    seed_species(
        store,
        code="GROUPER",
        common_name="Goliath Grouper",
        scientific_name="Epinephelus itajara",
        temperament="aggressive",
        conservation_status="vulnerable",
        adult_size_cm=200,
        min_group_size=1,
        bioload_kg=40,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TANGS-1",
        species_code="TANG",
        tank_code="REEF-1",
        quantity=2,
        acquired_on=day(-30),
    )
    result = stocking.simulate(store, "REEF-1", [("GROUPER", "add", 6)])
    kinds = {f["kind"] for f in result["findings"]}
    assert result["verdict"] == "caution"
    assert "temperament-mix" in kinds
    assert "aggressive-conspecifics" in kinds
    assert "threatened-species" in kinds
    assert "bioload-tight" in kinds


def test_scenario_lifecycle_and_stale_snapshot() -> None:
    store = seeded()
    scenario(store)
    stocking.add_change(store, ACTOR, "PLAN-A", "TANG", "add", 2)
    merged = stocking.add_change(store, ACTOR, "PLAN-A", "TANG", "add", 1)
    assert merged["changes"][0]["quantity"] == 3
    evaluated = stocking.evaluate_scenario(store, ACTOR, "PLAN-A")
    assert evaluated["status"] == "evaluated"
    assert evaluated["verdict"] == "ok"
    # Editing drops it back to draft with the snapshot cleared.
    edited = stocking.add_change(store, ACTOR, "PLAN-A", "CLOWN", "remove", 2)
    assert edited["status"] == "draft"
    assert edited["verdict"] is None
    assert edited["findings"] == []
    with pytest.raises(ConflictError):
        stocking.decide_scenario(store, ACTOR, "PLAN-A", "approved")
    stocking.remove_change(store, ACTOR, "PLAN-A", "CLOWN", "remove")
    stocking.evaluate_scenario(store, ACTOR, "PLAN-A")
    approved = stocking.decide_scenario(store, ACTOR, "PLAN-A", "approved")
    assert approved["status"] == "approved"
    assert approved["decided_by"] == ACTOR
    with pytest.raises(ConflictError):
        stocking.add_change(store, ACTOR, "PLAN-A", "TANG", "add", 1)
    archived = stocking.archive_scenario(store, ACTOR, "PLAN-A")
    assert archived["status"] == "archived"


def test_decide_blocked_and_caution_rules() -> None:
    store = seeded()
    scenario(store, "PLAN-BIG")
    stocking.add_change(store, ACTOR, "PLAN-BIG", "TANG", "add", 1000)
    assert stocking.evaluate_scenario(store, ACTOR, "PLAN-BIG")["verdict"] == "blocked"
    with pytest.raises(ConflictError) as exc:
        stocking.decide_scenario(store, ACTOR, "PLAN-BIG", "approved")
    assert exc.value.code == "scenario_blocked"
    with pytest.raises(ValidationError):
        stocking.decide_scenario(store, ACTOR, "PLAN-BIG", "rejected")
    rejected = stocking.decide_scenario(
        store, ACTOR, "PLAN-BIG", "rejected", reason="far over capacity"
    )
    assert rejected["decision_reason"] == "far over capacity"

    seed_species(
        store,
        code="EEL",
        common_name="Moray Eel",
        scientific_name="Muraena helena",
        temperament="territorial",
        min_group_size=1,
    )
    seed_species(
        store,
        code="OCTO",
        common_name="Common Octopus",
        scientific_name="Octopus vulgaris",
        temperament="territorial",
        min_group_size=1,
    )
    scenario(store, "PLAN-CAUTION")
    stocking.add_change(store, ACTOR, "PLAN-CAUTION", "EEL", "add", 1)
    stocking.add_change(store, ACTOR, "PLAN-CAUTION", "OCTO", "add", 1)
    evaluated = stocking.evaluate_scenario(store, ACTOR, "PLAN-CAUTION")
    assert evaluated["verdict"] == "caution"
    with pytest.raises(ValidationError):
        stocking.decide_scenario(store, ACTOR, "PLAN-CAUTION", "approved")
    approved = stocking.decide_scenario(
        store,
        ACTOR,
        "PLAN-CAUTION",
        "approved",
        reason="separate rockwork territories at opposite ends",
    )
    assert approved["status"] == "approved"


def test_compare_list_report_and_errors() -> None:
    store = seeded()
    scenario(store, "PLAN-A")
    stocking.add_change(store, ACTOR, "PLAN-A", "TANG", "add", 2)
    scenario(store, "PLAN-B")
    stocking.add_change(store, ACTOR, "PLAN-B", "TANG", "add", 5)
    with pytest.raises(ConflictError):
        stocking.compare_scenarios(store, "PLAN-A", "PLAN-B")
    stocking.evaluate_scenario(store, ACTOR, "PLAN-A")
    stocking.evaluate_scenario(store, ACTOR, "PLAN-B")
    compared = stocking.compare_scenarios(store, "PLAN-A", "PLAN-B")
    assert compared["count_delta"] == 3
    assert compared["bioload_delta_kg"] == pytest.approx(1.2)
    assert len(stocking.list_scenarios(store, verdict="ok")) == 2
    report = stocking.stocking_report(store)
    assert report["scenarios"] == 2
    assert set(report["awaiting_decision"]) == {"PLAN-A", "PLAN-B"}
    with pytest.raises(NotFoundError):
        stocking.get_scenario(store, "NOPE-1")
    with pytest.raises(ConflictError):
        scenario(store, "PLAN-A")
    empty = scenario(store, "PLAN-EMPTY")
    assert empty["status"] == "draft"
    with pytest.raises(ConflictError):
        stocking.evaluate_scenario(store, ACTOR, "PLAN-EMPTY")
    with pytest.raises(NotFoundError):
        stocking.remove_change(store, ACTOR, "PLAN-EMPTY", "TANG", "add")


def test_ops_invariants_hold_and_catch_tampering() -> None:
    store = seeded()
    scenario(store)
    stocking.add_change(store, ACTOR, "PLAN-A", "TANG", "add", 2)
    stocking.evaluate_scenario(store, ACTOR, "PLAN-A")
    assert ops.domain_violations(store) == []
    store.conn.execute(
        "UPDATE stocking_scenarios SET verdict = 'blocked' WHERE code = 'PLAN-A'"
    )
    violations = ops.domain_violations(store)
    assert any("stocking scenario" in v for v in violations)


def test_cli_stocking_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str) -> dict:
        assert main([*base, *argv]) == 0
        return json.loads(capsys.readouterr().out)

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef", "--visitor-capacity", "100")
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
        "2",
    )
    simulated = run("stocking", "simulate", "REEF-1", "--add", "CLOWN:4")
    assert simulated["verdict"] == "ok"
    run("stocking", "create", "PLAN-A", "--tank", "REEF-1", "--title", "Clowns")
    run("stocking", "change", "PLAN-A", "add", "CLOWN", "4")
    evaluated = run("stocking", "evaluate", "PLAN-A")
    assert evaluated["verdict"] == "ok"
    assert run("stocking", "decide", "PLAN-A", "approved")["status"] == "approved"
    assert main([*base, "stocking", "simulate", "REEF-1", "--add", "CLOWN"]) == 2
