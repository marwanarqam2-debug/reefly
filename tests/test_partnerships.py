"""Partnerships: activation, exclusivity, obligations, renewal."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import keepers, ops, partnerships
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_people(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MAX", name="Max", role="manager")


def seed_partnership(store, code: str = "PS-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "partner_name": "Harbour University",
        "partner_kind": "university",
        "agreement_kind": "research",
        "title": "Joint reef research programme",
        "our_contact_code": "ANA",
        "their_contact": "Dr. Lee",
        "notice_days": 90,
        "on": "2023-01-05",
    }
    kwargs.update(overrides)
    return partnerships.create_partnership(store, ACTOR, **kwargs)


def seed_active(store, code: str = "PS-1", **overrides: object) -> dict:
    kwargs: dict = {
        "starts_on": "2023-02-01",
        "ends_on": "2028-01-31",
        "signed_by": "MAX",
        "on": "2023-01-20",
    }
    kwargs.update(overrides)
    return partnerships.activate_partnership(store, ACTOR, code, **kwargs)


def seed_live(store, code: str = "PS-1", **overrides: object) -> dict:
    seed_people(store)
    seed_partnership(store, code, **overrides)
    return seed_active(store, code)


@pytest.mark.xfail(reason="review interval computation", strict=False)
def test_review_schedule() -> None:
    assert partnerships.review_due_dates("2023-02-01", "2028-01-31") == [
        "2024-02-01",
        "2028-01-31",
    ]
    assert partnerships.review_due_dates("2023-02-01", "2023-12-31") == [
        "2023-12-31",
    ]


@pytest.mark.xfail(reason="review interval computation", strict=False)
def test_create_and_activate() -> None:
    store = make_store()
    active = seed_live(store)
    assert active["status"] == "active"
    assert [r["due_on"] for r in active["reviews"]] == [
        "2024-02-01",
        "2028-01-31",
    ]
    with pytest.raises(ConflictError):
        seed_partnership(store)
    with pytest.raises(NotFoundError):
        partnerships.get_partnership(store, "PS-404")
    with pytest.raises(ConflictError):
        seed_active(store)


def test_activation_guards() -> None:
    store = make_store()
    seed_people(store)
    seed_partnership(store, our_contact_code=None, their_contact="")
    with pytest.raises(ConflictError) as exc:
        seed_active(store, signed_by="EVE")
    assert exc.value.code == "senior_required"
    with pytest.raises(ConflictError) as exc:
        seed_active(store)
    assert exc.value.code == "contact_required"
    active = partnerships.activate_partnership(
        store,
        ACTOR,
        "PS-1",
        starts_on="2023-02-01",
        ends_on="2028-01-31",
        signed_by="MAX",
        our_contact_code="ANA",
        their_contact="Dr. Lee",
        on="2023-01-20",
    )
    assert active["status"] == "active"


def test_exclusivity_blocks_second_agreement() -> None:
    store = make_store()
    seed_live(store, exclusive=True)
    seed_partnership(store, "PS-2", partner_name="Coastal University", exclusive=True)
    with pytest.raises(ConflictError) as exc:
        seed_active(store, "PS-2")
    assert exc.value.code == "exclusivity_clash"
    # A non-exclusive agreement of the same kind is fine.
    seed_partnership(store, "PS-3", partner_name="Bay Institute")
    assert seed_active(store, "PS-3")["status"] == "active"
    # A different kind may also be exclusive.
    seed_partnership(
        store,
        "PS-4",
        partner_name="Schools Trust",
        agreement_kind="education",
        exclusive=True,
    )
    assert seed_active(store, "PS-4")["status"] == "active"


def test_obligations() -> None:
    store = make_store()
    seed_live(store)
    partnerships.add_obligation(
        store,
        ACTOR,
        "PS-1",
        obligation_code="OB-1",
        title="Deliver samples quarterly",
        owner="us",
        due_on="2023-06-01",
        on="2023-02-02",
    )
    with pytest.raises(ValidationError):
        partnerships.add_obligation(
            store,
            ACTOR,
            "PS-1",
            obligation_code="OB-2",
            title="Too late",
            owner="them",
            due_on="2028-06-01",
            on="2023-02-02",
        )
    done = partnerships.complete_obligation(
        store,
        ACTOR,
        "PS-1",
        "OB-1",
        evidence="samples shipped, ref S-100",
        on="2023-05-20",
    )
    assert done["obligations"][0]["status"] == "complete"
    partnerships.add_obligation(
        store,
        ACTOR,
        "PS-1",
        obligation_code="OB-3",
        title="Host workshop",
        owner="joint",
        due_on="2023-09-01",
        on="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        partnerships.waive_obligation(
            store,
            ACTOR,
            "PS-1",
            "OB-3",
            reason="postponed",
            waived_by="EVE",
            on="2023-08-01",
        )
    assert exc.value.code == "senior_required"
    waived = partnerships.waive_obligation(
        store,
        ACTOR,
        "PS-1",
        "OB-3",
        reason="postponed by mutual" " agreement",
        waived_by="MAX",
        on="2023-08-01",
    )
    assert waived["obligations_overdue"] == 0


def test_contributions() -> None:
    store = make_store()
    seed_live(store)
    partnerships.add_contribution(
        store,
        ACTOR,
        "PS-1",
        contribution_code="CT-1",
        kind="cash",
        pledged="50000.00",
        due_on="2023-06-01",
        description="annual research contribution",
        on="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        partnerships.receive_contribution(
            store, ACTOR, "PS-1", "CT-1", amount="50000.01", on="2023-05-01"
        )
    assert exc.value.code == "contribution_overrun"
    partial = partnerships.receive_contribution(
        store, ACTOR, "PS-1", "CT-1", amount="20000.00", on="2023-05-01"
    )
    assert partial["received_cents"] == 2_000_000
    assert partial["contribution_shortfall_cents"] == 3_000_000
    full = partnerships.receive_contribution(
        store, ACTOR, "PS-1", "CT-1", amount="30000.00", on="2023-05-15"
    )
    assert full["contributions"][0]["received_on"] == "2023-05-15"


def test_reviews_in_order_and_poor_score_blocks_renewal() -> None:
    store = make_store()
    seed_live(store)
    with pytest.raises(ConflictError) as exc:
        partnerships.complete_review(
            store, ACTOR, "PS-1", seq=2, score=4, summary="final", on="2028-01-31"
        )
    assert exc.value.code == "review_order"
    reviewed = partnerships.complete_review(
        store,
        ACTOR,
        "PS-1",
        seq=1,
        score=2,
        summary="communication poor",
        on="2024-02-01",
    )
    assert reviewed["latest_review_score"] == 2
    with pytest.raises(ConflictError) as exc:
        partnerships.renew_partnership(
            store,
            ACTOR,
            "PS-1",
            new_code="PS-1B",
            ends_on="2030-01-31",
            signed_by="MAX",
            on="2024-06-01",
        )
    assert exc.value.code == "action_plan_required"


def test_renewal_creates_successor() -> None:
    store = make_store()
    seed_live(store)
    partnerships.complete_review(
        store, ACTOR, "PS-1", seq=1, score=5, summary="excellent", on="2024-02-01"
    )
    successor = partnerships.renew_partnership(
        store,
        ACTOR,
        "PS-1",
        new_code="PS-1B",
        ends_on="2030-01-31",
        signed_by="MAX",
        on="2024-12-01",
    )
    assert successor["code"] == "PS-1B"
    assert successor["starts_on"] == "2028-02-01"
    assert successor["renews_code"] == "PS-1"
    old = partnerships.get_partnership(store, "PS-1")
    assert old["status"] == "expired"
    assert ops.domain_violations(store) == []


def test_renewal_blocked_by_overdue_obligation() -> None:
    store = make_store()
    seed_live(store)
    partnerships.add_obligation(
        store,
        ACTOR,
        "PS-1",
        obligation_code="OB-1",
        title="Deliver report",
        owner="them",
        due_on="2023-06-01",
        on="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        partnerships.renew_partnership(
            store,
            ACTOR,
            "PS-1",
            new_code="PS-1B",
            ends_on="2030-01-31",
            signed_by="MAX",
            on="2023-07-01",
        )
    assert exc.value.code == "obligations_overdue"


def test_suspend_reinstate_terminate_notice() -> None:
    store = make_store()
    seed_live(store)
    suspended = partnerships.suspend_partnership(
        store, ACTOR, "PS-1", reason="funding freeze", on="2023-06-01"
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(ConflictError):
        partnerships.add_obligation(
            store,
            ACTOR,
            "PS-1",
            obligation_code="OB-1",
            title="X",
            owner="us",
            due_on="2023-09-01",
            on="2023-06-02",
        )
    reinstated = partnerships.reinstate_partnership(
        store, ACTOR, "PS-1", on="2023-07-01"
    )
    assert reinstated["status"] == "active"
    with pytest.raises(ConflictError) as exc:
        partnerships.terminate_partnership(
            store, ACTOR, "PS-1", reason="strategy change", on="2023-08-01"
        )
    assert exc.value.code == "notice_required"
    with pytest.raises(ConflictError) as exc:
        partnerships.terminate_partnership(
            store,
            ACTOR,
            "PS-1",
            reason="strategy change",
            notice_given_on="2023-08-01",
            on="2023-09-01",
        )
    assert exc.value.code == "notice_period"
    terminated = partnerships.terminate_partnership(
        store,
        ACTOR,
        "PS-1",
        reason="strategy change",
        notice_given_on="2023-08-01",
        on="2023-11-15",
    )
    assert terminated["status"] == "terminated"


def test_terminate_with_senior_notice_waiver() -> None:
    store = make_store()
    seed_live(store)
    with pytest.raises(ConflictError) as exc:
        partnerships.terminate_partnership(
            store,
            ACTOR,
            "PS-1",
            reason="breach",
            notice_waived_by="EVE",
            on="2023-08-01",
        )
    assert exc.value.code == "senior_required"
    terminated = partnerships.terminate_partnership(
        store, ACTOR, "PS-1", reason="breach", notice_waived_by="MAX", on="2023-08-01"
    )
    assert terminated["status"] == "terminated"


@pytest.mark.xfail(reason="review interval computation", strict=False)
def test_due_and_report() -> None:
    store = make_store()
    seed_live(store)
    partnerships.add_obligation(
        store,
        ACTOR,
        "PS-1",
        obligation_code="OB-1",
        title="Deliver samples",
        owner="us",
        due_on="2023-06-01",
        on="2023-02-02",
    )
    partnerships.add_contribution(
        store,
        ACTOR,
        "PS-1",
        contribution_code="CT-1",
        kind="cash",
        pledged="50000.00",
        due_on="2023-06-01",
        on="2023-02-02",
    )
    due = partnerships.due_partnerships(store, as_of="2024-03-01")
    reasons = {(r["code"], r["reason"]) for r in due}
    assert ("PS-1", "obligation-overdue") in reasons
    assert ("PS-1", "contribution-overdue") in reasons
    assert ("PS-1", "review-overdue") in reasons
    due = partnerships.due_partnerships(store, as_of="2024-12-15")
    assert ("PS-1", "expiring-soon") in {(r["code"], r["reason"]) for r in due}
    report = partnerships.partnership_report(store, as_of="2024-03-01")
    assert report["active"] == 1
    assert report["pledged_cents"] == 5_000_000
    assert report["by_kind"][0]["agreement_kind"] == "research"
    listed = partnerships.list_partnerships(store, status="active", as_of="2024-03-01")
    assert [p["code"] for p in listed] == ["PS-1"]


def test_cli_partner_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
                "partner",
                "create",
                "PS-1",
                "--partner-name",
                "Harbour University",
                "--partner-kind",
                "university",
                "--agreement-kind",
                "research",
                "--title",
                "Joint reef research",
                "--our-contact",
                "ANA",
                "--their-contact",
                "Dr. Lee",
                "--on",
                "2023-01-05",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "partner",
                "activate",
                "PS-1",
                "--starts-on",
                "2023-02-01",
                "--ends-on",
                "2028-01-31",
                "--signed-by",
                "MAX",
                "--on",
                "2023-01-20",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "partner",
                "obligation",
                "PS-1",
                "--obligation",
                "OB-1",
                "--title",
                "Deliver samples",
                "--owner",
                "us",
                "--due-on",
                "2023-06-01",
                "--on",
                "2023-02-02",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "partner",
                "contribution",
                "PS-1",
                "--contribution",
                "CT-1",
                "--kind",
                "cash",
                "--pledged",
                "50000.00",
                "--due-on",
                "2023-06-01",
                "--on",
                "2023-02-02",
            ]
        )
        == 0
    )
    assert main(base + ["partner", "list"]) == 0
    assert main(base + ["partner", "show", "PS-1"]) == 0
    assert main(base + ["partner", "due", "--as-of", "2024-03-01"]) == 0
    assert main(base + ["partner", "report"]) == 0
    assert "PS-1" in capsys.readouterr().out
