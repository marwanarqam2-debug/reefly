"""Algae outbreaks: severity, treatment gates, monitoring, recurrence."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import algae, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store, min_group_size=1)
    keepers.create_keeper(
        store, ACTOR, code="SENIOR-1", name="Sue Senior", role="senior-keeper"
    )
    keepers.create_keeper(store, ACTOR, code="KEEP-1", name="Ken Keeper", role="keeper")
    return store


def test_migration_71_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 71
    assert store.table_exists("algae_outbreaks")
    assert store.table_exists("algae_actions")
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (70)")
    for version, sql in MIGRATIONS:
        if version <= 70:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 71
        assert upgraded.table_exists("algae_outbreaks")


def test_severity_is_computed_from_kind_and_coverage() -> None:
    assert algae.severity_for("diatoms", 30) == "low"  # 18 weighted
    assert algae.severity_for("green-water", 30) == "moderate"
    assert algae.severity_for("cyanobacteria", 30) == "high"  # 54
    assert algae.severity_for("dinoflagellates", 50) == "critical"
    store = seeded()
    outbreak = algae.detect_outbreak(
        store,
        ACTOR,
        tank_code="REEF-1",
        kind="cyanobacteria",
        coverage_percent=30,
        detected_on=day(-3),
        suspected_cause="phosphate creep",
    )
    assert outbreak["severity"] == "high"
    assert outbreak["status"] == "open"
    with pytest.raises(ConflictError) as exc:
        algae.detect_outbreak(
            store,
            ACTOR,
            tank_code="REEF-1",
            kind="cyanobacteria",
            coverage_percent=35,
        )
    assert exc.value.code == "outbreak_already_open"
    due = algae.algae_due(store)
    assert len(due["untreated_severe"]) == 1


def test_treatment_gates() -> None:
    store = seeded()
    outbreak = algae.detect_outbreak(
        store,
        ACTOR,
        tank_code="REEF-1",
        kind="hair-algae",
        coverage_percent=40,
        detected_on=day(-2),
    )
    with pytest.raises(ValidationError) as exc:
        algae.plan_action(store, ACTOR, outbreak["id"], kind="chemical")
    assert exc.value.code == "chemical_required"
    with pytest.raises(ValidationError) as exc:
        algae.plan_action(
            store,
            ACTOR,
            outbreak["id"],
            kind="chemical",
            chemical="algaecide-x",
        )
    assert exc.value.code == "approver_required"
    with pytest.raises(ConflictError) as exc:
        algae.plan_action(
            store,
            ACTOR,
            outbreak["id"],
            kind="chemical",
            chemical="algaecide-x",
            approver="KEEP-1",
        )
    assert exc.value.code == "approver_not_senior"
    with pytest.raises(ValidationError) as exc:
        algae.plan_action(
            store, ACTOR, outbreak["id"], kind="blackout", blackout_days=5
        )
    assert exc.value.code == "approver_required"
    blackout = algae.plan_action(
        store,
        ACTOR,
        outbreak["id"],
        kind="blackout",
        blackout_days=5,
        approver="SENIOR-1",
    )
    assert blackout["approved_by"] == "SENIOR-1"
    assert algae.get_outbreak(store, outbreak["id"])["status"] == "treating"
    # Quarantine residents block chemical treatment.
    specimens.create_specimen(
        store,
        ACTOR,
        code="NEW-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-1),
    )
    store.conn.execute(
        "UPDATE specimens SET status = 'quarantine' WHERE code = 'NEW-1'"
    )
    store.conn.commit()
    with pytest.raises(ConflictError) as exc:
        algae.plan_action(
            store,
            ACTOR,
            outbreak["id"],
            kind="chemical",
            chemical="algaecide-x",
            approver="SENIOR-1",
        )
    assert exc.value.code == "quarantine_residents"
    algae.complete_action(store, ACTOR, blackout["id"])
    with pytest.raises(ConflictError):
        algae.complete_action(store, ACTOR, blackout["id"])


def test_monitoring_resolution_and_recurrence() -> None:
    store = seeded()
    outbreak = algae.detect_outbreak(
        store,
        ACTOR,
        tank_code="REEF-1",
        kind="green-water",
        coverage_percent=60,
        detected_on=day(-30),
    )
    action = algae.plan_action(
        store,
        ACTOR,
        outbreak["id"],
        kind="uv",
        planned_on=day(-29),
    )
    algae.complete_action(store, ACTOR, action["id"], on=day(-28))
    grown = algae.reassess(
        store, ACTOR, outbreak["id"], coverage_percent=70, on=day(-25)
    )
    assert grown["escalated"] is True
    monitoring = algae.reassess(
        store, ACTOR, outbreak["id"], coverage_percent=8, on=day(-10)
    )
    assert monitoring["status"] == "monitoring"
    algae.reassess(store, ACTOR, outbreak["id"], coverage_percent=4, on=day(-9))
    with pytest.raises(ConflictError) as exc:
        algae.resolve_outbreak(store, ACTOR, outbreak["id"], on=day(-5))
    assert exc.value.code == "monitoring_too_short"
    algae.reassess(store, ACTOR, outbreak["id"], coverage_percent=3, on=day(-2))
    due = algae.algae_due(store)
    assert len(due["ready_to_resolve"]) == 1
    resolved = algae.resolve_outbreak(
        store, ACTOR, outbreak["id"], on=day(0), resolution="UV + nutrient cut"
    )
    assert resolved["status"] == "resolved"
    # A repeat inside sixty days links as a recurrence.
    again = algae.detect_outbreak(
        store,
        ACTOR,
        tank_code="REEF-1",
        kind="green-water",
        coverage_percent=20,
        detected_on=day(0),
    )
    assert again["is_recurrence"] is True
    assert again["previous_id"] == outbreak["id"]
    report = algae.algae_report(store)
    assert report["outbreaks"] == 2
    assert report["recurrences"] == 1
    assert report["avg_days_to_resolve"] == 30.0
    assert ops.domain_violations(store) == []


def test_monitoring_relapse_and_lookup() -> None:
    store = seeded()
    outbreak = algae.detect_outbreak(
        store,
        ACTOR,
        tank_code="REEF-1",
        kind="diatoms",
        coverage_percent=15,
        detected_on=day(-20),
    )
    algae.reassess(store, ACTOR, outbreak["id"], coverage_percent=5, on=day(-15))
    relapsed = algae.reassess(
        store, ACTOR, outbreak["id"], coverage_percent=25, on=day(-12)
    )
    assert relapsed["status"] == "treating"
    assert relapsed["escalated"] is True
    assert relapsed["monitoring_since"] is None
    with pytest.raises(NotFoundError):
        algae.get_outbreak(store, 999)
    assert len(algae.list_outbreaks(store, tank_code="REEF-1")) == 1


def test_cli_algae_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
        "10000",
        "--salinity-class",
        "marine",
        "--temp-min-c",
        "23",
        "--temp-max-c",
        "27",
        "--bioload-capacity-kg",
        "100",
    )
    outbreak = run(
        "algae",
        "detect",
        "--tank",
        "REEF-1",
        "--kind",
        "hair-algae",
        "--coverage-percent",
        "40",
    )
    assert outbreak["severity"] == "high"
    action = run(
        "algae",
        "action-plan",
        str(outbreak["id"]),
        "--kind",
        "manual-removal",
    )
    run("algae", "action-done", str(action["id"]))
    updated = run(
        "algae",
        "reassess",
        str(outbreak["id"]),
        "--coverage-percent",
        "8",
    )
    assert updated["status"] == "monitoring"
    report = run("algae", "report")
    assert report["active"] == 1
