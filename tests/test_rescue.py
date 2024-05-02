"""Rescue: admission, assessments, release readiness, outcomes."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import keepers, ops, rescue
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_people(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MAX", name="Max", role="manager")
    keepers.create_keeper(store, ACTOR, code="VET", name="Vera", role="vet-tech")


def seed_case(store, code: str = "RC-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "kind": "sea-turtle",
        "found_on": "2026-03-01",
        "location": "North beach",
        "condition": "poor",
        "cause": "entanglement",
        "weight_kg": 42.0,
        "on": "2026-03-01",
    }
    kwargs.update(overrides)
    return rescue.report_case(store, ACTOR, **kwargs)


def seed_admitted(store, code: str = "RC-1") -> dict:
    seed_people(store)
    seed_tank(store, "HOLD-1")
    seed_case(store, code)
    return rescue.admit_case(
        store,
        ACTOR,
        code,
        tank_code="HOLD-1",
        lead_code="ANA",
        permit_reference="PERMIT-9",
        on="2026-03-02",
    )


def assess(store, code: str, scores: tuple[int, int, int, int], on: str) -> dict:
    return rescue.assess_case(
        store,
        ACTOR,
        code,
        assessor_code="EVE",
        body_condition=scores[0],
        mobility=scores[1],
        feeding=scores[2],
        behaviour=scores[3],
        on=on,
    )


def test_condition_bands_and_blockers() -> None:
    assert rescue.condition_for_total(0) == "critical"
    assert rescue.condition_for_total(6) == "critical"
    assert rescue.condition_for_total(11) == "poor"
    assert rescue.condition_for_total(15) == "fair"
    assert rescue.condition_for_total(20) == "good"
    blockers = rescue.release_blockers("sea-turtle", "2026-03-02", None, "2026-03-10")
    assert any("no assessment" in b for b in blockers)
    assert any("at least 30" in b for b in blockers)


def test_report_and_admit() -> None:
    store = make_store()
    admitted = seed_admitted(store)
    assert admitted["status"] == "admitted"
    assert admitted["tank_code"] == "HOLD-1"
    assert admitted["next_assessment_due_on"] == "2026-03-09"
    with pytest.raises(ConflictError):
        seed_case(store)
    with pytest.raises(NotFoundError):
        rescue.get_case(store, "RC-404")
    with pytest.raises(ValidationError):
        seed_case(store, "RC-2", found_on="2026-04-01", on="2026-03-01")


def test_admission_guards() -> None:
    store = make_store()
    seed_people(store)
    seed_tank(store, "HOLD-1")
    seed_tank(store, "FRESH-1", salinity_class="fresh", temp_min_c=20, temp_max_c=26)
    seed_case(store)
    with pytest.raises(ConflictError) as exc:
        rescue.admit_case(
            store, ACTOR, "RC-1", tank_code="FRESH-1", lead_code="ANA", on="2026-03-02"
        )
    assert exc.value.code == "tank_salinity"
    rescue.admit_case(
        store, ACTOR, "RC-1", tank_code="HOLD-1", lead_code="ANA", on="2026-03-02"
    )
    seed_case(store, "RC-2")
    with pytest.raises(ConflictError) as exc:
        rescue.admit_case(
            store, ACTOR, "RC-2", tank_code="HOLD-1", lead_code="ANA", on="2026-03-03"
        )
    assert exc.value.code == "tank_occupied"


def test_assessment_drives_condition_and_cadence() -> None:
    store = make_store()
    seed_admitted(store)
    case = assess(store, "RC-1", (1, 1, 1, 1), "2026-03-03")
    assert case["status"] == "in-rehab"
    assert case["condition"] == "critical"
    assert case["latest_assessment"]["total"] == 4
    assert case["next_assessment_due_on"] == "2026-03-06"
    case = assess(store, "RC-1", (4, 4, 4, 4), "2026-03-20")
    assert case["condition"] == "good"
    assert case["next_assessment_due_on"] == "2026-04-03"
    assert case["release_blockers"]  # minimum rehab time not met
    with pytest.raises(ValidationError):
        assess(store, "RC-1", (6, 4, 4, 4), "2026-03-21")


def test_release_ready_needs_scores_time_and_second_senior() -> None:
    store = make_store()
    seed_admitted(store)
    assess(store, "RC-1", (4, 4, 4, 4), "2026-03-20")
    with pytest.raises(ConflictError) as exc:
        rescue.mark_release_ready(
            store, ACTOR, "RC-1", approved_by="MAX", on="2026-03-21"
        )
    assert exc.value.code == "release_blocked"
    assess(store, "RC-1", (5, 4, 4, 3), "2026-04-05")
    with pytest.raises(ConflictError) as exc:
        rescue.mark_release_ready(
            store, ACTOR, "RC-1", approved_by="EVE", on="2026-04-06"
        )
    assert exc.value.code == "senior_required"
    with pytest.raises(ConflictError) as exc:
        rescue.mark_release_ready(
            store, ACTOR, "RC-1", approved_by="ANA", on="2026-04-06"
        )
    assert exc.value.code == "approver_is_lead"
    ready = rescue.mark_release_ready(
        store, ACTOR, "RC-1", approved_by="MAX", on="2026-04-06"
    )
    assert ready["status"] == "release-ready"


def test_poor_assessment_revokes_release_ready() -> None:
    store = make_store()
    seed_admitted(store)
    assess(store, "RC-1", (5, 5, 5, 5), "2026-04-05")
    rescue.mark_release_ready(store, ACTOR, "RC-1", approved_by="MAX", on="2026-04-06")
    case = assess(store, "RC-1", (2, 4, 4, 4), "2026-04-10")
    assert case["status"] == "in-rehab"


def test_release_and_sightings() -> None:
    store = make_store()
    seed_admitted(store)
    assess(store, "RC-1", (5, 5, 4, 4), "2026-04-05")
    rescue.mark_release_ready(store, ACTOR, "RC-1", approved_by="MAX", on="2026-04-06")
    released = rescue.release_case(
        store,
        ACTOR,
        "RC-1",
        site="North beach",
        tag_reference="TAG-77",
        satellite_tag="SAT-1",
        on="2026-04-08",
    )
    assert released["status"] == "released"
    assert released["days_in_care"] == 37
    with pytest.raises(ConflictError):
        rescue.record_sighting(
            store,
            ACTOR,
            "RC-1",
            sighted_on="2026-04-01",
            location="North beach",
            on="2026-05-01",
        )
    sighted = rescue.record_sighting(
        store,
        ACTOR,
        "RC-1",
        sighted_on="2026-06-01",
        location="South reef",
        on="2026-06-02",
    )
    assert sighted["sighting_count"] == 1
    assert ops.domain_violations(store) == []


def test_protected_release_needs_permit() -> None:
    store = make_store()
    seed_people(store)
    seed_tank(store, "HOLD-1")
    seed_case(store)
    rescue.admit_case(
        store, ACTOR, "RC-1", tank_code="HOLD-1", lead_code="ANA", on="2026-03-02"
    )
    assess(store, "RC-1", (5, 5, 5, 5), "2026-04-05")
    rescue.mark_release_ready(store, ACTOR, "RC-1", approved_by="MAX", on="2026-04-06")
    with pytest.raises(ConflictError) as exc:
        rescue.release_case(store, ACTOR, "RC-1", site="North beach", on="2026-04-08")
    assert exc.value.code == "permit_required"
    released = rescue.release_case(
        store,
        ACTOR,
        "RC-1",
        site="North beach",
        permit_reference="PERMIT-9",
        on="2026-04-08",
    )
    assert released["permit_reference"] == "PERMIT-9"


def test_other_outcomes() -> None:
    store = make_store()
    seed_admitted(store)
    assess(store, "RC-1", (2, 2, 2, 2), "2026-03-10")
    with pytest.raises(ConflictError) as exc:
        rescue.mark_non_releasable(
            store,
            ACTOR,
            "RC-1",
            reason="blind in one eye",
            decided_by="EVE",
            on="2026-04-01",
        )
    assert exc.value.code == "senior_required"
    closed = rescue.mark_non_releasable(
        store,
        ACTOR,
        "RC-1",
        reason="blind in one eye",
        decided_by="MAX",
        on="2026-04-01",
    )
    assert closed["status"] == "non-releasable"
    with pytest.raises(ConflictError):
        rescue.record_death(store, ACTOR, "RC-1", cause="sepsis", on="2026-04-02")

    store2 = make_store()
    seed_admitted(store2)
    died = rescue.record_death(
        store2, ACTOR, "RC-1", cause="sepsis", necropsy_done=True, on="2026-03-15"
    )
    assert died["status"] == "died"
    assert died["necropsy_done"] == 1

    store3 = make_store()
    seed_admitted(store3)
    with pytest.raises(ConflictError):
        rescue.euthanise_case(
            store3,
            ACTOR,
            "RC-1",
            reason="untreatable injuries",
            approved_by="EVE",
            on="2026-03-15",
        )
    euthanised = rescue.euthanise_case(
        store3,
        ACTOR,
        "RC-1",
        reason="untreatable injuries",
        approved_by="VET",
        on="2026-03-15",
    )
    assert euthanised["status"] == "euthanised"

    store4 = make_store()
    seed_admitted(store4)
    moved = rescue.transfer_case(
        store4,
        ACTOR,
        "RC-1",
        destination="Harbour Aquarium",
        reason="needs larger pool",
        on="2026-03-20",
    )
    assert moved["status"] == "transferred"
    assert moved["destination"] == "Harbour Aquarium"


def test_due_and_report() -> None:
    store = make_store()
    seed_admitted(store)
    seed_case(store, "RC-OLD", found_on="2026-02-01", on="2026-02-01")
    due = rescue.due_rescue(store, as_of="2026-03-20")
    reasons = {(r["code"], r["reason"]) for r in due}
    assert ("RC-OLD", "awaiting-admission") in reasons
    assert ("RC-1", "assessment-overdue") in reasons
    assess(store, "RC-1", (5, 5, 5, 5), "2026-04-05")
    rescue.mark_release_ready(store, ACTOR, "RC-1", approved_by="MAX", on="2026-04-06")
    due = rescue.due_rescue(store, as_of="2026-05-01")
    assert ("RC-1", "awaiting-release") in {(r["code"], r["reason"]) for r in due}
    rescue.release_case(store, ACTOR, "RC-1", site="North beach", on="2026-05-02")
    report = rescue.rescue_report(store, as_of="2026-05-03")
    assert report["released"] == 1
    assert report["release_rate_percent"] == 100.0
    assert report["by_kind"][0]["kind"] == "sea-turtle"
    listed = rescue.list_cases(store, status="released", as_of="2026-05-03")
    assert [c["code"] for c in listed] == ["RC-1"]


def test_cli_rescue_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert (
        main(
            base
            + ["keeper", "create", "ANA", "--name", "Ana", "--role", "senior-keeper"]
        )
        == 0
    )
    assert (
        main(base + ["keeper", "create", "MAX", "--name", "Max", "--role", "manager"])
        == 0
    )
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef Gallery",
                "--visitor-capacity",
                "400",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "tank",
                "create",
                "HOLD-1",
                "--exhibit",
                "REEF",
                "--name",
                "Holding",
                "--volume-litres",
                "50000",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "23",
                "--temp-max-c",
                "27",
                "--bioload-capacity-kg",
                "250",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "rescue",
                "report-case",
                "RC-1",
                "--kind",
                "sea-turtle",
                "--found-on",
                "2026-03-01",
                "--location",
                "North beach",
                "--condition",
                "poor",
                "--cause",
                "entanglement",
                "--on",
                "2026-03-01",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "rescue",
                "admit",
                "RC-1",
                "--tank",
                "HOLD-1",
                "--lead",
                "ANA",
                "--permit-reference",
                "PERMIT-9",
                "--on",
                "2026-03-02",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "rescue",
                "assess",
                "RC-1",
                "--assessor",
                "ANA",
                "--body-condition",
                "5",
                "--mobility",
                "5",
                "--feeding",
                "5",
                "--behaviour",
                "5",
                "--on",
                "2026-04-05",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "rescue",
                "release-ready",
                "RC-1",
                "--approved-by",
                "MAX",
                "--on",
                "2026-04-06",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "rescue",
                "release",
                "RC-1",
                "--site",
                "North beach",
                "--tag",
                "TAG-77",
                "--on",
                "2026-04-08",
            ]
        )
        == 0
    )
    assert main(base + ["rescue", "list"]) == 0
    assert main(base + ["rescue", "show", "RC-1"]) == 0
    assert main(base + ["rescue", "due"]) == 0
    assert main(base + ["rescue", "report"]) == 0
    assert "RC-1" in capsys.readouterr().out
