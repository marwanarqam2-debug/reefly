"""Visitor feedback: derived priority, SLA, compensation, reopening."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import events, feedback, keepers, ops, safety
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2026-08-10"


def seeded():
    store = make_store()
    seed_exhibit(store)  # REEF
    seed_exhibit(store, code="RIVER")
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="MIA", name="Mia", role="manager")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    events.create_event(
        store,
        ACTOR,
        code="TALK-1",
        title="Reef talk",
        kind="talk",
        event_date=DAY,
        start_time="11:00",
        exhibit_code="REEF",
    )
    return store


def case(store, code="FB-1", category="cleanliness", rating=2, **kwargs):
    kwargs.setdefault("channel", "email")
    kwargs.setdefault("summary", "something was wrong")
    kwargs.setdefault("visit_on", "2026-08-09")
    kwargs.setdefault("reported_on", DAY)
    kwargs.setdefault("exhibit_code", "REEF")
    return feedback.create_case(
        store, ACTOR, code=code, category=category, rating=rating, **kwargs
    )


def worked(store, code="FB-1"):
    """Drive a case to in-progress with a response."""
    feedback.transition_case(store, ACTOR, code, "triaged", keeper_code="ANA", on=DAY)
    feedback.transition_case(store, ACTOR, code, "in-progress", on=DAY)
    feedback.respond_to_case(
        store,
        ACTOR,
        code,
        keeper_code="ANA",
        kind="apology",
        body="sorry, we are on it",
        on=DAY,
    )


def test_priority_derivation_and_sla() -> None:
    store = seeded()
    safety_case = case(store, code="FB-S", category="safety", rating=5)
    assert safety_case["priority"] == "urgent"
    assert safety_case["sla_due_on"] == "2026-08-11"
    access = case(store, code="FB-A", category="accessibility", rating=4)
    assert access["priority"] == "urgent"
    unhappy = case(store, code="FB-U", category="value", rating=1)
    assert unhappy["priority"] == "high"
    assert unhappy["sla_due_on"] == "2026-08-13"
    middling = case(store, code="FB-M", category="exhibit", rating=3)
    assert middling["priority"] == "normal"
    assert middling["sla_due_on"] == "2026-08-17"
    happy = case(store, code="FB-H", category="staff", rating=5)
    assert happy["priority"] == "low"
    assert happy["sla_due_on"] == "2026-08-24"
    with pytest.raises(ValidationError):
        case(store, code="FB-X", rating=6)
    with pytest.raises(ValidationError):
        case(store, code="FB-X", reported_on="2026-08-01")
    with pytest.raises(ConflictError):
        case(store, code="FB-H")
    with pytest.raises(NotFoundError):
        feedback.get_case(store, "GHOST")
    assert ops.domain_violations(store) == []


def test_repeat_issue_escalates_priority() -> None:
    store = seeded()
    case(store, code="FB-1", reported_on="2026-08-01", visit_on="2026-07-31")
    case(store, code="FB-2", reported_on="2026-08-05", visit_on="2026-08-04")
    third = case(store, code="FB-3", reported_on=DAY)
    # cleanliness rating 2 is high; two repeats in 30 days escalate.
    assert third["priority"] == "urgent"
    assert third["escalated"] is True
    assert third["repeat_count"] == 2
    assert third["sla_due_on"] == "2026-08-11"
    # A different exhibit does not count toward the repeat.
    other = case(store, code="FB-4", exhibit_code="RIVER")
    assert other["priority"] == "high"
    assert other["escalated"] is False
    assert ops.domain_violations(store) == []


def test_event_link_and_exhibit_mismatch() -> None:
    store = seeded()
    linked = case(store, code="FB-E", event_code="TALK-1", exhibit_code=None)
    assert linked["exhibit_code"] == "REEF"  # inherited from the event
    with pytest.raises(ConflictError) as exc:
        case(store, code="FB-F", event_code="TALK-1", exhibit_code="RIVER")
    assert exc.value.code == "event_exhibit_mismatch"
    assert ops.domain_violations(store) == []


def test_lifecycle_gates() -> None:
    store = seeded()
    case(store)
    with pytest.raises(ConflictError) as exc:
        feedback.transition_case(store, ACTOR, "FB-1", "triaged", on=DAY)
    assert exc.value.code == "assignee_missing"
    with pytest.raises(ConflictError):
        feedback.transition_case(
            store, ACTOR, "FB-1", "resolved", resolution_note="done", on=DAY
        )
    feedback.assign_case(store, ACTOR, "FB-1", keeper_code="ANA", on=DAY)
    with pytest.raises(ConflictError):
        feedback.assign_case(store, ACTOR, "FB-1", keeper_code="EVE", on=DAY)
    feedback.transition_case(store, ACTOR, "FB-1", "triaged", on=DAY)
    feedback.transition_case(store, ACTOR, "FB-1", "in-progress", on=DAY)
    with pytest.raises(ConflictError) as exc:
        feedback.transition_case(
            store, ACTOR, "FB-1", "resolved", resolution_note="cleaned", on=DAY
        )
    assert exc.value.code == "response_required"
    response = feedback.respond_to_case(
        store,
        ACTOR,
        "FB-1",
        keeper_code="ANA",
        kind="apology",
        body="sorry about the mess",
        on="2026-08-11",
    )
    assert response["kind"] == "apology"
    assert feedback.get_case(store, "FB-1")["first_response_on"] == "2026-08-11"
    with pytest.raises(ValidationError):
        feedback.transition_case(store, ACTOR, "FB-1", "resolved", on="2026-08-11")
    resolved = feedback.transition_case(
        store,
        ACTOR,
        "FB-1",
        "resolved",
        resolution_note="deep cleaned and rota changed",
        on="2026-08-12",
    )
    assert resolved["resolved_on"] == "2026-08-12"
    closed = feedback.transition_case(store, ACTOR, "FB-1", "closed", on="2026-08-13")
    assert closed["status"] == "closed"
    with pytest.raises(ConflictError):
        feedback.respond_to_case(
            store, ACTOR, "FB-1", keeper_code="ANA", kind="update", body="hi"
        )
    assert len(feedback.list_responses(store, "FB-1")) == 1
    assert ops.domain_violations(store) == []


def test_reopen_window_and_sla_reset() -> None:
    store = seeded()
    case(store)
    worked(store)
    feedback.transition_case(
        store, ACTOR, "FB-1", "resolved", resolution_note="fixed", on="2026-08-12"
    )
    feedback.transition_case(store, ACTOR, "FB-1", "closed", on="2026-08-13")
    reopened = feedback.transition_case(
        store,
        ACTOR,
        "FB-1",
        "in-progress",
        reason="visitor says still dirty",
        on="2026-08-20",
    )
    assert reopened["reopened_count"] == 1
    assert reopened["resolved_on"] is None
    assert reopened["sla_due_on"] == "2026-08-23"  # high: +3 days
    feedback.respond_to_case(
        store,
        ACTOR,
        "FB-1",
        keeper_code="ANA",
        kind="update",
        body="looking again",
        on="2026-08-20",
    )
    feedback.transition_case(
        store,
        ACTOR,
        "FB-1",
        "resolved",
        resolution_note="fixed properly",
        on="2026-08-21",
    )
    feedback.transition_case(store, ACTOR, "FB-1", "closed", on="2026-08-22")
    with pytest.raises(ConflictError) as exc:
        feedback.transition_case(
            store,
            ACTOR,
            "FB-1",
            "in-progress",
            reason="too late",
            on="2026-10-01",
        )
    assert exc.value.code == "reopen_window_passed"
    assert ops.domain_violations(store) == []


def test_compensation_cap_and_approval() -> None:
    store = seeded()
    case(store)
    with pytest.raises(ConflictError):
        feedback.set_compensation(
            store, ACTOR, "FB-1", kind="refund", amount_cents=1000
        )
    worked(store)
    small = feedback.set_compensation(
        store, ACTOR, "FB-1", kind="voucher", amount_cents=2500, on=DAY
    )
    assert small["compensation_cents"] == 2500
    assert small["compensation_approved_by"] is None
    with pytest.raises(ValidationError) as exc:
        feedback.set_compensation(
            store,
            ACTOR,
            "FB-1",
            kind="refund",
            amount_cents=20_001,
            approved_by="BEN",
        )
    assert exc.value.code == "compensation_over_cap"
    with pytest.raises(ConflictError) as exc:
        feedback.set_compensation(
            store, ACTOR, "FB-1", kind="refund", amount_cents=9000
        )
    assert exc.value.code == "approval_required"
    with pytest.raises(ConflictError) as exc:
        feedback.set_compensation(
            store,
            ACTOR,
            "FB-1",
            kind="refund",
            amount_cents=9000,
            approved_by="ANA",
        )
    assert exc.value.code == "approver_not_independent"
    # ANA is a keeper, not senior: role check fires for a non-assignee.
    feedback.assign_case(store, ACTOR, "FB-1", keeper_code="BEN", on=DAY)
    with pytest.raises(ConflictError) as exc:
        feedback.set_compensation(
            store,
            ACTOR,
            "FB-1",
            kind="refund",
            amount_cents=9000,
            approved_by="ANA",
        )
    assert exc.value.code == "approver_role_required"
    approved = feedback.set_compensation(
        store,
        ACTOR,
        "FB-1",
        kind="refund",
        amount_cents=9000,
        approved_by="MIA",
        on=DAY,
    )
    assert approved["compensation_approved_by"] == "MIA"
    assert ops.domain_violations(store) == []


def test_safety_case_needs_link_before_closure() -> None:
    store = seeded()
    case(store, code="FB-S", category="safety", rating=1)
    worked(store, code="FB-S")
    feedback.transition_case(
        store,
        ACTOR,
        "FB-S",
        "resolved",
        resolution_note="barrier repaired",
        on="2026-08-11",
    )
    with pytest.raises(ConflictError) as exc:
        feedback.transition_case(store, ACTOR, "FB-S", "closed", on="2026-08-12")
    assert exc.value.code == "safety_link_required"
    incident = safety.report_incident(
        store,
        ACTOR,
        kind="visitor-injury",
        severity="medium",
        title="Slip by reef tank",
        exhibit_code="REEF",
        occurred_on="2026-08-09",
        people_affected=1,
    )
    with pytest.raises(NotFoundError):
        feedback.link_safety(store, ACTOR, "FB-S", incident_code="INC-9999")
    linked = feedback.link_safety(
        store, ACTOR, "FB-S", incident_code=incident["code"], on="2026-08-12"
    )
    assert linked["safety_incident_code"] == incident["code"]
    assert (
        feedback.transition_case(store, ACTOR, "FB-S", "closed", on="2026-08-12")[
            "status"
        ]
        == "closed"
    )
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = seeded()
    case(store, code="FB-OLD", reported_on="2026-08-01", visit_on="2026-07-31")
    case(store, code="FB-URGENT", category="safety", rating=2)
    case(store, code="FB-DONE", category="staff", rating=5)
    worked(store, code="FB-DONE")
    feedback.set_compensation(
        store, ACTOR, "FB-DONE", kind="voucher", amount_cents=1000, on=DAY
    )
    feedback.transition_case(
        store, ACTOR, "FB-DONE", "resolved", resolution_note="thanked them", on=DAY
    )
    due = feedback.due_feedback(store, as_of="2026-08-20")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("FB-OLD", "sla-breached") in kinds
    assert ("FB-URGENT", "urgent-unassigned") in kinds
    assert ("FB-URGENT", "safety-unlinked") in kinds
    report = feedback.feedback_report(store, as_of="2026-08-20", days=90)
    assert report["cases"] == 3
    assert report["open_cases"] == 2
    assert report["resolved_cases"] == 1
    assert report["urgent_cases"] == 1
    assert report["mean_rating"] == round((2 + 2 + 5) / 3, 2)
    assert report["sla_compliance_percent"] == 100.0
    assert report["compensation_cents"] == 1000
    by_category = {row["category"]: row for row in report["by_category"]}
    assert by_category["safety"]["mean_rating"] == 2.0
    by_exhibit = {row["exhibit_code"]: row for row in report["by_exhibit"]}
    assert by_exhibit["REEF"]["cases"] == 3
    assert report["due"] == len(due)
    assert ops.domain_violations(store) == []


def test_cli_feedback(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*args: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *args])

    assert run("exhibit", "create", "REEF", "--name", "Reef Gallery") == 0
    assert run("keeper", "create", "ANA", "--name", "Ana") == 0
    assert (
        run("keeper", "create", "BEN", "--name", "Ben", "--role", "senior-keeper") == 0
    )
    assert (
        run(
            "feedback",
            "create",
            "FB-1",
            "--channel",
            "email",
            "--category",
            "cleanliness",
            "--rating",
            "2",
            "--summary",
            "dirty glass",
            "--visit-on",
            "2026-08-09",
            "--reported-on",
            DAY,
            "--exhibit",
            "REEF",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "FB-1" in out and "high" in out
    assert run("feedback", "list", "--status", "new") == 0
    assert run("feedback", "assign", "FB-1", "--keeper", "ANA", "--on", DAY) == 0
    assert run("feedback", "triage", "FB-1", "--on", DAY) == 0
    assert run("feedback", "start", "FB-1", "--on", DAY) == 0
    assert (
        run(
            "feedback",
            "respond",
            "FB-1",
            "--keeper",
            "ANA",
            "--kind",
            "apology",
            "--body",
            "sorry, cleaning now",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("feedback", "responses", "FB-1") == 0
    assert "apology" in capsys.readouterr().out
    assert (
        run(
            "feedback",
            "compensate",
            "FB-1",
            "--kind",
            "voucher",
            "--amount-cents",
            "2500",
            "--on",
            DAY,
        )
        == 0
    )
    assert (
        run(
            "feedback",
            "resolve",
            "FB-1",
            "--resolution-note",
            "deep cleaned",
            "--on",
            "2026-08-11",
        )
        == 0
    )
    assert run("feedback", "close", "FB-1", "--on", "2026-08-12") == 0
    assert run("feedback", "show", "FB-1", "--as-of", "2026-08-12") == 0
    assert run("feedback", "due", "--as-of", "2026-08-12") == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "feedback",
                "report",
                "--as-of",
                "2026-08-12",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["cases"] == 1
    assert payload["compensation_cents"] == 2500
    assert payload["by_category"][0]["category"] == "cleanliness"
    assert run("feedback", "show", "GHOST") == 1
    capsys.readouterr()
