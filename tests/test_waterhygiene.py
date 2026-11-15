"""Water hygiene: flushing clocks, temperature bands, Legionella."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import waterhygiene
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seed_outlet(store: Store, **overrides: object) -> dict:
    if not store.one("SELECT code FROM exhibits WHERE code='REEF'"):
        seed_exhibit(store)
    kwargs: dict = {
        "code": "TAP-1",
        "kind": "tap",
        "supply": "hot",
        "location": "keeper kitchen",
        "exhibit_code": "REEF",
        "sentinel": True,
        "installed_on": "2023-01-01",
    }
    kwargs.update(overrides)
    return waterhygiene.create_outlet(store, ACTOR, **kwargs)


def test_temperature_bands() -> None:
    assert waterhygiene.temperature_verdict("hot", 55, 30) == "pass"
    assert waterhygiene.temperature_verdict("hot", 49, 30) == "fail"
    assert waterhygiene.temperature_verdict("hot", 55, 90) == "fail"
    assert waterhygiene.temperature_verdict("cold", 18, 60) == "pass"
    assert waterhygiene.temperature_verdict("cold", 22, 60) == "fail"
    assert waterhygiene.temperature_verdict("mixed", 41, 10) == "pass"
    assert waterhygiene.temperature_verdict("mixed", 45, 10) == "fail"
    assert waterhygiene.legionella_verdict(50) == "pass"
    assert waterhygiene.legionella_verdict(500) == "monitor"
    assert waterhygiene.legionella_verdict(5000) == "fail"


def test_outlet_creation_rules() -> None:
    store = make_store()
    outlet = seed_outlet(store)
    assert outlet["flush_due_on"] == "2023-01-08"
    with pytest.raises(ValidationError) as exc:
        seed_outlet(store, code="SH-1", kind="shower", supply="cold")
    assert exc.value.code == "shower_needs_mixed"
    with pytest.raises(ConflictError):
        seed_outlet(store)


def test_flush_clock_and_due() -> None:
    store = make_store()
    seed_outlet(store)
    due = waterhygiene.hygiene_due(store, as_of="2023-01-20")
    assert [o["code"] for o in due["flush_overdue"]] == ["TAP-1"]
    assert [o["code"] for o in due["temp_check_overdue"]] == ["TAP-1"]
    waterhygiene.record_flush(
        store,
        ACTOR,
        "TAP-1",
        flushed_by="ana",
        duration_minutes=3,
        flushed_on="2023-01-20",
    )
    due = waterhygiene.hygiene_due(store, as_of="2023-01-21")
    assert due["flush_overdue"] == []
    report = waterhygiene.hygiene_report(store, as_of="2023-01-21")
    assert report["flush_compliance_percent"] == 100.0


def test_failing_temp_check_opens_action() -> None:
    store = make_store()
    seed_outlet(store)
    check = waterhygiene.record_temp_check(
        store,
        ACTOR,
        "TAP-1",
        checked_by="ana",
        temp_c=44,
        seconds_to_temp=45,
        checked_on="2023-01-05",
    )
    assert check["verdict"] == "fail"
    assert check["action_id"] is not None
    actions = waterhygiene.list_actions(store, status="open")
    assert len(actions) == 1
    assert actions[0]["kind"] == "investigate"
    assert actions[0]["severity"] == "high"
    with pytest.raises(ConflictError):
        waterhygiene.cancel_action(
            store, ACTOR, int(actions[0]["id"]), reason="ignore it"
        )
    done = waterhygiene.complete_action(
        store,
        ACTOR,
        int(actions[0]["id"]),
        completed_by="tech",
        evidence="calorifier setpoint raised; recheck 56 C",
        completed_on="2023-01-06",
        cost="40.00",
    )
    assert done["status"] == "completed"
    assert done["cost_cents"] == 4000
    ok = waterhygiene.record_temp_check(
        store,
        ACTOR,
        "TAP-1",
        checked_by="ana",
        temp_c=56,
        seconds_to_temp=30,
        checked_on="2023-01-06",
    )
    assert ok["verdict"] == "pass"
    assert ok["action_id"] is None


def test_monitor_sample_opens_resample_and_investigation() -> None:
    store = make_store()
    seed_outlet(store)
    sample = waterhygiene.record_sample(
        store,
        ACTOR,
        "TAP-1",
        legionella_cfu=450,
        sampled_on="2023-01-10",
        lab_reference="LAB-1",
    )
    assert sample["verdict"] == "monitor"
    assert len(sample["action_ids"]) == 2
    resample = next(
        a
        for a in waterhygiene.list_actions(store, status="open")
        if a["kind"] == "resample"
    )
    # The monitor sample that opened the action is not its own
    # evidence; closing before a resample is refused.
    with pytest.raises(ConflictError):
        waterhygiene.complete_action(
            store,
            ACTOR,
            int(resample["id"]),
            completed_by="ana",
            evidence="trust me",
            completed_on="2023-01-11",
        )
    waterhygiene.record_sample(
        store,
        ACTOR,
        "TAP-1",
        legionella_cfu=20,
        sampled_on="2023-01-20",
        lab_reference="LAB-2",
    )
    done = waterhygiene.complete_action(
        store,
        ACTOR,
        int(resample["id"]),
        completed_by="ana",
        evidence="resample LAB-2 at 20 CFU/L",
        completed_on="2023-01-21",
    )
    assert done["status"] == "completed"


def test_high_sample_shuts_outlet_and_blocks_return() -> None:
    store = make_store()
    seed_outlet(store)
    sample = waterhygiene.record_sample(
        store,
        ACTOR,
        "TAP-1",
        legionella_cfu=25_000,
        sampled_on="2023-01-10",
        lab_reference="LAB-9",
    )
    assert sample["verdict"] == "fail"
    assert sample["outlet_status"] == "out-of-use"
    with pytest.raises(ConflictError) as exc:
        waterhygiene.set_outlet_status(
            store, ACTOR, "TAP-1", status="in-service", on="2023-01-12"
        )
    assert exc.value.code == "resample_required"
    disinfect = next(
        a
        for a in waterhygiene.list_actions(store, status="open")
        if a["kind"] == "disinfect"
    )
    assert disinfect["severity"] == "critical"
    with pytest.raises(ConflictError) as exc:
        waterhygiene.complete_action(
            store,
            ACTOR,
            int(disinfect["id"]),
            completed_by="tech",
            evidence="thermal disinfection done",
            completed_on="2023-01-13",
        )
    assert exc.value.code == "clearance_sample_required"
    waterhygiene.record_sample(
        store,
        ACTOR,
        "TAP-1",
        legionella_cfu=10,
        sampled_on="2023-01-15",
        lab_reference="LAB-10",
    )
    done = waterhygiene.complete_action(
        store,
        ACTOR,
        int(disinfect["id"]),
        completed_by="tech",
        evidence="thermal disinfection; LAB-10 clear",
        completed_on="2023-01-16",
    )
    assert done["status"] == "completed"
    back = waterhygiene.set_outlet_status(
        store, ACTOR, "TAP-1", status="in-service", on="2023-01-16"
    )
    assert back["status"] == "in-service"


def test_stagnant_out_of_use_surfaces() -> None:
    store = make_store()
    seed_outlet(store)
    waterhygiene.set_outlet_status(
        store,
        ACTOR,
        "TAP-1",
        status="out-of-use",
        on="2023-01-02",
        reason="refurbishment",
    )
    due = waterhygiene.hygiene_due(store, as_of="2023-02-15")
    assert [o["code"] for o in due["stagnant_out_of_use"]] == ["TAP-1"]
    assert due["flush_overdue"] == []


def test_risk_assessment_supersedes_and_expires_by_rating() -> None:
    store = make_store()
    seed_exhibit(store)
    first = waterhygiene.record_risk_assessment(
        store,
        ACTOR,
        code="RA-1",
        area="reef gallery plant",
        assessor="consultant",
        risk_rating="high",
        assessed_on="2023-01-01",
        exhibit_code="REEF",
    )
    assert first["next_review_on"] == "2023-07-01"
    second = waterhygiene.record_risk_assessment(
        store,
        ACTOR,
        code="RA-2",
        area="reef gallery plant",
        assessor="consultant",
        risk_rating="medium",
        assessed_on="2023-06-01",
        exhibit_code="REEF",
    )
    assert second["next_review_on"] == "2024-06-01"
    current = waterhygiene.list_assessments(store, status="current")
    assert [a["code"] for a in current] == ["RA-2"]
    due = waterhygiene.hygiene_due(store, as_of="2024-07-01")
    assert [a["code"] for a in due["assessments_review_due"]] == ["RA-2"]


def test_report_counts() -> None:
    store = make_store()
    seed_outlet(store)
    seed_outlet(
        store,
        code="TAP-2",
        supply="cold",
        location="cafe",
        sentinel=False,
    )
    waterhygiene.record_temp_check(
        store,
        ACTOR,
        "TAP-1",
        checked_by="ana",
        temp_c=56,
        seconds_to_temp=20,
        checked_on="2023-01-03",
    )
    waterhygiene.record_sample(
        store,
        ACTOR,
        "TAP-1",
        legionella_cfu=500,
        sampled_on="2023-01-04",
    )
    report = waterhygiene.hygiene_report(store, as_of="2023-01-05")
    assert report["outlets_in_service"] == 2
    assert report["sentinel_outlets"] == 1
    assert report["temp_pass_percent"] == 100.0
    assert report["samples_monitor"] == 1
    assert report["actions_open"] == 2
