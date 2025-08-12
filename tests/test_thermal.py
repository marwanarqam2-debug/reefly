"""Thermal stress: DHW accumulation, escalation, recovery, surveys."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import ops, specimens, thermal
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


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
        acquired_on=day(-200),
    )
    return store


def observe(store, offset: int, max_temp: float, tank: str = "REEF-1"):  # type: ignore[no-untyped-def]
    return thermal.record_observation(
        store,
        ACTOR,
        tank_code=tank,
        max_temp_c=max_temp,
        observed_on=day(offset),
    )


def test_migration_73_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 73
    for table in (
        "thermal_profiles",
        "thermal_observations",
        "thermal_events",
        "thermal_actions",
        "bleaching_surveys",
    ):
        assert store.table_exists(table)
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (72)")
    for version, sql in MIGRATIONS:
        if version <= 72:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 73
        assert upgraded.table_exists("thermal_events")


def test_profile_derivation_band_and_replacement() -> None:
    store = seeded()
    # Resident clownfish top out at 26 C, so the derived bleaching
    # threshold is one degree over: 27 C.
    profile = thermal.set_profile(store, ACTOR, tank_code="REEF-1")
    assert profile["threshold_c"] == 27.0
    assert profile["threshold_basis"] == "derived-species"
    with pytest.raises(ConflictError) as exc:
        thermal.set_profile(store, ACTOR, tank_code="REEF-1")
    assert exc.value.code == "profile_already_active"
    with pytest.raises(ValidationError) as exc:
        thermal.set_profile(
            store, ACTOR, tank_code="REEF-1", threshold_c=35.0, replace=True
        )
    assert exc.value.code == "threshold_out_of_band"
    replaced = thermal.set_profile(
        store,
        ACTOR,
        tank_code="REEF-1",
        threshold_c=27.5,
        sensitivity="fragile",
        replace=True,
    )
    assert replaced["threshold_basis"] == "explicit"
    assert thermal.active_profile(store, "REEF-1")["id"] == replaced["id"]
    assert len(thermal.list_profiles(store, status="retired")) == 1


def test_observation_gates() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        observe(store, -10, 28.0)
    assert exc.value.code == "profile_required"
    thermal.set_profile(store, ACTOR, tank_code="REEF-1", threshold_c=27.0)
    first = observe(store, -10, 26.0)
    assert first["hotspot_c"] == 0.0
    assert first["level"] == "none"
    assert first["event_id"] is None
    with pytest.raises(ConflictError) as exc:
        observe(store, -10, 26.5)
    assert exc.value.code == "observation_out_of_order"
    with pytest.raises(ValidationError) as exc:
        thermal.record_observation(
            store,
            ACTOR,
            tank_code="REEF-1",
            max_temp_c=28.0,
            min_temp_c=29.0,
            observed_on=day(-9),
        )
    assert exc.value.code == "min_above_max"
    with pytest.raises(ValidationError) as exc:
        thermal.record_observation(
            store,
            ACTOR,
            tank_code="REEF-1",
            max_temp_c=30.0,
            min_temp_c=20.0,
            observed_on=day(-9),
        )
    assert exc.value.code == "diurnal_swing_implausible"


def test_dhw_accumulation_escalates_event() -> None:
    store = seeded()
    thermal.set_profile(store, ACTOR, tank_code="REEF-1", threshold_c=27.0)
    # Two degrees of hotspot a day: DHW grows by 2/7 daily.
    levels = [observe(store, -40 + i, 29.0)["level"] for i in range(14)]
    assert levels[0] == "watch"
    assert levels[3] == "warning"  # DHW 8/7 >= 1
    assert levels[-1] == "alert"  # DHW 28/7 = 4
    events = thermal.list_events(store, status="alert")
    assert len(events) == 1
    assert events[0]["peak_dhw"] == 4.0
    assert events[0]["peak_level"] == "alert"
    assert events[0]["current_dhw"] == 4.0
    # One cool day does not downgrade an alert.
    cooled = observe(store, -26, 25.0)
    assert cooled["level"] == "alert"  # DHW still accumulated
    assert cooled["event_status"] == "alert"


def test_fragile_sensitivity_crosses_sooner() -> None:
    assert thermal.level_for(1.0, 0.4, "standard") == "watch"
    assert thermal.level_for(1.0, 0.6, "fragile") == "warning"
    assert thermal.level_for(0.0, 2.0, "fragile") == "alert"
    assert thermal.level_for(0.0, 4.0, "fragile") == "severe"
    assert thermal.level_for(0.0, 0.0, "standard") == "none"


def hot_event(store):  # type: ignore[no-untyped-def]
    thermal.set_profile(store, ACTOR, tank_code="REEF-1", threshold_c=27.0)
    result = None
    for i in range(14):
        result = observe(store, -60 + i, 29.0)
    assert result is not None and result["event_status"] == "alert"
    return int(result["event_id"])


def test_action_gates_and_relocation_proof() -> None:
    store = seeded()
    event_id = hot_event(store)
    seed_tank(store, code="REFUGE-1", name="Refuge")
    with pytest.raises(ValidationError) as exc:
        thermal.plan_action(store, ACTOR, event_id, kind="relocate-sensitive")
    assert exc.value.code == "destination_required"
    with pytest.raises(ConflictError) as exc:
        thermal.plan_action(
            store,
            ACTOR,
            event_id,
            kind="relocate-sensitive",
            destination_tank_code="REFUGE-1",
        )
    assert exc.value.code == "destination_unproven"
    thermal.set_profile(store, ACTOR, tank_code="REFUGE-1", threshold_c=27.0)
    observe(store, -47, 28.0, tank="REFUGE-1")
    with pytest.raises(ConflictError) as exc:
        thermal.plan_action(
            store,
            ACTOR,
            event_id,
            kind="relocate-sensitive",
            destination_tank_code="REFUGE-1",
        )
    assert exc.value.code == "destination_too_warm"
    observe(store, -46, 25.0, tank="REFUGE-1")
    relocate = thermal.plan_action(
        store,
        ACTOR,
        event_id,
        kind="relocate-sensitive",
        destination_tank_code="REFUGE-1",
        planned_on=day(-46),
    )
    assert relocate["due_on"] == day(-39)
    with pytest.raises(ConflictError) as exc:
        thermal.plan_action(store, ACTOR, event_id, kind="relocate-sensitive")
    assert exc.value.code == "action_already_planned"
    # Critical actions cannot be skipped during an alert.
    with pytest.raises(ConflictError) as exc:
        thermal.skip_action(store, ACTOR, relocate["id"], reason="too much work")
    assert exc.value.code == "critical_action_skip"
    shade = thermal.plan_action(
        store, ACTOR, event_id, kind="shade", planned_on=day(-46)
    )
    skipped = thermal.skip_action(
        store, ACTOR, shade["id"], reason="no direct sun on this gallery"
    )
    assert skipped["status"] == "skipped"
    done = thermal.complete_action(store, ACTOR, relocate["id"], on=day(-45))
    assert done["status"] == "done"


def test_survey_recovery_relapse_and_closure() -> None:
    store = seeded()
    event_id = hot_event(store)
    with pytest.raises(ValidationError) as exc:
        thermal.record_survey(
            store,
            ACTOR,
            event_id,
            colonies_surveyed=40,
            colonies_paled=30,
            colonies_bleached=20,
        )
    assert exc.value.code == "survey_counts_exceed"
    with pytest.raises(ConflictError) as exc:
        thermal.close_event(store, ACTOR, event_id)
    assert exc.value.code == "event_not_recovering"
    # Seven hotspot-free days earn recovering, not one.
    for i in range(6):
        result = observe(store, -46 + i, 25.0)
    assert result["event_status"] == "alert"
    result = observe(store, -40, 25.0)
    assert result["event_status"] == "recovering"
    # Heat returning relapses the event.
    result = observe(store, -39, 28.0)
    assert result["event_status"] == "alert"
    for i in range(7):
        result = observe(store, -38 + i, 25.0)
    assert result["event_status"] == "recovering"
    # Closure still needs a post-peak survey and no planned actions.
    with pytest.raises(ConflictError) as exc:
        thermal.close_event(store, ACTOR, event_id, closed_on=day(-31))
    assert exc.value.code == "survey_required"
    survey = thermal.record_survey(
        store,
        ACTOR,
        event_id,
        colonies_surveyed=40,
        colonies_paled=10,
        colonies_bleached=12,
        surveyed_on=day(-31),
    )
    assert survey["bleached_percent"] == 30.0
    assert survey["severity_grade"] == "moderate"
    action = thermal.plan_action(
        store,
        ACTOR,
        event_id,
        kind="increased-monitoring",
        planned_on=day(-31),
    )
    with pytest.raises(ConflictError) as exc:
        thermal.close_event(store, ACTOR, event_id, closed_on=day(-31))
    assert exc.value.code == "actions_still_planned"
    thermal.complete_action(store, ACTOR, action["id"], on=day(-31))
    closed = thermal.close_event(
        store, ACTOR, event_id, closed_on=day(-30), reason="recovered"
    )
    assert closed["status"] == "closed"
    report = thermal.thermal_report(store)
    assert report["closed_events"] == 1
    assert report["bleached_percent"] == 30.0
    assert report["max_peak_dhw"] >= 4.0
    assert ops.domain_violations(store) == []


def test_due_lists_unprofiled_and_stale() -> None:
    store = seeded()
    due = thermal.thermal_due(store)
    assert due["occupied_without_profile"] == ["REEF-1"]
    thermal.set_profile(store, ACTOR, tank_code="REEF-1", threshold_c=27.0)
    observe(store, -10, 26.0)
    due = thermal.thermal_due(store)
    assert due["occupied_without_profile"] == []
    assert len(due["stale_observations"]) == 1
    observe(store, 0, 26.0)
    assert thermal.thermal_due(store)["stale_observations"] == []


def test_cli_thermal_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
    profile = run("thermal", "profile-set", "--tank", "REEF-1", "--threshold-c", "27")
    assert profile["threshold_c"] == 27.0
    observed = run(
        "thermal",
        "observe",
        "--tank",
        "REEF-1",
        "--max-temp-c",
        "29",
        "--observed-on",
        day(-1),
    )
    assert observed["level"] == "watch"
    assert observed["event_status"] == "watch"
    events = run("thermal", "events", "--status", "watch")
    assert len(events) == 1
    report = run("thermal", "report")
    assert report["open_events"] == 1
