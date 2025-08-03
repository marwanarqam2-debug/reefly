"""Circulation audits: targets, survey verdicts, corrective actions."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import circulation, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()
GOOD_POINTS = [
    ("surface", 12.0),
    ("mid-water", 10.0),
    ("bottom", 6.0),
    ("rockwork", 4.0),
    ("open-water", 15.0),
]


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store, volume_litres=10_000)
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-100),
    )
    return store


def test_migration_72_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 72
    for table in (
        "circulation_targets",
        "flow_surveys",
        "flow_points",
        "circulation_actions",
    ):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (71)")
    for version, sql in MIGRATIONS:
        if version <= 71:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 72
        assert upgraded.table_exists("flow_surveys")


def test_target_band_and_replacement() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        circulation.set_target(store, ACTOR, tank_code="REEF-1", turnover_per_hour=2.0)
    assert exc.value.code == "turnover_out_of_band"  # marine floor is 5x
    target = circulation.set_target(
        store, ACTOR, tank_code="REEF-1", turnover_per_hour=10.0
    )
    assert target["status"] == "active"
    with pytest.raises(ConflictError) as exc:
        circulation.set_target(store, ACTOR, tank_code="REEF-1", turnover_per_hour=12.0)
    assert exc.value.code == "target_already_active"
    replaced = circulation.set_target(
        store,
        ACTOR,
        tank_code="REEF-1",
        turnover_per_hour=12.0,
        replace=True,
    )
    assert replaced["turnover_per_hour"] == 12.0
    assert circulation.active_target(store, "REEF-1")["id"] == replaced["id"]
    assert len(circulation.list_targets(store, status="retired")) == 1


def test_survey_requires_target_and_points() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        circulation.record_survey(
            store,
            ACTOR,
            tank_code="REEF-1",
            return_flow_lph=100_000,
            points=GOOD_POINTS,
        )
    assert exc.value.code == "target_required"
    circulation.set_target(store, ACTOR, tank_code="REEF-1", turnover_per_hour=10.0)
    with pytest.raises(ValidationError) as exc:
        circulation.record_survey(
            store,
            ACTOR,
            tank_code="REEF-1",
            return_flow_lph=100_000,
            points=GOOD_POINTS[:3],
        )
    assert exc.value.code == "too_few_points"
    with pytest.raises(ValidationError) as exc:
        circulation.record_survey(
            store,
            ACTOR,
            tank_code="REEF-1",
            return_flow_lph=100_000,
            points=[*GOOD_POINTS, ("surface", 9.0)],
        )
    assert exc.value.code == "zone_measured_twice"


def test_passing_survey_verdict_arithmetic() -> None:
    store = seeded()
    circulation.set_target(store, ACTOR, tank_code="REEF-1", turnover_per_hour=10.0)
    survey = circulation.record_survey(
        store,
        ACTOR,
        tank_code="REEF-1",
        return_flow_lph=60_000,
        intank_flow_lph=40_000,
        points=GOOD_POINTS,
    )
    assert survey["turnover_per_hour"] == 10.0  # 100k lph / 10k L
    assert survey["verdict"] == "pass"
    assert survey["dead_zone_percent"] == 0.0
    assert survey["mean_velocity_cm_s"] == 9.4
    assert survey["velocity_cv_percent"] is not None
    assert len(survey["zone_points"]) == 5
    assert circulation.list_actions(store, status="open") == []


def test_failing_survey_opens_action_closed_by_resurvey() -> None:
    store = seeded()
    circulation.set_target(
        store,
        ACTOR,
        tank_code="REEF-1",
        turnover_per_hour=10.0,
        max_dead_zone_percent=20.0,
    )
    failing = circulation.record_survey(
        store,
        ACTOR,
        tank_code="REEF-1",
        return_flow_lph=40_000,  # 4x, under the 8x floor
        surveyed_on=day(-20),
        points=[
            ("surface", 8.0),
            ("mid-water", 5.0),
            ("bottom", 1.0),  # dead zone
            ("rockwork", 0.5),  # dead zone: 40% > 20%
            ("open-water", 70.0),  # blast zone
        ],
    )
    assert failing["verdict"] == "fail"
    assert failing["dead_zone_points"] == 2
    assert failing["blast_zone_points"] == 1
    assert "dead zones" in failing["verdict_reasons"]
    actions = circulation.list_actions(store, status="open")
    assert len(actions) == 1
    assert actions[0]["due_on"] == day(-6)
    due = circulation.circulation_due(store)
    assert len(due["overdue_actions"]) == 1
    assert len(due["failing_tanks"]) == 1
    noted = circulation.note_action(
        store, ACTOR, actions[0]["id"], note="moved wavemaker to back wall"
    )
    assert "wavemaker" in noted["work_notes"]
    # Still open: a note is a claim, not evidence.
    assert len(circulation.list_actions(store, status="open")) == 1
    circulation.record_survey(
        store,
        ACTOR,
        tank_code="REEF-1",
        return_flow_lph=60_000,
        intank_flow_lph=40_000,
        surveyed_on=day(-1),
        points=GOOD_POINTS,
    )
    closed = circulation.list_actions(store, status="closed")
    assert len(closed) == 1
    assert closed[0]["closed_on"] == day(-1)
    report = circulation.circulation_report(store)
    assert report["surveys"] == 2
    assert report["pass_percent"] == 50.0
    assert report["closed_actions"] == 1
    assert ops.domain_violations(store) == []


def test_second_failure_extends_open_action() -> None:
    store = seeded()
    circulation.set_target(store, ACTOR, tank_code="REEF-1", turnover_per_hour=10.0)
    for offset in (-30, -10):
        circulation.record_survey(
            store,
            ACTOR,
            tank_code="REEF-1",
            return_flow_lph=30_000,
            surveyed_on=day(offset),
            points=GOOD_POINTS,
        )
    actions = circulation.list_actions(store, status="open")
    assert len(actions) == 1
    assert actions[0]["due_on"] == day(4)  # extended, not duplicated
    with pytest.raises(NotFoundError):
        circulation.get_survey(store, 999)
    due = circulation.circulation_due(store, as_of=day(100))
    assert len(due["overdue_surveys"]) == 1


def test_cli_circulation_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
    run(
        "circulation",
        "target-set",
        "--tank",
        "REEF-1",
        "--turnover-per-hour",
        "10",
    )
    survey = run(
        "circulation",
        "survey",
        "--tank",
        "REEF-1",
        "--return-flow-lph",
        "60000",
        "--intank-flow-lph",
        "40000",
        "--point",
        "surface:12",
        "--point",
        "mid-water:10",
        "--point",
        "bottom:6",
        "--point",
        "rockwork:4",
    )
    assert survey["verdict"] == "pass"
    assert survey["turnover_per_hour"] == 10.0
    report = run("circulation", "report")
    assert report["pass_percent"] == 100.0
