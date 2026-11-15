"""Habitat/aquascape: salinity fit, inspections, disturbance gates."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import exhibits, habitat, keepers, ops, specimens, tanks
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)  # REEF-1, marine, exhibit REEF
    seed_tank(
        store,
        code="RIVER-1",
        name="River Tank",
        salinity_class="fresh",
        temp_min_c=20,
        temp_max_c=26,
    )
    seed_species(store)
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
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    return store


def plan(store, code="ROCK-1", tank="REEF-1", kind="rockwork", coverage=40.0):
    return habitat.create_feature(
        store,
        ACTOR,
        code=code,
        tank_code=tank,
        name=code.title(),
        kind=kind,
        material="live rock",
        footprint_m2=12.5,
        coverage_percent=coverage,
        inspection_interval_days=30,
        planned_on=DAY,
    )


def installed(store, code="ROCK-1", **kwargs):
    plan(store, code=code, **kwargs)
    return habitat.install_feature(store, ACTOR, code, keeper_code="ANA", on=DAY)


def inspect(store, code="ROCK-1", on="2023-08-20", **overrides):
    kwargs = {
        "keeper_code": "ANA",
        "cover_percent": 80.0,
        "algae_percent": 20.0,
        "stability_score": 4.5,
        "condition_score": 4.0,
        "on": on,
    }
    kwargs.update(overrides)
    return habitat.inspect_feature(store, ACTOR, code, **kwargs)


def test_salinity_fit_and_planning_rules() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        plan(store, code="PLANT-1", kind="planting")  # freshwater in marine
    assert exc.value.code == "salinity_mismatch"
    with pytest.raises(ConflictError):
        plan(store, code="MACRO-1", tank="RIVER-1", kind="macroalgae-bed")
    with pytest.raises(ConflictError):
        plan(store, code="CORAL-1", tank="RIVER-1", kind="coral-structure")
    # Brackish-tolerant kinds plan fine in their waters.
    assert plan(store, code="PLANT-2", tank="RIVER-1", kind="planting")["status"] == (
        "planned"
    )
    assert plan(store, code="MACRO-2", kind="macroalgae-bed")["kind"] == (
        "macroalgae-bed"
    )
    with pytest.raises(ConflictError) as exc:
        plan(store, code="MACRO-2", kind="macroalgae-bed")
    assert exc.value.code == "already_exists"
    with pytest.raises(ValidationError):
        plan(store, code="ROCK-9", kind="castle")
    with pytest.raises(ValidationError):
        plan(store, code="ROCK-9", coverage=101)
    with pytest.raises(NotFoundError):
        habitat.get_feature(store, "GHOST")
    assert ops.domain_violations(store) == []


def test_install_gates_and_coverage_cap() -> None:
    store = seeded()
    feature = installed(store, coverage=70)
    assert feature["status"] == "active"
    assert feature["next_inspection_on"] == "2023-09-02"
    plan(store, code="HIDE-1", kind="hide-refuge", coverage=40)
    with pytest.raises(ConflictError) as exc:
        habitat.install_feature(store, ACTOR, "HIDE-1", keeper_code="ANA", on=DAY)
    assert exc.value.code == "coverage_exceeded"
    with pytest.raises(ConflictError):
        habitat.install_feature(store, ACTOR, "ROCK-1", keeper_code="ANA", on=DAY)
    plan(store, code="SAND-1", kind="substrate-bed", coverage=20)
    with pytest.raises(ConflictError) as exc:
        habitat.install_feature(store, ACTOR, "SAND-1", keeper_code="EVE", on=DAY)
    assert exc.value.code == "keeper_not_active"
    with pytest.raises(ValidationError):
        habitat.install_feature(
            store, ACTOR, "SAND-1", keeper_code="ANA", on="2023-08-01"
        )
    # Maintenance tank and closed exhibit both refuse installation.
    seed_tank(store, code="REEF-2", name="Empty Reef")
    plan(store, code="ROCK-2", tank="REEF-2", coverage=10)
    tanks.set_tank_status(store, ACTOR, "REEF-2", "maintenance", reason="reseal")
    with pytest.raises(ConflictError) as exc:
        habitat.install_feature(store, ACTOR, "ROCK-2", keeper_code="ANA", on=DAY)
    assert exc.value.code == "tank_not_active"
    tanks.set_tank_status(store, ACTOR, "REEF-2", "active", reason="done")
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance", reason="refurb")
    with pytest.raises(ConflictError) as exc:
        habitat.install_feature(store, ACTOR, "SAND-1", keeper_code="ANA", on=DAY)
    assert exc.value.code == "exhibit_not_open"
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "open", reason="reopen")
    assert (
        habitat.install_feature(store, ACTOR, "SAND-1", keeper_code="BEN", on=DAY)[
            "status"
        ]
        == "active"
    )
    assert ops.domain_violations(store) == []


def test_inspection_flags_and_reschedules() -> None:
    store = seeded()
    installed(store)
    good = inspect(store)
    assert good["action_required"] == "none"
    assert good["flagged"] is False
    assert good["next_inspection_on"] == "2023-09-19"
    bad = inspect(
        store,
        on="2023-09-01",
        cover_percent=55,
        algae_percent=82,
        stability_score=1.5,
        condition_score=3,
    )
    assert bad["action_required"] == "repair"
    assert bad["flagged"] is True
    # Flagged features come back within a week, not the full interval.
    assert bad["next_inspection_on"] == "2023-09-08"
    feature = habitat.get_feature(store, "ROCK-1", as_of="2023-09-02")
    assert feature["flagged"] is True
    assert "stability 1.5/5" in feature["flag_reason"]
    assert feature["latest_algae_percent"] == 82
    with pytest.raises(ValidationError) as exc:
        inspect(store, on="2023-09-03", stability_score=1, action_required="none")
    assert exc.value.code == "action_understated"
    with pytest.raises(ValidationError):
        inspect(store, on="2023-08-01")
    recovered = inspect(store, on="2023-09-05", algae_percent=30)
    assert recovered["flagged"] is False
    assert habitat.get_feature(store, "ROCK-1")["flagged"] is False
    rows = habitat.list_inspections(store, feature_code="ROCK-1")
    assert [row["inspected_on"] for row in rows] == [
        "2023-09-05",
        "2023-09-01",
        "2023-08-20",
    ]
    assert ops.domain_violations(store) == []


def test_quarantine_release_needs_fresh_inspection() -> None:
    store = seeded()
    installed(store)
    inspect(store, on="2023-08-10")
    with pytest.raises(ValidationError):
        habitat.set_feature_quarantine(
            store, ACTOR, "ROCK-1", quarantined=True, keeper_code="ANA", on="2023-08-12"
        )
    held = habitat.set_feature_quarantine(
        store,
        ACTOR,
        "ROCK-1",
        quarantined=True,
        keeper_code="ANA",
        reason="suspect aiptasia",
        on="2023-08-12",
    )
    assert held["status"] == "quarantined"
    assert held["flagged"] is True
    with pytest.raises(ConflictError) as exc:
        habitat.set_feature_quarantine(
            store,
            ACTOR,
            "ROCK-1",
            quarantined=False,
            keeper_code="ANA",
            on="2023-08-13",
        )
    assert exc.value.code == "inspection_required"
    inspect(store, on="2023-08-14")
    released = habitat.set_feature_quarantine(
        store, ACTOR, "ROCK-1", quarantined=False, keeper_code="BEN", on="2023-08-15"
    )
    assert released["status"] == "active"
    assert released["flagged"] is False
    assert released["next_inspection_on"] == "2023-09-14"
    assert ops.domain_violations(store) == []


def test_work_kinds_and_completion_effects() -> None:
    store = seeded()
    installed(store, code="MACRO-1", kind="macroalgae-bed", coverage=30)
    installed(store, code="SAND-1", kind="substrate-bed", coverage=30)
    with pytest.raises(ConflictError) as exc:
        habitat.schedule_work(
            store,
            ACTOR,
            "SAND-1",
            kind="prune",
            keeper_code="ANA",
            scheduled_on="2023-08-10",
        )
    assert exc.value.code == "work_kind_mismatch"
    with pytest.raises(ConflictError):
        habitat.schedule_work(
            store,
            ACTOR,
            "MACRO-1",
            kind="gravel-vacuum",
            keeper_code="ANA",
            scheduled_on="2023-08-10",
        )
    work = habitat.schedule_work(
        store,
        ACTOR,
        "MACRO-1",
        kind="prune",
        keeper_code="ANA",
        scheduled_on="2023-08-10",
    )
    with pytest.raises(ConflictError) as exc:
        habitat.schedule_work(
            store,
            ACTOR,
            "MACRO-1",
            kind="repair",
            keeper_code="BEN",
            scheduled_on="2023-08-10",
        )
    assert exc.value.code == "work_clash"
    with pytest.raises(ValidationError):
        habitat.complete_work(
            store, ACTOR, work["id"], keeper_code="ANA", on="2023-08-09"
        )
    done = habitat.complete_work(
        store,
        ACTOR,
        work["id"],
        keeper_code="BEN",
        on="2023-08-11",
        new_coverage_percent=22,
    )
    assert done["status"] == "done"
    assert done["completed_by"] == "BEN"
    assert habitat.get_feature(store, "MACRO-1")["coverage_percent"] == 22
    with pytest.raises(ConflictError):
        habitat.complete_work(store, ACTOR, work["id"], keeper_code="ANA")
    vacuum = habitat.schedule_work(
        store,
        ACTOR,
        "SAND-1",
        kind="gravel-vacuum",
        keeper_code="ANA",
        scheduled_on="2023-08-12",
    )
    with pytest.raises(ValidationError):
        habitat.complete_work(
            store,
            ACTOR,
            vacuum["id"],
            keeper_code="ANA",
            on="2023-08-12",
            new_coverage_percent=10,
        )
    cancelled = habitat.cancel_work(
        store, ACTOR, vacuum["id"], reason="filter backwash instead"
    )
    assert cancelled["status"] == "cancelled"
    assert ops.domain_violations(store) == []


def test_disturbance_blocked_by_quarantine_breeding_treatment() -> None:
    store = seeded()
    installed(store)
    # Quarantined resident in the tank.
    store.conn.execute(
        "UPDATE specimens SET status = 'quarantine' WHERE code = 'CLOWNS-1'"
    )
    with pytest.raises(ConflictError) as exc:
        habitat.schedule_work(
            store,
            ACTOR,
            "ROCK-1",
            kind="rescape",
            keeper_code="ANA",
            scheduled_on="2023-08-10",
        )
    assert exc.value.code == "disturbance_blocked"
    assert "quarantined" in exc.value.message
    store.conn.execute(
        "UPDATE specimens SET status = 'resident' WHERE code = 'CLOWNS-1'"
    )
    # Paired breeding group in the tank.
    store.conn.execute(
        "INSERT INTO breeding_groups (code, species_code, tank_code,"
        " group_specimen_code, status, started_on, created_at, updated_at)"
        " VALUES ('PAIR-1', 'CLOWN', 'REEF-1', 'CLOWNS-1', 'paired',"
        " '2023-08-01', '2023-08-01T00:00:00Z', '2023-08-01T00:00:00Z')"
    )
    with pytest.raises(ConflictError) as exc:
        habitat.schedule_work(
            store,
            ACTOR,
            "ROCK-1",
            kind="rescape",
            keeper_code="ANA",
            scheduled_on="2023-08-10",
        )
    assert "breeding" in exc.value.message
    store.conn.execute("DELETE FROM breeding_groups WHERE code = 'PAIR-1'")
    work = habitat.schedule_work(
        store,
        ACTOR,
        "ROCK-1",
        kind="rescape",
        keeper_code="ANA",
        scheduled_on="2023-08-10",
    )
    # A chemical treatment starting after scheduling blocks completion.
    store.conn.execute(
        "INSERT INTO medications (code, name, created_at, updated_at)"
        " VALUES ('COPPER', 'Copper treatment',"
        " '2023-08-01T00:00:00Z', '2023-08-01T00:00:00Z')"
    )
    store.conn.execute(
        "INSERT INTO treatment_courses (specimen_code, tank_code,"
        " medication_code, dose_basis, dose_rate, dose_amount,"
        " total_doses, status, starts_on, next_due_on, prescribed_by,"
        " created_at, updated_at) VALUES ('CLOWNS-1', 'REEF-1',"
        " 'COPPER', 'per-litre', 0.1, 10, 5, 'active', '2023-08-09',"
        " '2023-08-10', 'ANA', '2023-08-09T00:00:00Z',"
        " '2023-08-09T00:00:00Z')"
    )
    with pytest.raises(ConflictError) as exc:
        habitat.complete_work(
            store, ACTOR, work["id"], keeper_code="ANA", on="2023-08-10"
        )
    assert "chemical treatment" in exc.value.message
    store.conn.execute("UPDATE treatment_courses SET status = 'completed'")
    assert (
        habitat.complete_work(
            store, ACTOR, work["id"], keeper_code="ANA", on="2023-08-10"
        )["status"]
        == "done"
    )
    assert ops.domain_violations(store) == []


def test_removal_refused_with_open_work() -> None:
    store = seeded()
    installed(store)
    repair = habitat.schedule_work(
        store,
        ACTOR,
        "ROCK-1",
        kind="repair",
        keeper_code="ANA",
        scheduled_on="2023-08-10",
    )
    with pytest.raises(ConflictError) as exc:
        habitat.remove_feature(
            store, ACTOR, "ROCK-1", keeper_code="ANA", reason="rebuild", on="2023-08-11"
        )
    assert exc.value.code == "open_work_exists"
    removal = habitat.schedule_work(
        store,
        ACTOR,
        "ROCK-1",
        kind="remove",
        keeper_code="ANA",
        scheduled_on="2023-08-12",
    )
    with pytest.raises(ConflictError) as exc:
        habitat.complete_work(
            store, ACTOR, removal["id"], keeper_code="ANA", on="2023-08-12"
        )
    assert exc.value.code == "open_work_exists"
    habitat.cancel_work(store, ACTOR, repair["id"], reason="removing instead")
    done = habitat.complete_work(
        store, ACTOR, removal["id"], keeper_code="BEN", on="2023-08-12"
    )
    assert done["feature_status"] == "removed"
    feature = habitat.get_feature(store, "ROCK-1")
    assert feature["removed_on"] == "2023-08-12"
    assert feature["next_inspection_on"] is None
    with pytest.raises(ConflictError):
        habitat.remove_feature(
            store, ACTOR, "ROCK-1", keeper_code="ANA", reason="again"
        )
    # A stale plan can be dropped without disturbance gates.
    plan(store, code="OLD-1", kind="hide-refuge", coverage=5)
    dropped = habitat.remove_feature(
        store, ACTOR, "OLD-1", keeper_code="ANA", reason="superseded", on="2023-09-01"
    )
    assert dropped["status"] == "removed"
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = seeded()
    installed(store, coverage=40)
    installed(store, code="MACRO-1", kind="macroalgae-bed", coverage=25)
    plan(store, code="STALE-1", kind="hide-refuge", coverage=5)
    inspect(store, code="MACRO-1", on="2023-08-20", algae_percent=70)
    inspect(store, on="2023-08-20", stability_score=1.2)
    habitat.schedule_work(
        store,
        ACTOR,
        "MACRO-1",
        kind="prune",
        keeper_code="ANA",
        scheduled_on="2023-08-25",
    )
    due = habitat.due_habitat(store, as_of="2023-10-15")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("ROCK-1", "inspection-overdue") in kinds
    assert ("ROCK-1", "feature-flagged") in kinds
    assert ("MACRO-1", "algae-high") in kinds
    assert ("MACRO-1", "work-overdue") in kinds
    assert ("STALE-1", "planned-stale") in kinds
    assert due[0]["overdue"] is True
    report = habitat.habitat_report(store, as_of="2023-10-15", days=90)
    assert report["features"] == 3
    assert report["active"] == 2
    assert report["planned"] == 1
    assert report["flagged"] == 1
    assert report["inspections_in_window"] == 2
    assert report["inspection_compliance_percent"] == 0.0
    assert report["avg_algae_percent"] == 45.0
    by_tank = {row["tank_code"]: row for row in report["coverage_by_tank"]}
    assert by_tank["REEF-1"]["coverage_percent"] == 65.0
    by_kind = {row["kind"]: row for row in report["coverage_by_kind"]}
    assert by_kind["rockwork"]["features"] == 1
    assert report["due"] == len(due)
    assert ops.domain_violations(store) == []


def test_cli_habitat(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*args: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *args])

    assert run("exhibit", "create", "REEF", "--name", "Reef Gallery") == 0
    assert (
        run(
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Main Reef",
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
    assert run("keeper", "create", "ANA", "--name", "Ana") == 0
    assert (
        run(
            "habitat",
            "create",
            "ROCK-1",
            "--tank",
            "REEF-1",
            "--name",
            "Main rockwork",
            "--kind",
            "rockwork",
            "--material",
            "live rock",
            "--footprint-m2",
            "12.5",
            "--coverage-percent",
            "40",
            "--planned-on",
            DAY,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "ROCK-1" in out and "planned" in out
    assert run("habitat", "install", "ROCK-1", "--keeper", "ANA", "--on", DAY) == 0
    assert (
        run(
            "habitat",
            "inspect",
            "ROCK-1",
            "--keeper",
            "ANA",
            "--cover-percent",
            "80",
            "--algae-percent",
            "85",
            "--stability-score",
            "4",
            "--condition-score",
            "4",
            "--on",
            "2023-08-20",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "prune" in out
    assert run("habitat", "list", "--tank", "REEF-1", "--flagged") == 0
    assert "ROCK-1" in capsys.readouterr().out
    assert run("habitat", "show", "ROCK-1", "--as-of", "2023-08-21") == 0
    assert run("habitat", "inspections", "--feature", "ROCK-1") == 0
    assert (
        run(
            "habitat",
            "work-schedule",
            "ROCK-1",
            "--kind",
            "repair",
            "--keeper",
            "ANA",
            "--on",
            "2023-08-25",
        )
        == 0
    )
    assert run("habitat", "work-list", "--status", "scheduled") == 0
    assert "repair" in capsys.readouterr().out
    assert (
        run("habitat", "work-complete", "1", "--keeper", "ANA", "--on", "2023-08-25")
        == 0
    )
    assert run("habitat", "due", "--as-of", "2023-12-01") == 0
    assert "inspection-overdue" in capsys.readouterr().out
    # JSON report shape.
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "habitat",
                "report",
                "--as-of",
                "2023-09-01",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["active"] == 1
    assert payload["coverage_by_tank"][0]["coverage_percent"] == 40.0
    assert run("habitat", "show", "GHOST") == 1
    capsys.readouterr()
