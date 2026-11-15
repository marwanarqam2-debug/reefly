"""Dive operations: team plans, certification gates, checklist, cylinders."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import diveops, keepers, ops, tanks
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-10"


def seeded():
    store = make_store()
    seed_tank(store)
    keepers.create_keeper(
        store,
        ACTOR,
        code="ANA",
        name="Ana",
        role="diver",
        dive_cert_level="divemaster",
        dive_cert_expires_on="2024-01-01",
        first_aid_expires_on="2024-01-01",
    )
    keepers.create_keeper(
        store,
        ACTOR,
        code="BEN",
        name="Ben",
        role="diver",
        dive_cert_level="advanced",
        dive_cert_expires_on="2024-01-01",
    )
    keepers.create_keeper(
        store,
        ACTOR,
        code="CID",
        name="Cid",
        role="diver",
        dive_cert_level="open-water",
        dive_cert_expires_on="2024-01-01",
    )
    keepers.create_keeper(
        store,
        ACTOR,
        code="DAN",
        name="Dan",
        role="senior-keeper",
        dive_cert_level="rescue",
        dive_cert_expires_on="2024-01-01",
        first_aid_expires_on="2024-01-01",
    )
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(
        store,
        ACTOR,
        code="FAY",
        name="Fay",
        role="diver",
        dive_cert_level="advanced",
        dive_cert_expires_on="2023-08-01",
    )
    for code in ("CYL-1", "CYL-2", "CYL-3"):
        diveops.create_cylinder(
            store,
            ACTOR,
            code=code,
            size_litres=12,
            last_visual_on="2023-06-01",
            last_hydro_on="2022-06-01",
        )
    diveops.create_cylinder(
        store,
        ACTOR,
        code="CYL-OLD",
        size_litres=10,
        last_visual_on="2022-01-01",
        last_hydro_on="2022-06-01",
    )
    return store


def ready_plan(store, code="DIVE-1", **kw):
    diveops.create_plan(
        store,
        ACTOR,
        code=code,
        tank_code="REEF-1",
        purpose=kw.pop("purpose", "cleaning"),
        planned_on=DAY,
        start_time=kw.pop("start_time", "10:00"),
        planned_duration_minutes=kw.pop("planned_duration_minutes", 45),
        max_depth_m=kw.pop("max_depth_m", 6),
        **kw,
    )
    diveops.add_team_member(store, ACTOR, code, keeper_code="ANA", role="diver")
    diveops.add_team_member(store, ACTOR, code, keeper_code="BEN", role="buddy")
    diveops.add_team_member(store, ACTOR, code, keeper_code="DAN", role="supervisor")
    for item in diveops.CHECKLIST:
        diveops.record_check(store, ACTOR, code, item=item, keeper_code="DAN", on=DAY)
    diveops.assign_cylinder(
        store, ACTOR, code, cylinder_code="CYL-1", keeper_code="ANA", start_bar=220
    )
    diveops.assign_cylinder(
        store, ACTOR, code, cylinder_code="CYL-2", keeper_code="BEN", start_bar=210
    )
    return diveops.get_plan(store, code)


def test_plan_and_team_rules() -> None:
    store = seeded()
    plan = ready_plan(store)
    assert plan["supervisor"] == "DAN"
    assert plan["in_water"] == ["ANA", "BEN"]
    assert plan["checklist_complete"] is True
    with pytest.raises(ConflictError):
        diveops.create_plan(
            store,
            ACTOR,
            code="DIVE-1",
            tank_code="REEF-1",
            purpose="cleaning",
            planned_on=DAY,
            start_time="12:00",
        )
    with pytest.raises(NotFoundError):
        diveops.get_plan(store, "NOPE")
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-2",
        tank_code="REEF-1",
        purpose="inspection",
        planned_on=DAY,
        start_time="10:30",
    )
    # Overlapping team membership is refused.
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(store, ACTOR, "DIVE-2", keeper_code="ANA", role="diver")
    assert exc.value.code == "team_overlap"
    # No certificate, expired certificate, underqualified supervisor.
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(store, ACTOR, "DIVE-2", keeper_code="EVE", role="diver")
    assert exc.value.code == "no_dive_cert"
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(store, ACTOR, "DIVE-2", keeper_code="FAY", role="buddy")
    assert exc.value.code == "dive_cert_expired"
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(
            store, ACTOR, "DIVE-2", keeper_code="CID", role="supervisor"
        )
    assert exc.value.code == "supervisor_underqualified"
    # The supervisor does not dive: one person, one role.
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(store, ACTOR, "DIVE-1", keeper_code="DAN", role="buddy")
    assert exc.value.code == "already_on_team"
    with pytest.raises(ConflictError) as exc:
        diveops.add_team_member(
            store, ACTOR, "DIVE-1", keeper_code="ANA", role="supervisor"
        )
    assert exc.value.code == "already_on_team"


def test_tank_gates() -> None:
    store = seeded()
    seed_tank(store, code="QT-1", name="Quarantine", status="quarantine")
    with pytest.raises(ConflictError) as exc:
        diveops.create_plan(
            store,
            ACTOR,
            code="DIVE-Q",
            tank_code="QT-1",
            purpose="cleaning",
            planned_on=DAY,
            start_time="10:00",
        )
    assert exc.value.code == "tank_quarantine"
    seed_tank(store, code="MAINT-1", name="Works", status="maintenance")
    with pytest.raises(ConflictError) as exc:
        diveops.create_plan(
            store,
            ACTOR,
            code="DIVE-M",
            tank_code="MAINT-1",
            purpose="feeding",
            planned_on=DAY,
            start_time="10:00",
        )
    assert exc.value.code == "tank_maintenance"
    repair = diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-M",
        tank_code="MAINT-1",
        purpose="repair",
        planned_on=DAY,
        start_time="10:00",
    )
    assert repair["status"] == "draft"
    assert tanks.get_tank(store, "MAINT-1")["status"] == "maintenance"


def test_approval_gates() -> None:
    store = seeded()
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-1",
        tank_code="REEF-1",
        purpose="cleaning",
        planned_on=DAY,
        start_time="10:00",
    )
    diveops.add_team_member(store, ACTOR, "DIVE-1", keeper_code="ANA", role="diver")
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    assert exc.value.code == "buddy_rule"
    diveops.add_team_member(store, ACTOR, "DIVE-1", keeper_code="BEN", role="buddy")
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    assert exc.value.code == "supervisor_missing"
    diveops.add_team_member(
        store, ACTOR, "DIVE-1", keeper_code="DAN", role="supervisor"
    )
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="DAN", on=DAY)
    assert exc.value.code == "approver_is_supervisor"
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    assert exc.value.code == "checklist_incomplete"
    for item in diveops.CHECKLIST:
        diveops.record_check(
            store, ACTOR, "DIVE-1", item=item, keeper_code="ANA", on=DAY
        )
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    assert exc.value.code == "cylinder_missing"
    diveops.assign_cylinder(
        store, ACTOR, "DIVE-1", cylinder_code="CYL-1", keeper_code="ANA", start_bar=220
    )
    diveops.assign_cylinder(
        store, ACTOR, "DIVE-1", cylinder_code="CYL-2", keeper_code="BEN", start_bar=220
    )
    approved = diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    assert approved["status"] == "approved" and approved["approved_by"] == "EVE"
    with pytest.raises(ConflictError):
        diveops.add_team_member(
            store, ACTOR, "DIVE-1", keeper_code="CID", role="standby"
        )
    assert ops.domain_violations(store) == []


def test_cert_depth_and_duration_limits() -> None:
    store = seeded()
    # Open-water buddy caps the plan at 18 m / 45 minutes.
    diveops.create_plan(
        store,
        ACTOR,
        code="DEEP-1",
        tank_code="REEF-1",
        purpose="survey",
        planned_on=DAY,
        start_time="10:00",
        planned_duration_minutes=45,
        max_depth_m=25,
    )
    diveops.add_team_member(store, ACTOR, "DEEP-1", keeper_code="ANA", role="diver")
    diveops.add_team_member(store, ACTOR, "DEEP-1", keeper_code="CID", role="buddy")
    diveops.add_team_member(
        store, ACTOR, "DEEP-1", keeper_code="DAN", role="supervisor"
    )
    for item in diveops.CHECKLIST:
        diveops.record_check(
            store, ACTOR, "DEEP-1", item=item, keeper_code="DAN", on=DAY
        )
    diveops.assign_cylinder(
        store, ACTOR, "DEEP-1", cylinder_code="CYL-1", keeper_code="ANA", start_bar=220
    )
    diveops.assign_cylinder(
        store, ACTOR, "DEEP-1", cylinder_code="CYL-2", keeper_code="CID", start_bar=220
    )
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(store, ACTOR, "DEEP-1", approver_code="EVE", on=DAY)
    assert exc.value.code == "depth_over_cert_limit"
    diveops.create_plan(
        store,
        ACTOR,
        code="LONG-1",
        tank_code="REEF-1",
        purpose="survey",
        planned_on="2023-08-11",
        start_time="10:00",
        planned_duration_minutes=90,
        max_depth_m=6,
    )
    diveops.add_team_member(store, ACTOR, "LONG-1", keeper_code="ANA", role="diver")
    diveops.add_team_member(store, ACTOR, "LONG-1", keeper_code="CID", role="buddy")
    diveops.add_team_member(
        store, ACTOR, "LONG-1", keeper_code="DAN", role="supervisor"
    )
    for item in diveops.CHECKLIST:
        diveops.record_check(
            store, ACTOR, "LONG-1", item=item, keeper_code="DAN", on="2023-08-11"
        )
    diveops.assign_cylinder(
        store, ACTOR, "LONG-1", cylinder_code="CYL-1", keeper_code="ANA", start_bar=220
    )
    diveops.assign_cylinder(
        store, ACTOR, "LONG-1", cylinder_code="CYL-2", keeper_code="CID", start_bar=220
    )
    with pytest.raises(ConflictError) as exc:
        diveops.approve_plan(
            store, ACTOR, "LONG-1", approver_code="EVE", on="2023-08-11"
        )
    assert exc.value.code == "duration_over_cert_limit"


def test_cylinder_rules() -> None:
    store = seeded()
    old = diveops.get_cylinder(store, "CYL-OLD", as_of=DAY)
    assert old["inspection_overdue"] is True
    ready_plan(store)
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-2",
        tank_code="REEF-1",
        purpose="inspection",
        planned_on="2023-08-11",
        start_time="10:00",
    )
    diveops.add_team_member(store, ACTOR, "DIVE-2", keeper_code="ANA", role="diver")
    with pytest.raises(ConflictError) as exc:
        diveops.assign_cylinder(
            store,
            ACTOR,
            "DIVE-2",
            cylinder_code="CYL-OLD",
            keeper_code="ANA",
            start_bar=220,
        )
    assert exc.value.code == "cylinder_inspection_overdue"
    with pytest.raises(ConflictError) as exc:
        diveops.assign_cylinder(
            store,
            ACTOR,
            "DIVE-2",
            cylinder_code="CYL-3",
            keeper_code="ANA",
            start_bar=120,
        )
    assert exc.value.code == "cylinder_pressure_low"
    with pytest.raises(ConflictError) as exc:
        diveops.assign_cylinder(
            store,
            ACTOR,
            "DIVE-2",
            cylinder_code="CYL-3",
            keeper_code="DAN",
            start_bar=220,
        )
    assert exc.value.code == "not_in_water"
    diveops.record_inspection(
        store, ACTOR, "CYL-OLD", kind="visual", on=DAY, keeper_code="ANA"
    )
    assert (
        diveops.get_cylinder(store, "CYL-OLD", as_of=DAY)["inspection_overdue"] is False
    )
    with pytest.raises(ValidationError):
        diveops.record_inspection(
            store, ACTOR, "CYL-OLD", kind="visual", on="2023-01-01", keeper_code="ANA"
        )
    with pytest.raises(ConflictError) as exc:
        diveops.set_cylinder_status(
            store, ACTOR, "CYL-1", "quarantined", reason="valve stiff"
        )
    assert exc.value.code == "cylinder_assigned"


def test_execution_flow() -> None:
    store = seeded()
    ready_plan(store)
    with pytest.raises(ConflictError):
        diveops.enter_water(store, ACTOR, "DIVE-1", on=DAY)
    diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    with pytest.raises(ConflictError) as exc:
        diveops.enter_water(store, ACTOR, "DIVE-1", on="2023-08-11")
    assert exc.value.code == "entry_off_plan"
    entered = diveops.enter_water(store, ACTOR, "DIVE-1", on=DAY, start_time="10:05")
    assert entered["status"] == "in_water" and entered["entered_minute"] == 605
    with pytest.raises(ConflictError) as exc:
        diveops.complete_plan(store, ACTOR, "DIVE-1", actual_duration_minutes=40)
    assert exc.value.code == "end_pressure_missing"
    diveops.record_end_pressure(store, ACTOR, "DIVE-1", keeper_code="ANA", end_bar=90)
    with pytest.raises(ValidationError):
        diveops.record_end_pressure(
            store, ACTOR, "DIVE-1", keeper_code="BEN", end_bar=300
        )
    diveops.record_end_pressure(store, ACTOR, "DIVE-1", keeper_code="BEN", end_bar=40)
    with pytest.raises(ConflictError) as exc:
        diveops.complete_plan(store, ACTOR, "DIVE-1", actual_duration_minutes=40)
    assert exc.value.code == "below_reserve"
    # Correct the misread gauge, then complete normally.
    diveops.record_end_pressure(store, ACTOR, "DIVE-1", keeper_code="BEN", end_bar=80)
    completed = diveops.complete_plan(
        store,
        ACTOR,
        "DIVE-1",
        actual_duration_minutes=42,
        findings="glass scrubbed, one loose bolt",
        visibility_m=12,
        water_temp_c=25.5,
    )
    assert completed["status"] == "completed"
    assert ops.domain_violations(store) == []


def test_abort_cancel_and_due() -> None:
    store = seeded()
    ready_plan(store)
    diveops.approve_plan(store, ACTOR, "DIVE-1", approver_code="EVE", on=DAY)
    aborted = diveops.abort_plan(
        store, ACTOR, "DIVE-1", reason="lightning over the roof"
    )
    assert aborted["status"] == "aborted"
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-2",
        tank_code="REEF-1",
        purpose="cleaning",
        planned_on=DAY,
        start_time="14:00",
    )
    cancelled = diveops.cancel_plan(
        store, ACTOR, "DIVE-2", reason="tank closed for works"
    )
    assert cancelled["status"] == "cancelled"
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-3",
        tank_code="REEF-1",
        purpose="cleaning",
        planned_on="2023-08-09",
        start_time="09:00",
    )
    due = diveops.due_diveops(store, as_of=DAY)
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("DIVE-3", "plan-unapproved") in kinds
    assert ("CYL-OLD", "cylinder-inspection-overdue") in kinds
    report = diveops.diveops_report(store, as_of=DAY, days=90)
    assert report["plans"] == 3 and report["aborted"] == 1
    assert report["cancelled"] == 1
    assert ops.domain_violations(store) == []


def test_checklist_signer_must_be_on_team() -> None:
    store = seeded()
    diveops.create_plan(
        store,
        ACTOR,
        code="DIVE-1",
        tank_code="REEF-1",
        purpose="cleaning",
        planned_on=DAY,
        start_time="10:00",
    )
    with pytest.raises(ConflictError) as exc:
        diveops.record_check(
            store, ACTOR, "DIVE-1", item="buddy-check", keeper_code="ANA", on=DAY
        )
    assert exc.value.code == "checker_not_on_team"
    diveops.add_team_member(store, ACTOR, "DIVE-1", keeper_code="ANA", role="diver")
    diveops.record_check(
        store, ACTOR, "DIVE-1", item="buddy-check", keeper_code="ANA", on=DAY
    )
    with pytest.raises(ConflictError):
        diveops.record_check(
            store, ACTOR, "DIVE-1", item="buddy-check", keeper_code="ANA", on=DAY
        )
    removed = diveops.remove_team_member(
        store, ACTOR, "DIVE-1", keeper_code="ANA", reason="sick"
    )
    assert removed["team"] == []
    with pytest.raises(NotFoundError):
        diveops.remove_team_member(
            store, ACTOR, "DIVE-1", keeper_code="ANA", reason="again"
        )


def test_diveops_cli(tmp_path, capsys) -> None:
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
    for code, level in (("ANA", "divemaster"), ("BEN", "advanced"), ("DAN", "rescue")):
        assert (
            run(
                "keeper",
                "create",
                code,
                "--name",
                code,
                "--role",
                "diver",
                "--dive-cert-level",
                level,
                "--dive-cert-expires-on",
                "2024-01-01",
                "--first-aid-expires-on",
                "2024-01-01",
            )
            == 0
        )
    assert run("keeper", "create", "EVE", "--name", "Eve") == 0
    for code in ("CYL-1", "CYL-2"):
        assert (
            run(
                "diveplan",
                "cylinder-create",
                code,
                "--size-litres",
                "12",
                "--last-visual-on",
                "2023-06-01",
                "--last-hydro-on",
                "2022-06-01",
            )
            == 0
        )
    assert (
        run(
            "diveplan",
            "plan-create",
            "DIVE-1",
            "--tank",
            "REEF-1",
            "--purpose",
            "cleaning",
            "--on",
            DAY,
            "--start-time",
            "10:00",
        )
        == 0
    )
    assert (
        run("diveplan", "team-add", "DIVE-1", "--keeper", "ANA", "--role", "diver") == 0
    )
    assert (
        run("diveplan", "team-add", "DIVE-1", "--keeper", "BEN", "--role", "buddy") == 0
    )
    assert (
        run("diveplan", "team-add", "DIVE-1", "--keeper", "DAN", "--role", "supervisor")
        == 0
    )
    for item in diveops.CHECKLIST:
        assert (
            run(
                "diveplan",
                "check",
                "DIVE-1",
                "--item",
                item,
                "--keeper",
                "DAN",
                "--on",
                DAY,
            )
            == 0
        )
    assert (
        run(
            "diveplan",
            "cylinder-assign",
            "DIVE-1",
            "--cylinder",
            "CYL-1",
            "--keeper",
            "ANA",
            "--start-bar",
            "220",
        )
        == 0
    )
    assert (
        run(
            "diveplan",
            "cylinder-assign",
            "DIVE-1",
            "--cylinder",
            "CYL-2",
            "--keeper",
            "BEN",
            "--start-bar",
            "220",
        )
        == 0
    )
    assert run("diveplan", "approve", "DIVE-1", "--keeper", "EVE", "--on", DAY) == 0
    assert run("diveplan", "enter", "DIVE-1", "--on", DAY) == 0
    assert (
        run("diveplan", "cylinder-end", "DIVE-1", "--keeper", "ANA", "--end-bar", "90")
        == 0
    )
    assert (
        run("diveplan", "cylinder-end", "DIVE-1", "--keeper", "BEN", "--end-bar", "85")
        == 0
    )
    assert (
        run(
            "diveplan",
            "complete",
            "DIVE-1",
            "--duration-minutes",
            "40",
            "--findings",
            "glass scrubbed",
        )
        == 0
    )
    assert run("diveplan", "plans", "--status", "completed") == 0
    assert run("diveplan", "plan-show", "DIVE-1") == 0
    assert run("diveplan", "cylinders", "--as-of", DAY) == 0
    assert run("diveplan", "due", "--as-of", DAY) == 0
    assert run("diveplan", "report", "--as-of", DAY) == 0
    assert run("diveplan", "cancel", "DIVE-1", "--reason", "too late") == 2
    assert run("diveplan", "plan-show", "NOPE") == 1
    capsys.readouterr()
