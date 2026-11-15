"""Emergency: playbooks, critical steps, impact and review actions."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import (
    cli,
    emergency,
    equipment,
    keepers,
    safety,
    specimens,
    water,
)
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-07-10"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2", name="Second Reef Tank")
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="male",
        quantity=2,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="female",
    )
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Return pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2023-01-01",
    )
    emergency.create_playbook(
        store,
        ACTOR,
        code="PB-PUMP",
        name="Pump failure response",
        trigger_kind="pump-failure",
        severity="high",
        response_target_minutes=60,
        review_interval_days=90,
        last_reviewed_on="2023-01-01",
    )
    emergency.add_step(
        store,
        ACTOR,
        "PB-PUMP",
        seq=1,
        title="Start backup pump",
        role="life-support",
        due_minutes=15,
        critical=True,
    )
    emergency.add_step(
        store,
        ACTOR,
        "PB-PUMP",
        seq=2,
        title="Check oxygen and flow",
        role="keeper",
        due_minutes=30,
        critical=True,
    )
    emergency.add_step(
        store,
        ACTOR,
        "PB-PUMP",
        seq=3,
        title="Log readings for the vet",
        role="keeper",
        due_minutes=120,
    )
    return store


def step_id(store, seq):
    return store.scalar(
        "SELECT id FROM playbook_steps WHERE playbook_code = 'PB-PUMP'" " AND seq = ?",
        (seq,),
    )


def declared(store, code="EM-1"):
    return emergency.declare(
        store,
        ACTOR,
        code=code,
        trigger_kind="pump-failure",
        tank_code="REEF-1",
        equipment_code="PUMP-1",
        declared_on=DAY,
        declared_time="10:00",
        summary="return pump tripped",
    )


def stabilised(store, code="EM-1"):
    declared(store, code=code)
    emergency.respond(store, ACTOR, code)
    emergency.complete_step(
        store, ACTOR, code, step_id(store, 1), on=DAY, at_time="10:10"
    )
    emergency.complete_step(
        store, ACTOR, code, step_id(store, 2), on=DAY, at_time="10:25"
    )
    return emergency.stabilise(store, ACTOR, code, on=DAY, at_time="10:40")


def test_playbook_scope_matching_and_review_due():
    store = seeded()
    emergency.create_playbook(
        store,
        ACTOR,
        code="PB-PUMP-REEF",
        name="Reef pump response",
        trigger_kind="pump-failure",
        tank_code="REEF-1",
        last_reviewed_on="2023-07-01",
    )
    matched = emergency.matching_playbook(
        store, trigger_kind="pump-failure", tank_code="REEF-1"
    )
    assert matched["code"] == "PB-PUMP-REEF"
    matched = emergency.matching_playbook(
        store, trigger_kind="pump-failure", tank_code="REEF-2"
    )
    assert matched["code"] == "PB-PUMP"
    assert emergency.matching_playbook(store, trigger_kind="leak") is None
    playbook = emergency.get_playbook(store, "PB-PUMP", as_of=DAY)
    assert playbook["next_review_on"] == "2023-04-01"
    assert playbook["review_due"] is True
    assert playbook["critical_step_count"] == 2
    due = emergency.list_playbooks(store, review_due=True, as_of=DAY)
    assert [p["code"] for p in due] == ["PB-PUMP"]
    emergency.review_playbook(store, ACTOR, "PB-PUMP", on=DAY)
    reviewed = emergency.get_playbook(store, "PB-PUMP", as_of=DAY)
    assert reviewed["review_due"] is False
    with pytest.raises(ConflictError):
        emergency.add_step(store, ACTOR, "PB-PUMP", seq=1, title="Duplicate")
    with pytest.raises(ValidationError):
        emergency.create_playbook(
            store,
            ACTOR,
            code="PB-BAD",
            name="Bad scope",
            trigger_kind="leak",
            tank_code="REEF-1",
            exhibit_code="REEF",
        )


def test_declare_snapshots_risk_and_marks_equipment_down():
    store = seeded()
    incident = safety.report_incident(
        store,
        ACTOR,
        kind="equipment-failure",
        severity="high",
        title="Return pump tripped",
        tank_code="REEF-1",
        equipment_code="PUMP-1",
        occurred_on=DAY,
        occurred_time="09:58",
    )
    event = emergency.declare(
        store,
        ACTOR,
        code="EM-1",
        trigger_kind="pump-failure",
        tank_code="REEF-1",
        equipment_code="PUMP-1",
        incident_id=incident["id"],
        declared_on=DAY,
        declared_time="10:00",
    )
    assert event["playbook_code"] == "PB-PUMP"
    assert event["animals_at_risk"] == 3
    assert event["severity"] == "high"
    assert equipment.get_equipment(store, "PUMP-1")["status"] == "down"
    with pytest.raises(ConflictError) as exc:
        declared(store, code="EM-2")
    assert exc.value.code == "emergency_duplicate"
    with pytest.raises(ConflictError) as exc:
        emergency.declare(
            store,
            ACTOR,
            code="EM-3",
            trigger_kind="leak",
            tank_code="REEF-2",
            playbook_code="PB-PUMP",
            declared_on=DAY,
        )
    assert exc.value.code == "playbook_mismatch"
    escalated = emergency.escalate(
        store, ACTOR, "EM-1", reason="backup pump cavitating"
    )
    assert escalated["escalation_level"] == 1
    assert escalated["severity"] == "critical"
    with pytest.raises(ValidationError):
        emergency.escalate(store, ACTOR, "EM-1", reason="")


def test_critical_steps_gate_stabilisation():
    store = seeded()
    declared(store)
    with pytest.raises(ConflictError) as exc:
        emergency.complete_step(store, ACTOR, "EM-1", step_id(store, 1))
    assert exc.value.code == "not_responding"
    emergency.respond(store, ACTOR, "EM-1")
    with pytest.raises(ConflictError) as exc:
        emergency.complete_step(store, ACTOR, "EM-1", step_id(store, 2))
    assert exc.value.code == "step_order"
    with pytest.raises(ConflictError) as exc:
        emergency.complete_step(
            store,
            ACTOR,
            "EM-1",
            step_id(store, 1),
            skip=True,
            reason="no time",
        )
    assert exc.value.code == "critical_step"
    with pytest.raises(ConflictError) as exc:
        emergency.stabilise(store, ACTOR, "EM-1", on=DAY, at_time="10:20")
    assert exc.value.code == "critical_steps_open"
    overdue = emergency.overdue_steps(store, as_of=DAY, at_time="10:20")
    assert [row["seq"] for row in overdue] == [1]
    assert overdue[0]["minutes_overdue"] == 5
    done = emergency.complete_step(
        store, ACTOR, "EM-1", step_id(store, 1), on=DAY, at_time="10:22"
    )
    assert done["minutes_after_declaration"] == 22
    assert done["overdue"] is True
    with pytest.raises(ConflictError):
        emergency.complete_step(store, ACTOR, "EM-1", step_id(store, 1))
    emergency.complete_step(
        store, ACTOR, "EM-1", step_id(store, 2), on=DAY, at_time="10:35"
    )
    skipped = emergency.complete_step(
        store,
        ACTOR,
        "EM-1",
        step_id(store, 3),
        skip=True,
        reason="vet already on site",
        on=DAY,
        at_time="10:36",
    )
    assert skipped["outcome"] == "skipped"
    event = emergency.stabilise(store, ACTOR, "EM-1", on=DAY, at_time="10:40")
    assert event["status"] == "stabilised"
    assert event["stabilise_minutes"] == 40
    assert event["within_target"] is True
    assert len(emergency.list_step_completions(store, "EM-1")) == 3


def test_recovery_blocked_by_critical_water_alerts():
    store = seeded()
    stabilised(store)
    water.record_test(store, ACTOR, "REEF-1", ammonia=0.2)
    event = emergency.get_event(store, "EM-1")
    assert event["open_critical_water_alerts"] >= 1
    with pytest.raises(ConflictError) as exc:
        emergency.recover(store, ACTOR, "EM-1", on=DAY, at_time="12:00")
    assert exc.value.code == "water_alerts_open"
    recovered = emergency.recover(
        store,
        ACTOR,
        "EM-1",
        on=DAY,
        at_time="12:00",
        restore_equipment=True,
        override_reason="ammonia falling, backup filtration running",
    )
    assert recovered["status"] == "recovered"
    assert equipment.get_equipment(store, "PUMP-1")["status"] == "running"


def test_impact_assessment_and_closure():
    store = seeded()
    stabilised(store)
    emergency.recover(store, ACTOR, "EM-1", on=DAY, at_time="12:00")
    with pytest.raises(ConflictError) as exc:
        emergency.close(store, ACTOR, "EM-1", review_summary="pump replaced", on=DAY)
    assert exc.value.code == "impact_incomplete"
    moved = emergency.assess_impact(
        store,
        ACTOR,
        "EM-1",
        "CLOWN-2",
        outcome="moved",
        destination_tank_code="REEF-2",
        on=DAY,
    )
    assert moved["destination_tank_code"] == "REEF-2"
    assert specimens.get_specimen(store, "CLOWN-2")["tank_code"] == "REEF-2"
    with pytest.raises(ConflictError):
        emergency.assess_impact(
            store, ACTOR, "EM-1", "CLOWN-2", outcome="unaffected", on=DAY
        )
    emergency.assess_impact(store, ACTOR, "EM-1", "CLOWN-1", outcome="stressed", on=DAY)
    with pytest.raises(ValidationError):
        emergency.close(store, ACTOR, "EM-1", review_summary="", on=DAY)
    closed = emergency.close(
        store,
        ACTOR,
        "EM-1",
        review_summary="backup pump held; main pump replaced",
        on="2023-07-11",
    )
    assert closed["status"] == "closed"
    assert closed["impact_assessed"] == 2
    report = emergency.emergency_report(store, as_of="2023-07-11")
    assert report["impact_outcomes"] == {"moved": 1, "stressed": 1}
    assert report["mean_stabilise_minutes"] == 40.0
    assert report["within_target_percent"] == 100.0


def test_death_impact_records_mortality():
    store = seeded()
    stabilised(store)
    emergency.assess_impact(
        store,
        ACTOR,
        "EM-1",
        "CLOWN-2",
        outcome="deceased",
        on=DAY,
        notes="found after flow restored",
    )
    clown = specimens.get_specimen(store, "CLOWN-2")
    assert clown["status"] == "deceased"
    mortality = store.one(
        "SELECT * FROM mortality_records WHERE specimen_code = 'CLOWN-2'"
    )
    assert "EM-1" in mortality["cause"]
    with pytest.raises(ValidationError):
        emergency.assess_impact(
            store, ACTOR, "EM-1", "CLOWN-1", outcome="moved", on=DAY
        )


def test_review_actions_owners_and_overdue():
    store = seeded()
    stabilised(store)
    keepers.create_keeper(
        store,
        ACTOR,
        code="BEN",
        name="Ben Diver",
        role="diver",
        hired_on="2022-01-01",
    )
    with pytest.raises(ValidationError):
        emergency.add_review_action(
            store,
            ACTOR,
            "EM-1",
            title="Fit flow alarm",
            due_on="2023-07-20",
        )
    action = emergency.add_review_action(
        store,
        ACTOR,
        "EM-1",
        title="Fit flow alarm",
        due_on="2023-07-20",
        owner_keeper_code="BEN",
    )
    emergency.add_review_action(
        store,
        ACTOR,
        "EM-1",
        title="Re-train night shift",
        due_on="2023-07-15",
        owner_name="Duty manager",
    )
    overdue = emergency.list_review_actions(store, overdue_as_of="2023-07-21")
    assert len(overdue) == 2
    done = emergency.set_review_action_status(
        store, ACTOR, action["id"], "done", on="2023-07-19"
    )
    assert done["completed_by"] == ACTOR
    with pytest.raises(ConflictError):
        emergency.set_review_action_status(
            store, ACTOR, action["id"], "done", on="2023-07-19"
        )
    report = emergency.emergency_report(store, as_of="2023-07-21")
    assert len(report["overdue_review_actions"]) == 1
    assert report["live_events"][0]["code"] == "EM-1"
    with pytest.raises(NotFoundError):
        emergency.get_event(store, "NOPE-1")
    with pytest.raises(ConflictError):
        emergency.retire_playbook(store, ACTOR, "PB-PUMP")


def test_cli_emergency_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*args):
        assert cli.main([*base, *args]) == 0
        return capsys.readouterr().out

    run("init")
    run(
        "exhibit",
        "create",
        "REEF",
        "--name",
        "Reef Gallery",
        "--visitor-capacity",
        "400",
    )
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
        "emergency",
        "playbook-create",
        "PB-LEAK",
        "--name",
        "Leak response",
        "--trigger",
        "leak",
        "--last-reviewed-on",
        "2023-07-01",
    )
    out = run(
        "emergency",
        "step-add",
        "PB-LEAK",
        "--seq",
        "1",
        "--title",
        "Isolate the seam",
        "--role",
        "life-support",
        "--due-minutes",
        "20",
        "--critical",
    )
    assert "Isolate the seam" in out
    out = run("emergency", "match", "--trigger", "leak", "--tank", "REEF-1")
    assert "PB-LEAK" in out
    run(
        "emergency",
        "declare",
        "EM-1",
        "--trigger",
        "leak",
        "--tank",
        "REEF-1",
        "--on",
        DAY,
        "--at-time",
        "10:00",
    )
    run("emergency", "respond", "EM-1")
    run("emergency", "step-done", "EM-1", "1", "--on", DAY, "--at-time", "10:10")
    out = run(
        "--json", "emergency", "stabilise", "EM-1", "--on", DAY, "--at-time", "10:30"
    )
    assert '"within_target": true' in out
    out = run("emergency", "report", "--as-of", DAY)
    assert "live_events" in out
    assert cli.main([*base, "emergency", "match", "--trigger", "power-loss"]) == 1
    capsys.readouterr()
