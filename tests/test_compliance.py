"""Compliance: permits, inspections, findings and corrective actions."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import compliance
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seed_permit(store: Store, code: str = "ZOO-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Zoo licence",
        "kind": "animal-collection",
        "authority": "City Council",
        "reference_number": "CC-2023-001",
        "issued_on": "2023-01-01",
        "expires_on": "2024-01-01",
    }
    kwargs.update(overrides)
    return compliance.create_permit(store, ACTOR, **kwargs)


def seed_inspection(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "kind": "regulatory",
        "inspector_name": "Dr Rao",
        "organisation": "City Council",
        "scheduled_on": "2023-03-01",
    }
    kwargs.update(overrides)
    return compliance.schedule_inspection(store, ACTOR, **kwargs)


# -- permits --------------------------------------------------------------


def test_permit_create_renew_and_expiry() -> None:
    store = make_store()
    permit = seed_permit(store)
    assert compliance.permit_live_on(permit, "2023-06-01")
    assert not compliance.permit_live_on(permit, "2024-06-01")
    with pytest.raises(ConflictError):  # same authority + reference
        seed_permit(store, "ZOO-2")
    with pytest.raises(ValidationError):
        seed_permit(store, "BAD-1", reference_number="CC-9", expires_on="2022-01-01")
    expiring = compliance.expiring_permits(store, "2023-12-15")
    assert [p["code"] for p in expiring] == ["ZOO-1"]
    assert expiring[0]["days_left"] == 17
    assert compliance.expiring_permits(store, "2023-06-01") == []
    with pytest.raises(ValidationError):  # renewal must extend
        compliance.renew_permit(store, ACTOR, "ZOO-1", new_expires_on="2023-12-01")
    renewed = compliance.renew_permit(
        store,
        ACTOR,
        "ZOO-1",
        new_expires_on="2028-01-01",
        reference_number="CC-2024-001",
    )
    assert renewed["expires_on"] == "2028-01-01"
    assert renewed["reference_number"] == "CC-2024-001"
    with pytest.raises(NotFoundError):
        compliance.get_permit(store, "NOPE")


def test_permit_status_and_lapse_sweep() -> None:
    store = make_store()
    seed_permit(store)
    seed_permit(
        store,
        "FIRE-1",
        name="Fire certificate",
        kind="fire-safety",
        reference_number="FC-1",
        expires_on="2023-06-01",
    )
    with pytest.raises(ValidationError):
        compliance.set_permit_status(store, ACTOR, "ZOO-1", "suspended")
    compliance.set_permit_status(
        store, ACTOR, "ZOO-1", "suspended", reason="paperwork query"
    )
    status = compliance.compliance_status(store, "2023-03-01")
    assert status["compliant"] is False
    assert any("ZOO-1" in problem for problem in status["problems"])
    compliance.set_permit_status(store, ACTOR, "ZOO-1", "active")
    result = compliance.expire_lapsed_permits(store, ACTOR, as_of="2023-07-01")
    assert result["expired_codes"] == ["FIRE-1"]
    assert compliance.get_permit(store, "FIRE-1")["status"] == "expired"
    with pytest.raises(ConflictError):  # expired cannot reactivate directly
        compliance.set_permit_status(store, ACTOR, "FIRE-1", "active")
    renewed = compliance.renew_permit(
        store, ACTOR, "FIRE-1", new_expires_on="2024-06-01"
    )
    assert renewed["status"] == "active"
    compliance.set_permit_status(
        store, ACTOR, "FIRE-1", "revoked", reason="building condemned"
    )
    with pytest.raises(ConflictError):
        compliance.renew_permit(store, ACTOR, "FIRE-1", new_expires_on="2028-06-01")
    assert len(compliance.list_permits(store, status="active")) == 1


# -- inspections and findings ---------------------------------------------


def test_inspection_pass_blocked_by_critical_finding() -> None:
    store = make_store()
    seed_tank(store)
    seed_permit(store)
    inspection = seed_inspection(store, permit_code="ZOO-1", exhibit_code="REEF")
    with pytest.raises(ConflictError):  # not started yet
        compliance.add_finding(
            store,
            ACTOR,
            int(inspection["id"]),
            severity="minor",
            area="Signage",
            description="Faded sign",
        )
    compliance.start_inspection(store, ACTOR, int(inspection["id"]))
    finding = compliance.add_finding(
        store,
        ACTOR,
        int(inspection["id"]),
        severity="critical",
        area="Life support",
        description="Backup pump not starting",
        tank_code="REEF-1",
        raised_on="2023-03-01",
    )
    assert finding["due_on"] == "2023-03-08"  # 7 days for critical
    with pytest.raises(ConflictError):
        compliance.complete_inspection(
            store,
            ACTOR,
            int(inspection["id"]),
            result="pass",
            completed_on="2023-03-01",
            score_percent=88,
        )
    with pytest.raises(ValidationError):  # regulatory needs a score
        compliance.complete_inspection(
            store,
            ACTOR,
            int(inspection["id"]),
            result="conditional",
            completed_on="2023-03-01",
        )
    done = compliance.complete_inspection(
        store,
        ACTOR,
        int(inspection["id"]),
        result="conditional",
        completed_on="2023-03-01",
        score_percent=72,
        summary="Fix backup pump",
    )
    assert done["findings_open_critical"] == 1
    with pytest.raises(ConflictError):  # critical cannot be risk-accepted
        compliance.accept_finding_risk(
            store, ACTOR, int(finding["id"]), reason="we accept it"
        )
    with pytest.raises(ConflictError):  # critical extension capped at 14d
        compliance.extend_finding(
            store, ACTOR, int(finding["id"]), days=30, reason="parts delayed"
        )
    extended = compliance.extend_finding(
        store,
        ACTOR,
        int(finding["id"]),
        days=7,
        reason="parts delayed",
        on="2023-03-05",
    )
    assert extended["due_on"] == "2023-03-15"
    corrected = compliance.correct_finding(
        store,
        ACTOR,
        int(finding["id"]),
        evidence="New pump fitted, test run logged",
        corrected_by="tech-jo",
        corrected_on="2023-03-10",
    )
    assert corrected["status"] == "corrected"
    assert [e["kind"] for e in corrected["events"]] == [
        "raised",
        "extension",
        "correction",
    ]
    with pytest.raises(ConflictError):
        compliance.correct_finding(
            store, ACTOR, int(finding["id"]), evidence="again", corrected_by="tech-jo"
        )


def test_finding_defaults_overdue_repeats_and_risk() -> None:
    store = make_store()
    first = seed_inspection(store, kind="internal", scheduled_on="2023-01-10")
    compliance.start_inspection(store, ACTOR, int(first["id"]))
    minor = compliance.add_finding(
        store,
        ACTOR,
        int(first["id"]),
        severity="minor",
        area="Signage",
        description="Faded sign",
        raised_on="2023-01-10",
    )
    assert minor["due_on"] == "2023-04-10"  # 90 days
    major = compliance.add_finding(
        store,
        ACTOR,
        int(first["id"]),
        severity="major",
        area="Signage",
        description="Missing exit sign",
        raised_on="2023-01-10",
    )
    assert major["due_on"] == "2023-02-09"  # 30 days
    compliance.complete_inspection(
        store, ACTOR, int(first["id"]), result="conditional", completed_on="2023-01-10"
    )
    second = seed_inspection(store, kind="internal", scheduled_on="2023-02-10")
    compliance.start_inspection(store, ACTOR, int(second["id"]))
    compliance.add_finding(
        store,
        ACTOR,
        int(second["id"]),
        severity="minor",
        area="Signage",
        description="Signage still faded",
        raised_on="2023-02-10",
    )
    repeats = compliance.repeat_findings(store)
    assert repeats[0]["area"] == "Signage"
    assert repeats[0]["finding_count"] == 3
    assert repeats[0]["inspection_count"] == 2
    overdue = compliance.list_findings(store, overdue_as_of="2023-03-01")
    assert [f["id"] for f in overdue] == [int(major["id"])]
    assert overdue[0]["days_overdue"] == 20
    accepted = compliance.accept_finding_risk(
        store,
        ACTOR,
        int(minor["id"]),
        reason="rebrand planned this year",
        on="2023-02-15",
    )
    assert accepted["status"] == "accepted-risk"
    assert len(compliance.list_findings(store, status="open")) == 2
    with pytest.raises(NotFoundError):
        compliance.get_finding(store, 999)
    with pytest.raises(NotFoundError):
        compliance.get_inspection(store, 999)


def test_critical_finding_after_pass_downgrades() -> None:
    store = make_store()
    inspection = seed_inspection(store, kind="internal", scheduled_on="2023-03-01")
    compliance.start_inspection(store, ACTOR, int(inspection["id"]))
    compliance.complete_inspection(
        store, ACTOR, int(inspection["id"]), result="pass", completed_on="2023-03-01"
    )
    compliance.add_finding(
        store,
        ACTOR,
        int(inspection["id"]),
        severity="critical",
        area="Barriers",
        description="Cracked viewing panel",
        raised_on="2023-03-02",
    )
    assert (
        compliance.get_inspection(store, int(inspection["id"]))["result"]
        == "conditional"
    )
    cancelled = seed_inspection(store, kind="internal", scheduled_on="2023-04-01")
    compliance.cancel_inspection(
        store, ACTOR, int(cancelled["id"]), reason="inspector ill"
    )
    with pytest.raises(ConflictError):
        compliance.start_inspection(store, ACTOR, int(cancelled["id"]))
    with pytest.raises(ValidationError):  # fail needs a summary
        third = seed_inspection(store, kind="internal", scheduled_on="2023-05-01")
        compliance.complete_inspection(
            store, ACTOR, int(third["id"]), result="fail", completed_on="2023-05-01"
        )


def test_compliance_status_and_report() -> None:
    store = make_store()
    seed_permit(store)
    status = compliance.compliance_status(store, "2023-03-01")
    assert status["compliant"] is True
    assert status["problems"] == []
    inspection = seed_inspection(store, scheduled_on="2023-03-10")
    compliance.start_inspection(store, ACTOR, int(inspection["id"]))
    finding = compliance.add_finding(
        store,
        ACTOR,
        int(inspection["id"]),
        severity="major",
        area="Water quality",
        description="Test log gaps",
        raised_on="2023-03-10",
    )
    compliance.complete_inspection(
        store,
        ACTOR,
        int(inspection["id"]),
        result="conditional",
        completed_on="2023-03-10",
        score_percent=80,
    )
    status = compliance.compliance_status(store, "2023-05-01")
    assert status["compliant"] is False
    assert status["overdue_findings"] == 1
    compliance.correct_finding(
        store,
        ACTOR,
        int(finding["id"]),
        evidence="Log backfilled",
        corrected_by="keeper-ana",
        corrected_on="2023-04-20",
    )
    report = compliance.compliance_report(store, "2023-05-01")
    assert report["compliant"] is True
    assert report["findings_total"] == 1
    assert report["correction_rate_percent"] == 100.0
    assert report["average_correction_days"] == 41.0
    assert report["inspections_by_result"][0]["average_score"] == 80.0


def test_compliance_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert (
        main(
            base
            + [
                "permit",
                "create",
                "ZOO-1",
                "--name",
                "Zoo licence",
                "--kind",
                "animal-collection",
                "--authority",
                "City Council",
                "--reference",
                "CC-1",
                "--issued-on",
                "2023-01-01",
                "--expires-on",
                "2024-01-01",
            ]
        )
        == 0
    )
    assert main(base + ["permit", "list"]) == 0
    assert main(base + ["permit", "expiring", "--as-of", "2023-12-01"]) == 0
    assert (
        main(
            base
            + [
                "inspection",
                "schedule",
                "--kind",
                "regulatory",
                "--inspector",
                "Dr Rao",
                "--date",
                "2023-03-01",
                "--permit",
                "ZOO-1",
            ]
        )
        == 0
    )
    assert main(base + ["inspection", "start", "1"]) == 0
    assert (
        main(
            base
            + [
                "finding",
                "add",
                "1",
                "--severity",
                "major",
                "--area",
                "Signage",
                "--description",
                "Faded sign",
                "--raised-on",
                "2023-03-01",
            ]
        )
        == 0
    )
    assert main(base + ["finding", "list"]) == 0
    assert (
        main(
            base
            + [
                "inspection",
                "complete",
                "1",
                "--result",
                "conditional",
                "--on",
                "2023-03-01",
                "--score",
                "80",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "finding",
                "correct",
                "1",
                "--evidence",
                "New sign fitted",
                "--corrected-by",
                "keeper-ana",
                "--on",
                "2023-03-15",
            ]
        )
        == 0
    )
    assert main(base + ["compliance", "status", "--as-of", "2023-03-20"]) == 0
    assert main(base + ["compliance", "report", "--as-of", "2023-03-20"]) == 0
    out = capsys.readouterr().out
    assert "ZOO-1" in out
