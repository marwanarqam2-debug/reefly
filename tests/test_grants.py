"""Grants: awards, tranches, milestones, expenses, match, closing."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import grants, keepers, ops
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_keepers(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MAX", name="Max", role="manager")


def seed_grant(store, code: str = "GR-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "funder": "Ocean Trust",
        "title": "Reef restoration genetics",
        "purpose": "research",
        "requested": "120000.00",
        "lead_code": "ANA",
        "on": "2023-01-10",
    }
    kwargs.update(overrides)
    return grants.create_grant(store, ACTOR, **kwargs)


def seed_awarded(store, code: str = "GR-1", **overrides: object) -> dict:
    kwargs: dict = {
        "awarded": "100000.00",
        "starts_on": "2023-02-01",
        "ends_on": "2024-01-31",
        "tranches": 2,
        "tranche_interval_months": 6,
        "match_percent": 10,
        "report_interval_months": 6,
        "on": "2023-01-20",
    }
    kwargs.update(overrides)
    return grants.award_grant(store, ACTOR, code, **kwargs)


def seed_active(store, code: str = "GR-1") -> dict:
    seed_keepers(store)
    seed_grant(store, code)
    seed_awarded(store, code)
    return grants.activate_grant(store, ACTOR, code, on="2023-02-01")


def test_tranche_schedule_and_match_arithmetic() -> None:
    rows = grants.tranche_schedule(10_000_001, 3, "2023-02-01", 4)
    assert [r[1] for r in rows] == ["2023-02-01", "2023-06-01", "2023-10-01"]
    assert sum(r[2] for r in rows) == 10_000_001
    assert rows[-1][2] == rows[0][2] + 2
    assert grants.match_required_cents(10_000_001, 10) == 1_000_001
    assert grants.match_required_cents(100, 0) == 0
    assert grants.report_due_dates("2023-02-01", "2024-01-31", 6) == [
        "2023-08-01",
        "2024-01-31",
    ]
    assert grants.report_due_dates("2023-02-01", "2023-05-01", 6) == [
        "2023-05-01",
    ]


def test_create_and_award_derives_tranches() -> None:
    store = make_store()
    seed_keepers(store)
    grant = seed_grant(store)
    assert grant["status"] == "applied"
    assert grant["requested_cents"] == 12_000_000
    awarded = seed_awarded(store)
    assert awarded["status"] == "awarded"
    assert [t["amount_cents"] for t in awarded["tranches"]] == [
        5_000_000,
        5_000_000,
    ]
    assert [t["due_on"] for t in awarded["tranches"]] == [
        "2023-02-01",
        "2023-08-01",
    ]
    assert awarded["match_required_cents"] == 1_000_000
    with pytest.raises(ConflictError):
        seed_grant(store)
    with pytest.raises(NotFoundError):
        grants.get_grant(store, "GR-404")


def test_award_refusals() -> None:
    store = make_store()
    seed_keepers(store)
    seed_grant(store)
    with pytest.raises(ConflictError) as exc:
        seed_awarded(store, awarded="120000.01")
    assert exc.value.code == "award_exceeds_request"
    with pytest.raises(ValidationError):
        seed_awarded(store, ends_on="2023-02-01")
    with pytest.raises(ValidationError) as exc:
        seed_awarded(store, tranches=4, tranche_interval_months=6)
    assert exc.value.code == "tranche_beyond_period"
    seed_awarded(store)
    with pytest.raises(ConflictError):
        seed_awarded(store)


def test_decline_and_withdraw() -> None:
    store = make_store()
    seed_keepers(store)
    seed_grant(store, "GR-D")
    declined = grants.decline_grant(
        store, ACTOR, "GR-D", reason="out of scope", on="2023-02-01"
    )
    assert declined["status"] == "declined"
    with pytest.raises(ConflictError):
        grants.withdraw_grant(
            store, ACTOR, "GR-D", reason="changed mind", on="2023-02-02"
        )
    seed_grant(store, "GR-W")
    seed_awarded(store, "GR-W")
    withdrawn = grants.withdraw_grant(
        store, ACTOR, "GR-W", reason="terms unacceptable", on="2023-02-02"
    )
    assert withdrawn["status"] == "withdrawn"


def test_activation_needs_lead_and_period() -> None:
    store = make_store()
    seed_keepers(store)
    seed_grant(store, lead_code=None)
    seed_awarded(store)
    with pytest.raises(ConflictError) as exc:
        grants.activate_grant(store, ACTOR, "GR-1", on="2023-02-01")
    assert exc.value.code == "lead_required"
    store2 = make_store()
    seed_keepers(store2)
    seed_grant(store2)
    seed_awarded(store2)
    with pytest.raises(ConflictError) as exc:
        grants.activate_grant(store2, ACTOR, "GR-1", on="2023-01-15")
    assert exc.value.code == "before_period"
    active = grants.activate_grant(store2, ACTOR, "GR-1", on="2023-02-01")
    assert active["status"] == "active"
    assert [r["due_on"] for r in active["reports"]] == [
        "2023-08-01",
        "2024-01-31",
    ]


def test_milestone_gate_blocks_tranche() -> None:
    store = make_store()
    seed_active(store)
    grants.add_milestone(
        store,
        ACTOR,
        "GR-1",
        milestone_code="MS-1",
        title="Baseline survey",
        due_on="2023-07-01",
        on="2023-02-02",
    )
    grants.gate_tranche(
        store, ACTOR, "GR-1", seq=2, milestone_code="MS-1", on="2023-02-02"
    )
    grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="50000.00", on="2023-02-03"
    )
    with pytest.raises(ConflictError) as exc:
        grants.receive_tranche(
            store, ACTOR, "GR-1", seq=2, amount="1000.00", on="2023-08-01"
        )
    assert exc.value.code in ("milestone_gate", "milestone_overdue")
    grants.complete_milestone(
        store,
        ACTOR,
        "GR-1",
        "MS-1",
        evidence="survey dataset archived",
        on="2023-06-20",
    )
    received = grants.receive_tranche(
        store, ACTOR, "GR-1", seq=2, amount="50000.00", on="2023-08-01"
    )
    assert received["received_cents"] == 10_000_000
    with pytest.raises(ConflictError):
        grants.complete_milestone(
            store, ACTOR, "GR-1", "MS-1", evidence="again", on="2023-08-02"
        )


def test_tranche_order_and_overrun() -> None:
    store = make_store()
    seed_active(store)
    with pytest.raises(ConflictError) as exc:
        grants.receive_tranche(
            store, ACTOR, "GR-1", seq=2, amount="1.00", on="2023-02-02"
        )
    assert exc.value.code == "tranche_order"
    with pytest.raises(ConflictError) as exc:
        grants.receive_tranche(
            store, ACTOR, "GR-1", seq=1, amount="50000.01", on="2023-02-02"
        )
    assert exc.value.code == "tranche_overrun"
    partial = grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="20000.00", on="2023-02-02"
    )
    assert partial["received_cents"] == 2_000_000
    assert partial["tranches"][0]["received_on"] is None
    full = grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="30000.00", on="2023-02-05"
    )
    assert full["tranches"][0]["received_on"] == "2023-02-05"


def test_milestone_waive_needs_senior() -> None:
    store = make_store()
    seed_active(store)
    grants.add_milestone(
        store,
        ACTOR,
        "GR-1",
        milestone_code="MS-1",
        title="Workshop",
        due_on="2023-05-01",
        on="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        grants.waive_milestone(
            store,
            ACTOR,
            "GR-1",
            "MS-1",
            reason="funder agreed",
            waived_by="EVE",
            on="2023-04-01",
        )
    assert exc.value.code == "senior_required"
    waived = grants.waive_milestone(
        store,
        ACTOR,
        "GR-1",
        "MS-1",
        reason="funder agreed",
        waived_by="MAX",
        on="2023-04-01",
    )
    assert waived["milestones"][0]["status"] == "waived"
    with pytest.raises(ValidationError):
        grants.add_milestone(
            store,
            ACTOR,
            "GR-1",
            milestone_code="MS-2",
            title="Too late",
            due_on="2024-03-01",
            on="2023-04-01",
        )


def test_expense_rules() -> None:
    store = make_store()
    seed_active(store)
    with pytest.raises(ConflictError) as exc:
        grants.record_expense(
            store,
            ACTOR,
            "GR-1",
            category="construction",
            amount="100.00",
            description="new lab",
            on="2023-03-01",
        )
    assert exc.value.code == "ineligible_category"
    with pytest.raises(ConflictError) as exc:
        grants.record_expense(
            store,
            ACTOR,
            "GR-1",
            category="lab",
            amount="100.00",
            description="reagents",
            on="2023-03-01",
        )
    assert exc.value.code == "insufficient_received"
    grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="50000.00", on="2023-02-03"
    )
    spent = grants.record_expense(
        store,
        ACTOR,
        "GR-1",
        category="lab",
        amount="40000.00",
        description="sequencing",
        match_amount="5000.00",
        on="2023-03-01",
    )
    assert spent["spent_cents"] == 4_000_000
    assert spent["match_contributed_cents"] == 500_000
    assert spent["match_remaining_cents"] == 500_000
    with pytest.raises(ConflictError) as exc:
        grants.record_expense(
            store,
            ACTOR,
            "GR-1",
            category="lab",
            amount="20000.00",
            description="more sequencing",
            on="2023-03-02",
        )
    assert exc.value.code == "insufficient_received"
    with pytest.raises(ConflictError) as exc:
        grants.record_expense(
            store,
            ACTOR,
            "GR-1",
            category="lab",
            amount="1.00",
            description="late",
            on="2024-02-01",
        )
    assert exc.value.code == "outside_period"
    expenses = grants.list_expenses(store, "GR-1", category="lab")
    assert len(expenses) == 1


def test_reports_in_order() -> None:
    store = make_store()
    seed_active(store)
    with pytest.raises(ConflictError) as exc:
        grants.submit_report(store, ACTOR, "GR-1", seq=2, on="2023-08-01")
    assert exc.value.code == "report_order"
    grants.submit_report(store, ACTOR, "GR-1", seq=1, on="2023-08-01")
    done = grants.submit_report(store, ACTOR, "GR-1", seq=2, on="2024-01-31")
    assert done["reports_pending"] == 0
    with pytest.raises(ConflictError):
        grants.submit_report(store, ACTOR, "GR-1", seq=2, on="2024-02-01")


def test_close_requires_everything_settled() -> None:
    store = make_store()
    seed_active(store)
    grants.add_milestone(
        store,
        ACTOR,
        "GR-1",
        milestone_code="MS-1",
        title="Final dataset",
        due_on="2023-12-01",
        on="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        grants.close_grant(store, ACTOR, "GR-1", on="2024-01-31")
    assert exc.value.code == "milestones_pending"
    grants.complete_milestone(
        store, ACTOR, "GR-1", "MS-1", evidence="dataset published", on="2023-12-01"
    )
    with pytest.raises(ConflictError) as exc:
        grants.close_grant(store, ACTOR, "GR-1", on="2024-01-31")
    assert exc.value.code == "reports_pending"
    grants.submit_report(store, ACTOR, "GR-1", seq=1, on="2023-08-01")
    grants.submit_report(store, ACTOR, "GR-1", seq=2, on="2024-01-31")
    with pytest.raises(ConflictError) as exc:
        grants.close_grant(store, ACTOR, "GR-1", on="2024-01-31")
    assert exc.value.code == "match_unmet"
    grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="50000.00", on="2023-02-03"
    )
    grants.record_expense(
        store,
        ACTOR,
        "GR-1",
        category="staff",
        amount="10000.00",
        description="researcher time (match)",
        match_amount="10000.00",
        on="2023-06-01",
    )
    with pytest.raises(ConflictError) as exc:
        grants.close_grant(store, ACTOR, "GR-1", on="2024-01-31")
    assert exc.value.code == "unspent_unreturned"
    closed = grants.close_grant(
        store, ACTOR, "GR-1", returned="40000.00", on="2024-01-31"
    )
    assert closed["status"] == "closed"
    assert closed["returned_cents"] == 4_000_000
    assert ops.domain_violations(store) == []


def test_close_with_senior_return_waiver() -> None:
    store = make_store()
    seed_active(store)
    grants.receive_tranche(
        store, ACTOR, "GR-1", seq=1, amount="50000.00", on="2023-02-03"
    )
    grants.record_expense(
        store,
        ACTOR,
        "GR-1",
        category="staff",
        amount="10000.00",
        description="match time",
        match_amount="10000.00",
        on="2023-06-01",
    )
    grants.submit_report(store, ACTOR, "GR-1", seq=1, on="2023-08-01")
    grants.submit_report(store, ACTOR, "GR-1", seq=2, on="2024-01-31")
    with pytest.raises(ConflictError) as exc:
        grants.close_grant(
            store, ACTOR, "GR-1", return_waived_by="EVE", on="2024-01-31"
        )
    assert exc.value.code == "senior_required"
    closed = grants.close_grant(
        store, ACTOR, "GR-1", return_waived_by="MAX", on="2024-01-31"
    )
    assert closed["status"] == "closed"


def test_due_and_report() -> None:
    store = make_store()
    seed_active(store)
    seed_grant(store, "GR-OLD", on="2022-01-01")
    grants.add_milestone(
        store,
        ACTOR,
        "GR-1",
        milestone_code="MS-1",
        title="Survey",
        due_on="2023-03-01",
        on="2023-02-02",
    )
    due = grants.due_grants(store, as_of="2023-09-01")
    reasons = {(r["code"], r["reason"]) for r in due}
    assert ("GR-OLD", "stale-application") in reasons
    assert ("GR-1", "tranche-unreceived") in reasons
    assert ("GR-1", "milestone-overdue") in reasons
    assert ("GR-1", "report-overdue") in reasons
    report = grants.grant_report(store, as_of="2023-09-01")
    assert report["active"] == 1
    assert report["awarded_cents"] == 10_000_000
    assert report["by_purpose"][0]["purpose"] == "research"
    listed = grants.list_grants(store, status="active", as_of="2023-09-01")
    assert [g["code"] for g in listed] == ["GR-1"]


def test_cli_grant_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert (
        main(
            base
            + [
                "keeper",
                "create",
                "ANA",
                "--name",
                "Ana",
                "--role",
                "senior-keeper",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "grant",
                "create",
                "GR-1",
                "--funder",
                "Ocean Trust",
                "--title",
                "Reef genetics",
                "--purpose",
                "research",
                "--requested",
                "120000.00",
                "--lead",
                "ANA",
                "--on",
                "2023-01-10",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "grant",
                "award",
                "GR-1",
                "--awarded",
                "100000.00",
                "--starts-on",
                "2023-02-01",
                "--ends-on",
                "2024-01-31",
                "--tranches",
                "2",
                "--match-percent",
                "10",
                "--on",
                "2023-01-20",
            ]
        )
        == 0
    )
    assert main(base + ["grant", "activate", "GR-1", "--on", "2023-02-01"]) == 0
    assert (
        main(
            base
            + [
                "grant",
                "receive",
                "GR-1",
                "--seq",
                "1",
                "--amount",
                "50000.00",
                "--on",
                "2023-02-03",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "grant",
                "expense",
                "GR-1",
                "--category",
                "lab",
                "--amount",
                "1000.00",
                "--description",
                "reagents",
                "--on",
                "2023-03-01",
            ]
        )
        == 0
    )
    assert main(base + ["grant", "list", "--status", "active"]) == 0
    assert main(base + ["grant", "show", "GR-1"]) == 0
    assert main(base + ["grant", "expenses", "GR-1"]) == 0
    assert main(base + ["grant", "due", "--as-of", "2023-09-01"]) == 0
    assert main(base + ["grant", "report"]) == 0
    out = capsys.readouterr().out
    assert "GR-1" in out
