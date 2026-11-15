"""Safety: incidents, corrective actions, drills, hazards."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, safety, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seeded() -> Store:
    store = make_store()
    seed_tank(store)
    seed_species(store)
    keepers.create_keeper(
        store,
        ACTOR,
        code="BEN",
        name="Ben Diver",
        role="diver",
        dive_cert_level="rescue",
        dive_cert_expires_on="2024-01-01",
        hired_on="2024-01-01",
    )
    return store


def leak(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "kind": "water-leak",
        "severity": "high",
        "title": "Seam leak on main reef",
        "tank_code": "REEF-1",
        "occurred_on": "2023-07-01",
        "estimated_cost": "1200.00",
    }
    kwargs.update(overrides)
    return safety.report_incident(store, ACTOR, **kwargs)


def test_incident_happy_path_to_closed() -> None:
    store = seeded()
    inc = leak(store)
    assert inc["code"] == "INC-0001"
    assert inc["exhibit_code"] == "REEF"  # derived from the tank
    assert inc["contain_by"] == "2023-07-02"  # high: one day
    assert inc["regulatory_required"] is False
    contained = safety.contain_incident(
        store,
        ACTOR,
        inc["id"],
        containment="isolated the seam, sump pumps on",
        on="2023-07-01",
    )
    assert contained["days_to_contain"] == 0
    safety.investigate_incident(store, ACTOR, inc["id"], on="2023-07-02")
    action = safety.add_action(
        store,
        ACTOR,
        inc["id"],
        title="Re-seal the seam",
        due_on="2023-07-10",
        owner_keeper_code="BEN",
    )
    assert action["owner_name"] == "Ben Diver"
    resolved = safety.resolve_incident(
        store,
        ACTOR,
        inc["id"],
        root_cause="silicone fatigue",
        resolution="drained 10%, re-sealed, pressure tested",
        on="2023-07-05",
    )
    assert resolved["days_to_resolve"] == 4
    with pytest.raises(ConflictError) as exc:
        safety.close_incident(store, ACTOR, inc["id"])
    assert exc.value.code == "open_actions"
    safety.set_action_status(
        store, ACTOR, action["id"], "done", note="sealed and cured", on="2023-07-09"
    )
    closed = safety.close_incident(store, ACTOR, inc["id"], on="2023-07-10")
    assert closed["status"] == "closed"
    detail = safety.get_incident(store, inc["id"])
    assert [e["to_status"] for e in detail["events"]] == [
        "reported",
        "contained",
        "investigating",
        "resolved",
        "closed",
    ]
    with pytest.raises(ConflictError):
        safety.add_action(
            store,
            ACTOR,
            inc["id"],
            title="too late",
            due_on="2023-07-20",
            owner_name="Ana",
        )


def test_regulatory_derivation_blocks_close() -> None:
    store = seeded()
    escape = safety.report_incident(
        store,
        ACTOR,
        kind="animal-escape",
        severity="medium",
        title="Octopus out of tank",
        animals_affected=1,
        occurred_on="2023-07-01",
    )
    assert escape["regulatory_required"] is True
    injury = safety.report_incident(
        store,
        ACTOR,
        kind="visitor-injury",
        severity="high",
        title="Visitor slipped on wet floor",
        people_affected=1,
        occurred_on="2023-07-01",
    )
    assert injury["regulatory_required"] is True
    minor = safety.report_incident(
        store,
        ACTOR,
        kind="visitor-injury",
        severity="low",
        title="Minor bump",
        people_affected=1,
        occurred_on="2023-07-01",
    )
    assert minor["regulatory_required"] is False

    safety.contain_incident(
        store,
        ACTOR,
        escape["id"],
        containment="recovered to holding",
        on="2023-07-01",
    )
    safety.resolve_incident(
        store,
        ACTOR,
        escape["id"],
        root_cause="lid left ajar",
        resolution="weighted lid fitted",
        on="2023-07-03",
    )
    with pytest.raises(ConflictError) as exc:
        safety.close_incident(store, ACTOR, escape["id"])
    assert exc.value.code == "regulatory_report_missing"
    safety.record_regulatory_report(store, ACTOR, escape["id"], on="2023-07-04")
    with pytest.raises(ConflictError):
        safety.record_regulatory_report(store, ACTOR, escape["id"])
    assert safety.close_incident(store, ACTOR, escape["id"])["status"] == "closed"


def test_incident_validation() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        leak(store, occurred_on="2999-01-01")
    with pytest.raises(ValidationError):
        safety.report_incident(
            store,
            ACTOR,
            kind="staff-injury",
            severity="low",
            title="x",
            occurred_on="2023-07-01",
        )
    with pytest.raises(ValidationError):
        safety.report_incident(
            store,
            ACTOR,
            kind="animal-escape",
            severity="low",
            title="x",
            occurred_on="2023-07-01",
        )
    with pytest.raises(ValidationError):
        leak(store, occurred_time="25:99")
    with pytest.raises(ValidationError):
        safety.report_incident(
            store,
            ACTOR,
            kind="water-leak",
            severity="low",
            title="x",
            tank_code="REEF-1",
            exhibit_code="REEF",
            occurred_on="2023-07-01",
            estimated_cost="-5.00",
        )
    with pytest.raises(NotFoundError):
        safety.get_incident(store, 999)
    inc = leak(store)
    with pytest.raises(ConflictError) as exc:
        safety.resolve_incident(
            store,
            ACTOR,
            inc["id"],
            root_cause="x",
            resolution="y",
        )
    assert exc.value.code == "invalid_transition"  # must contain first
    safety.investigate_incident(store, ACTOR, inc["id"], on="2023-07-01")
    with pytest.raises(ConflictError) as exc:
        safety.resolve_incident(
            store,
            ACTOR,
            inc["id"],
            root_cause="x",
            resolution="y",
            on="2023-07-02",
        )
    assert exc.value.code == "not_contained"  # high severity


def test_overdue_safety() -> None:
    store = seeded()
    inc = leak(store)  # high, occurred 2023-07-01, contain by 07-02
    action = safety.add_action(
        store,
        ACTOR,
        inc["id"],
        title="Order sealant",
        due_on="2023-07-03",
        owner_name="Ana",
    )
    report = safety.overdue_safety(store, as_of="2023-07-10")
    assert [i["id"] for i in report["containment_overdue"]] == [inc["id"]]
    assert [a["id"] for a in report["actions_overdue"]] == [action["id"]]
    assert report["actions_overdue"][0]["days_overdue"] == 7
    assert report["total_overdue"] == 2
    early = safety.overdue_safety(store, as_of="2023-07-01")
    assert early["total_overdue"] == 0
    listed = safety.list_incidents(store, open_only=True, as_of="2023-07-10")
    assert listed[0]["containment_overdue"] is True
    assert listed[0]["resolution_overdue"] is False  # high: 14 days


def test_action_rules() -> None:
    store = seeded()
    inc = leak(store)
    with pytest.raises(ValidationError):
        safety.add_action(
            store,
            ACTOR,
            inc["id"],
            title="ownerless",
            due_on="2023-07-05",
        )
    action = safety.add_action(
        store,
        ACTOR,
        inc["id"],
        title="Inspect other seams",
        due_on="2023-07-05",
        owner_keeper_code="BEN",
    )
    safety.set_action_status(store, ACTOR, action["id"], "in-progress")
    with pytest.raises(ValidationError):
        safety.set_action_status(store, ACTOR, action["id"], "done")
    done = safety.set_action_status(
        store,
        ACTOR,
        action["id"],
        "done",
        note="all sound",
        on="2023-07-04",
    )
    assert done["completed_by"] == ACTOR
    with pytest.raises(ConflictError):
        safety.set_action_status(
            store,
            ACTOR,
            action["id"],
            "cancelled",
            note="again",
        )
    assert safety.list_actions(store, owner_keeper_code="BEN")[0]["id"] == action["id"]


def test_drills_cadence_and_failure_retry() -> None:
    store = seeded()
    drill = safety.schedule_drill(
        store,
        ACTOR,
        kind="animal-escape",
        scheduled_on="2023-07-10",
    )
    with pytest.raises(ConflictError):
        safety.schedule_drill(
            store,
            ACTOR,
            kind="animal-escape",
            scheduled_on="2023-07-10",
        )
    with pytest.raises(ValidationError):
        safety.complete_drill(store, ACTOR, drill["id"], result="fail")
    failed = safety.complete_drill(
        store,
        ACTOR,
        drill["id"],
        result="fail",
        participants=12,
        duration_minutes=45,
        findings="net team arrived without radios",
        on="2023-07-10",
    )
    assert failed["next_due_on"] == "2023-08-09"  # 30-day retry
    retry = safety.schedule_drill(
        store,
        ACTOR,
        kind="animal-escape",
        scheduled_on="2023-08-05",
    )
    passed = safety.complete_drill(
        store,
        ACTOR,
        retry["id"],
        result="pass",
        participants=14,
        on="2023-08-05",
    )
    assert passed["next_due_on"] == "2023-11-03"  # 90-day cadence
    compliance = {
        d["kind"]: d for d in safety.drill_compliance(store, as_of="2023-08-06")
    }
    assert compliance["animal-escape"]["overdue"] is False
    assert compliance["animal-escape"]["last_result"] == "pass"
    assert compliance["fire"]["overdue"] is True  # never run
    late = {d["kind"]: d for d in safety.drill_compliance(store, as_of="2023-12-01")}
    assert late["animal-escape"]["overdue"] is True
    assert late["animal-escape"]["days_overdue"] == 28
    cancelled = safety.schedule_drill(
        store,
        ACTOR,
        kind="fire",
        scheduled_on="2023-08-01",
    )
    safety.cancel_drill(store, ACTOR, cancelled["id"], reason="gallery refit")
    with pytest.raises(ConflictError):
        safety.complete_drill(store, ACTOR, cancelled["id"], result="pass")


def test_hazards_risk_bands_and_reviews() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        safety.create_hazard(
            store,
            ACTOR,
            code="HZ-SHARK",
            category="animal",
            description="Open-top shark tank walkway",
            likelihood=4,
            severity=5,
            tank_code="REEF-1",
            identified_on="2023-07-01",
        )
    assert exc.value.code == "controls_required"  # extreme needs controls
    hazard = safety.create_hazard(
        store,
        ACTOR,
        code="HZ-SHARK",
        category="animal",
        description="Open-top shark tank walkway",
        likelihood=4,
        severity=5,
        controls="railings, no lone working, lockable gate",
        tank_code="REEF-1",
        owner_keeper_code="BEN",
        identified_on="2023-07-01",
    )
    assert hazard["risk_score"] == 20
    assert hazard["risk_band"] == "extreme"
    assert hazard["review_due_on"] == "2023-07-31"  # 30 days
    with pytest.raises(ConflictError) as exc:
        safety.close_hazard(store, ACTOR, "HZ-SHARK", reason="looks fine")
    assert exc.value.code == "risk_too_high"
    reviewed = safety.review_hazard(
        store,
        ACTOR,
        "HZ-SHARK",
        residual_likelihood=1,
        residual_severity=5,
        controls="added mesh cover",
        on="2023-07-20",
    )
    assert reviewed["residual_score"] == 5
    assert reviewed["residual_band"] == "moderate"
    assert reviewed["status"] == "mitigated"
    closed = safety.close_hazard(
        store,
        ACTOR,
        "HZ-SHARK",
        reason="mesh cover permanent",
        on="2023-08-01",
    )
    assert closed["status"] == "closed"

    safety.create_hazard(
        store,
        ACTOR,
        code="HZ-WET",
        category="slip-trip",
        description="Wet floor by touch pool",
        likelihood=3,
        severity=2,
        identified_on="2023-07-01",
    )
    bands = safety.list_hazards(store, band="moderate", as_of="2023-07-02")
    assert [h["code"] for h in bands] == ["HZ-WET"]
    overdue = safety.list_hazards(store, as_of="2024-06-01")
    wet = [h for h in overdue if h["code"] == "HZ-WET"][0]
    assert wet["review_overdue"] is True
    with pytest.raises(ValidationError):
        safety.create_hazard(
            store,
            ACTOR,
            code="HZ-BAD",
            category="water",
            description="x",
            likelihood=6,
            severity=1,
        )


def test_safety_report() -> None:
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on="2023-01-01",
    )
    inc = leak(store)
    safety.contain_incident(
        store,
        ACTOR,
        inc["id"],
        containment="isolated",
        on="2023-07-02",
    )
    safety.resolve_incident(
        store,
        ACTOR,
        inc["id"],
        root_cause="fatigue",
        resolution="re-sealed",
        on="2023-07-06",
    )
    safety.report_incident(
        store,
        ACTOR,
        kind="near-miss",
        severity="low",
        title="Ladder slipped, nobody hurt",
        occurred_on="2023-07-03",
    )
    report = safety.safety_report(
        store,
        date_from="2023-07-01",
        date_to="2023-07-31",
        as_of="2023-07-31",
    )
    assert report["incidents_in_window"] == 2
    assert report["incidents_by_kind"]["water-leak"] == 1
    assert report["near_miss_share_percent"] == 50.0
    assert report["mean_days_to_contain"] == 1.0
    assert report["mean_days_to_resolve"] == 5.0
    assert report["estimated_cost_cents"] == 120000
    assert report["open_incidents"] == 2
    assert report["drills_overdue"] == len(safety.DRILL_KINDS)
    with pytest.raises(ValidationError):
        safety.safety_report(store, date_from="2023-08-01", date_to="2023-07-01")
