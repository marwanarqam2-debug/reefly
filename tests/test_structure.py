"""Structural panels: load arithmetic, condition grades, evidence."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import ops, specimens, structure
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store, volume_litres=50_000)
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-200),
    )
    return store


def panel(store, code: str = "PANEL-1", **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "code": code,
        "tank_code": "REEF-1",
        "material": "acrylic",
        "position": "front",
        "width_m": 4.0,
        "height_m": 2.0,
        "thickness_mm": 80.0,
        "water_depth_m": 2.0,
        "installed_on": day(-100),
    }
    kwargs.update(overrides)
    return structure.create_panel(store, ACTOR, **kwargs)


def test_migration_74_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 74
    for table in ("structural_panels", "panel_inspections", "panel_actions"):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (73)")
    for version, sql in MIGRATIONS:
        if version <= 73:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 74
        assert upgraded.table_exists("structural_panels")


def test_panel_load_arithmetic_and_thickness_floor() -> None:
    store = seeded()
    created = panel(store)
    # Required: 10 x 2 m depth x sqrt(8 m2) = 56.6 mm; 80 mm fitted.
    assert created["required_thickness_mm"] == 56.6
    assert created["safety_factor"] == 1.41
    # Marine water at 2 m: 1025 x 9.81 x 2 / 1000 = 20.1 kPa.
    assert created["foot_pressure_kpa"] == 20.1
    assert created["area_m2"] == 8.0
    assert created["resultant_force_kn"] > 0
    assert created["deflection_limit_mm"] == 10.0
    assert created["inspection_interval_days"] == 180
    with pytest.raises(ValidationError) as exc:
        panel(store, code="PANEL-2", position="back", thickness_mm=30.0)
    assert exc.value.code == "panel_under_thickness"
    with pytest.raises(ConflictError) as exc:
        panel(store)
    assert exc.value.code == "panel_exists"


def test_condition_scoring_grades() -> None:
    score, grade = structure.condition(
        crazing=0,
        scratching=0,
        seam=0,
        deflection_mm=2.0,
        limit_mm=10.0,
        leak_signs=False,
    )
    assert (score, grade) == (100, "sound")
    score, grade = structure.condition(
        crazing=2,
        scratching=1,
        seam=1,
        deflection_mm=5.0,
        limit_mm=10.0,
        leak_signs=False,
    )
    assert score == 71 and grade == "watch"
    # Leakage is urgent whatever the other scores say.
    _, grade = structure.condition(
        crazing=0,
        scratching=0,
        seam=0,
        deflection_mm=0.0,
        limit_mm=10.0,
        leak_signs=True,
    )
    assert grade == "urgent"
    # Deflection at twice the limit costs the full 25 points.
    score, grade = structure.condition(
        crazing=0,
        scratching=0,
        seam=0,
        deflection_mm=20.0,
        limit_mm=10.0,
        leak_signs=False,
    )
    assert score == 75 and grade == "watch"


def test_bad_inspection_opens_action_closed_by_reinspection() -> None:
    store = seeded()
    panel(store)
    bad = structure.record_inspection(
        store,
        ACTOR,
        "PANEL-1",
        crazing=3,
        seam=3,
        scratching=2,
        deflection_mm=8.0,
        inspected_on=day(-50),
    )
    # 100 - 24 - 30 - 6 = 40: repair (urgent is under 40).
    assert bad["condition_score"] == 40
    assert bad["grade"] == "repair"
    actions = structure.list_actions(store, status="open")
    assert len(actions) == 1
    assert actions[0]["kind"] == "reseam"
    assert actions[0]["due_on"] == day(10)
    noted = structure.note_action(
        store, ACTOR, actions[0]["id"], note="reseamed the lower joint"
    )
    assert "reseamed" in noted["work_notes"]
    assert len(structure.list_actions(store, status="open")) == 1
    good = structure.record_inspection(
        store,
        ACTOR,
        "PANEL-1",
        crazing=1,
        seam=0,
        inspected_on=day(-5),
    )
    assert good["grade"] == "sound"
    closed = structure.list_actions(store, status="closed")
    assert len(closed) == 1
    assert closed[0]["closed_by_inspection_id"] == good["id"]
    assert ops.domain_violations(store) == []


def test_leak_is_urgent_and_shortens_deadline() -> None:
    store = seeded()
    panel(store)
    structure.record_inspection(
        store,
        ACTOR,
        "PANEL-1",
        crazing=3,
        seam=3,
        scratching=2,
        inspected_on=day(-50),
    )
    leak = structure.record_inspection(
        store,
        ACTOR,
        "PANEL-1",
        seam=4,
        leak_signs=True,
        inspected_on=day(-40),
    )
    assert leak["grade"] == "urgent"
    actions = structure.list_actions(store, status="open")
    assert len(actions) == 1  # extended thread, not a duplicate
    assert actions[0]["due_on"] == day(-33)  # urgent: seven days
    due = structure.structure_due(store)
    assert len(due["urgent_panels"]) == 1
    assert len(due["overdue_actions"]) == 1


def test_replacement_retires_old_and_closes_replace_action() -> None:
    store = seeded()
    panel(store)
    action = structure.plan_action(
        store,
        ACTOR,
        "PANEL-1",
        kind="replace-panel",
        reason="crazing beyond polishing",
    )
    with pytest.raises(ConflictError) as exc:
        structure.plan_action(store, ACTOR, "PANEL-1", kind="polish")
    assert exc.value.code == "action_already_open"
    # A clean inspection does not close a replacement action.
    structure.record_inspection(store, ACTOR, "PANEL-1", inspected_on=day(-2))
    assert len(structure.list_actions(store, status="open")) == 1
    successor = panel(store, code="PANEL-9", installed_on=day(-1))
    assert successor["successor_of"] == "PANEL-1"
    old = structure.get_panel(store, "PANEL-1")
    assert old["status"] == "replaced"
    closed = structure.list_actions(store, status="closed")
    assert closed[0]["id"] == action["id"]
    assert closed[0]["successor_panel_code"] == "PANEL-9"
    assert ops.domain_violations(store) == []


def test_removal_refused_while_occupied_and_due_lists() -> None:
    store = seeded()
    due = structure.structure_due(store)
    assert due["occupied_without_panel"] == ["REEF-1"]
    panel(store, installed_on=day(-400))
    due = structure.structure_due(store)
    assert due["occupied_without_panel"] == []
    assert len(due["overdue_inspections"]) == 1
    with pytest.raises(ConflictError) as exc:
        structure.remove_panel(store, ACTOR, "PANEL-1", reason="refurb")
    assert exc.value.code == "tank_occupied"
    report = structure.structure_report(store)
    assert report["panels_in_service"] == 1
    assert report["mean_safety_factor"] == 1.41


def test_old_panel_interval_halves() -> None:
    store = seeded()
    old = panel(
        store,
        material="glass",
        thickness_mm=60.0,
        installed_on=day(-16 * 365),
    )
    assert old["inspection_interval_days"] == 182  # 365 halved
    assert old["age_years"] > 15


def test_cli_structure_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str):  # type: ignore[no-untyped-def]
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
        "50000",
        "--salinity-class",
        "marine",
        "--temp-min-c",
        "23",
        "--temp-max-c",
        "27",
        "--bioload-capacity-kg",
        "100",
    )
    created = run(
        "structure",
        "panel-create",
        "PANEL-1",
        "--tank",
        "REEF-1",
        "--material",
        "acrylic",
        "--position",
        "front",
        "--width-m",
        "4",
        "--height-m",
        "2",
        "--thickness-mm",
        "80",
        "--water-depth-m",
        "2",
    )
    assert created["safety_factor"] == 1.41
    inspection = run("structure", "inspect", "PANEL-1", "--crazing", "1", "--seam", "1")
    assert inspection["grade"] == "watch"  # 100 - 8 - 10 = 82
    report = run("structure", "report")
    assert report["panels_in_service"] == 1
