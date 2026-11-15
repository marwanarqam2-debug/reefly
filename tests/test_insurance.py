"""Insurance: policies, premium installments, claims, due/report."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import insurance, keepers, ops, safety
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_keepers(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(store, ACTOR, code="MAX", name="Max", role="manager")


def seed_policy(store, code: str = "PL-2023", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "insurer": "Harbour Mutual",
        "kind": "public-liability",
        "policy_number": "HM-1001",
        "coverage_limit": "1000000.00",
        "deductible": "5000.00",
        "premium": "24000.00",
        "installments": 4,
        "starts_on": "2023-01-01",
        "ends_on": "2023-12-31",
        "on": "2022-12-15",
    }
    kwargs.update(overrides)
    return insurance.create_policy(store, ACTOR, **kwargs)


def seed_claim(store, code: str = "CLM-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "policy_code": "PL-2023",
        "loss_kind": "visitor-injury",
        "occurred_on": "2023-03-10",
        "description": "Visitor slipped by the ray pool",
        "claimed": "20000.00",
        "on": "2023-03-15",
    }
    kwargs.update(overrides)
    return insurance.create_claim(store, ACTOR, **kwargs)


def test_installment_schedule_splits_and_dates() -> None:
    rows = insurance.installment_schedule(2_400_001, 4, "2023-01-01")
    assert [r[0] for r in rows] == [1, 2, 3, 4]
    assert [r[1] for r in rows] == [
        "2023-01-01",
        "2023-04-01",
        "2023-07-01",
        "2023-10-01",
    ]
    assert sum(r[2] for r in rows) == 2_400_001
    assert rows[-1][2] == rows[0][2] + 1
    monthly = insurance.installment_schedule(1200, 12, "2023-01-31")
    assert monthly[1][1] == "2023-02-28"


def test_approved_amount_arithmetic() -> None:
    assert insurance.approved_amount_cents(2_000_000, 100_000_000, 0, 500_000) == (
        1_500_000
    )
    # Capped by the unused limit, then the deductible comes off.
    assert (
        insurance.approved_amount_cents(90_000_000, 100_000_000, 80_000_000, 500_000)
        == 19_500_000
    )
    assert insurance.approved_amount_cents(400_000, 100_000_000, 0, 500_000) == 0


def test_policy_create_derives_schedule() -> None:
    store = make_store()
    policy = seed_policy(store)
    assert policy["status"] == "active"
    assert len(policy["installments"]) == 4
    assert policy["premium_outstanding_cents"] == 2_400_000
    assert policy["covers_on"] is False  # as_of is the creation day
    shown = insurance.get_policy(store, "PL-2023", as_of="2023-06-01")
    assert shown["covers_on"] is True
    assert shown["overdue_installments"] == 2
    assert ops.domain_violations(store) == []


def test_policy_validation() -> None:
    store = make_store()
    with pytest.raises(ValidationError):
        seed_policy(store, deductible="1000000.00")
    with pytest.raises(ValidationError):
        seed_policy(store, installments=3)
    with pytest.raises(ValidationError):
        seed_policy(store, ends_on="2023-01-01")
    with pytest.raises(ValidationError):
        seed_policy(store, premium="0")
    seed_policy(store)
    with pytest.raises(ConflictError) as exc:
        seed_policy(store)
    assert exc.value.code == "already_exists"
    with pytest.raises(NotFoundError):
        insurance.get_policy(store, "NOPE-1")


def test_policy_overlap_and_renewal() -> None:
    store = make_store()
    seed_policy(store)
    with pytest.raises(ConflictError) as exc:
        seed_policy(
            store,
            code="PL-ALT",
            starts_on="2023-07-01",
            ends_on="2024-06-30",
        )
    assert exc.value.code == "policy_overlap"
    # A different kind may run alongside.
    seed_policy(store, code="PROP-2023", kind="property")
    with pytest.raises(ConflictError) as exc:
        seed_policy(
            store,
            code="PL-2024",
            starts_on="2024-01-02",
            ends_on="2024-12-31",
            renews_code="PL-2023",
        )
    assert exc.value.code == "renewal_start"
    renewal = seed_policy(
        store,
        code="PL-2024",
        starts_on="2024-01-01",
        ends_on="2024-12-31",
        renews_code="PL-2023",
    )
    assert renewal["renews_code"] == "PL-2023"
    assert ops.domain_violations(store) == []


def test_premium_payments_accumulate_and_cap() -> None:
    store = make_store()
    seed_policy(store)
    policy = insurance.record_premium_payment(
        store, ACTOR, "PL-2023", seq=1, amount="3000.00", on="2023-01-05"
    )
    first = policy["installments"][0]
    assert first["paid_cents"] == 300_000
    assert first["paid_on"] is None
    policy = insurance.record_premium_payment(
        store, ACTOR, "PL-2023", seq=1, amount="3000.00", on="2023-01-20"
    )
    assert policy["installments"][0]["paid_on"] == "2023-01-20"
    assert policy["premium_paid_cents"] == 600_000
    with pytest.raises(ConflictError) as exc:
        insurance.record_premium_payment(
            store, ACTOR, "PL-2023", seq=2, amount="6000.01", on="2023-04-01"
        )
    assert exc.value.code == "overpayment"
    with pytest.raises(NotFoundError):
        insurance.record_premium_payment(
            store, ACTOR, "PL-2023", seq=9, amount="1.00", on="2023-04-01"
        )


def test_claim_gates() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    with pytest.raises(ConflictError) as exc:
        seed_claim(store, loss_kind="data-breach")
    assert exc.value.code == "loss_not_covered"
    with pytest.raises(ConflictError) as exc:
        seed_claim(store, occurred_on="2022-12-20", on="2023-01-05")
    assert exc.value.code == "outside_policy_period"
    with pytest.raises(ValidationError):
        seed_claim(store, claimed="0")
    claim = seed_claim(store, handler_code="EVE")
    assert claim["status"] == "reported"
    assert claim["indicative_approved_cents"] == 1_500_000
    assert ops.domain_violations(store) == []


def test_claim_incident_link() -> None:
    store = make_store()
    seed_policy(store)
    incident = safety.report_incident(
        store,
        ACTOR,
        kind="visitor-injury",
        severity="medium",
        title="Slip by ray pool",
        occurred_on="2023-03-10",
        people_affected=1,
    )
    claim = seed_claim(store, incident_id=int(incident["id"]))
    assert claim["incident_id"] == incident["id"]
    with pytest.raises(ConflictError) as exc:
        seed_claim(store, code="CLM-2", incident_id=int(incident["id"]))
    assert exc.value.code == "incident_already_claimed"
    other = safety.report_incident(
        store,
        ACTOR,
        kind="near-miss",
        severity="low",
        title="Wet floor spotted",
        occurred_on="2023-03-12",
    )
    with pytest.raises(ConflictError) as exc:
        seed_claim(
            store,
            code="CLM-3",
            occurred_on="2023-03-12",
            incident_id=int(other["id"]),
            on="2023-03-15",
        )
    assert exc.value.code == "incident_loss_mismatch"
    with pytest.raises(ConflictError) as exc:
        seed_claim(
            store,
            code="CLM-4",
            occurred_on="2023-03-11",
            incident_id=int(incident["id"]),
            on="2023-03-15",
        )
    assert exc.value.code == "incident_date_mismatch"


def test_late_report_needs_senior_reason() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    with pytest.raises(ConflictError) as exc:
        seed_claim(store, on="2023-08-01")
    assert exc.value.code == "late_report"
    with pytest.raises(ConflictError) as exc:
        seed_claim(
            store,
            on="2023-08-01",
            late_report_reason="Hospital records arrived late",
            late_approved_by="EVE",
        )
    assert exc.value.code == "late_report_role"
    claim = seed_claim(
        store,
        on="2023-08-01",
        late_report_reason="Hospital records arrived late",
        late_approved_by="MAX",
    )
    assert claim["late_report_reason"] == "Hospital records arrived late"


def test_claim_approval_and_settlement() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    seed_claim(store, handler_code="ANA")
    with pytest.raises(ConflictError) as exc:
        insurance.approve_claim(store, ACTOR, "CLM-1", approved_by="EVE")
    assert exc.value.code == "approval_role"
    with pytest.raises(ConflictError) as exc:
        insurance.approve_claim(store, ACTOR, "CLM-1", approved_by="ANA")
    assert exc.value.code == "approval_not_independent"
    claim = insurance.start_claim_review(store, ACTOR, "CLM-1", on="2023-03-20")
    assert claim["status"] == "under-review"
    claim = insurance.approve_claim(
        store, ACTOR, "CLM-1", approved_by="MAX", on="2023-04-01"
    )
    assert claim["approved_cents"] == 1_500_000
    assert claim["outstanding_cents"] == 1_500_000
    policy = insurance.get_policy(store, "PL-2023", as_of="2023-04-01")
    assert policy["limit_used_cents"] == 1_500_000
    with pytest.raises(ConflictError) as exc:
        insurance.record_claim_payment(
            store, ACTOR, "CLM-1", amount="15000.01", on="2023-04-10"
        )
    assert exc.value.code == "overpayment"
    claim = insurance.record_claim_payment(
        store, ACTOR, "CLM-1", amount="10000.00", on="2023-04-10"
    )
    assert claim["status"] == "approved"
    claim = insurance.record_claim_payment(
        store, ACTOR, "CLM-1", amount="5000.00", on="2023-04-25"
    )
    assert claim["status"] == "settled"
    assert claim["settled_on"] == "2023-04-25"
    with pytest.raises(ConflictError):
        insurance.record_claim_payment(
            store, ACTOR, "CLM-1", amount="1.00", on="2023-04-26"
        )
    assert ops.domain_violations(store) == []


def test_small_claim_must_be_denied_not_approved() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    seed_claim(store, claimed="4000.00")  # below the 5000 deductible
    with pytest.raises(ConflictError) as exc:
        insurance.approve_claim(store, ACTOR, "CLM-1", approved_by="MAX")
    assert exc.value.code == "nothing_to_approve"
    claim = insurance.deny_claim(
        store, ACTOR, "CLM-1", reason="Below deductible", on="2023-03-20"
    )
    assert claim["status"] == "denied"
    with pytest.raises(ConflictError):
        insurance.deny_claim(store, ACTOR, "CLM-1", reason="again")


def test_withdraw_and_cancel_guards() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    seed_claim(store)
    with pytest.raises(ConflictError) as exc:
        insurance.cancel_policy(store, ACTOR, "PL-2023", reason="switching")
    assert exc.value.code == "open_claims"
    claim = insurance.withdraw_claim(
        store, ACTOR, "CLM-1", reason="Visitor withdrew", on="2023-03-20"
    )
    assert claim["status"] == "withdrawn"
    policy = insurance.cancel_policy(
        store,
        ACTOR,
        "PL-2023",
        reason="Insurer exited the market",
        on="2023-05-01",
    )
    assert policy["status"] == "cancelled"
    with pytest.raises(ConflictError):
        insurance.cancel_policy(store, ACTOR, "PL-2023", reason="again")


def test_due_and_report() -> None:
    store = make_store()
    seed_keepers(store)
    seed_policy(store)
    seed_claim(store)
    due = insurance.due_insurance(store, as_of="2023-06-01")
    reasons = {(row["code"], row["reason"]) for row in due}
    assert ("employer-liability", "coverage-gap") in reasons
    assert ("property", "coverage-gap") in reasons
    assert ("PL-2023", "premium-overdue") in reasons
    assert ("CLM-1", "claim-stale") in reasons
    lapse = [
        row
        for row in insurance.due_insurance(store, as_of="2023-09-01")
        if row["reason"] == "premium-overdue" and "lapse" in row["detail"]
    ]
    assert lapse
    expiring = [
        row
        for row in insurance.due_insurance(store, as_of="2023-12-01")
        if row["reason"] == "expiring"
    ]
    assert expiring and expiring[0]["code"] == "PL-2023"
    insurance.approve_claim(store, ACTOR, "CLM-1", approved_by="MAX", on="2023-06-02")
    insurance.record_claim_payment(
        store, ACTOR, "CLM-1", amount="15000.00", on="2023-06-10"
    )
    report = insurance.insurance_report(store, as_of="2023-06-15")
    assert report["policies"] == 1
    assert report["claims"] == 1
    assert report["open_claims"] == 0
    assert report["paid_cents"] == 1_500_000
    assert set(report["coverage_gaps"]) == {"employer-liability", "property"}
    liability = next(r for r in report["by_kind"] if r["kind"] == "public-liability")
    assert liability["loss_ratio_percent"] == 62.5
    assert ops.domain_violations(store) == []


def test_list_filters() -> None:
    store = make_store()
    seed_policy(store)
    seed_policy(store, code="PROP-2023", kind="property")
    seed_claim(store)
    assert len(insurance.list_policies(store)) == 2
    assert len(insurance.list_policies(store, kind="property")) == 1
    assert len(insurance.list_claims(store, status="reported")) == 1
    assert len(insurance.list_claims(store, loss_kind="staff-injury")) == 0
    with pytest.raises(ValidationError):
        insurance.list_policies(store, kind="flood")


def test_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]
    assert main([*base, "init"]) == 0
    assert (
        main(
            [
                *base,
                "keeper",
                "create",
                "MAX",
                "--name",
                "Max",
                "--role",
                "manager",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "policy",
                "create",
                "PL-2023",
                "--insurer",
                "Harbour Mutual",
                "--kind",
                "public-liability",
                "--policy-number",
                "HM-1001",
                "--coverage-limit",
                "1000000.00",
                "--deductible",
                "5000.00",
                "--premium",
                "24000.00",
                "--installments",
                "4",
                "--starts-on",
                "2023-01-01",
                "--ends-on",
                "2023-12-31",
                "--on",
                "2022-12-15",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "policy",
                "pay-premium",
                "PL-2023",
                "--seq",
                "1",
                "--amount",
                "6000.00",
                "--on",
                "2023-01-05",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "claim",
                "create",
                "CLM-1",
                "--policy",
                "PL-2023",
                "--loss-kind",
                "visitor-injury",
                "--occurred-on",
                "2023-03-10",
                "--description",
                "Visitor slipped by the ray pool",
                "--claimed",
                "20000.00",
                "--on",
                "2023-03-15",
            ]
        )
        == 0
    )
    assert main([*base, "claim", "review", "CLM-1", "--on", "2023-03-20"]) == 0
    assert (
        main(
            [
                *base,
                "claim",
                "approve",
                "CLM-1",
                "--approved-by",
                "MAX",
                "--on",
                "2023-04-01",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "claim",
                "pay",
                "CLM-1",
                "--amount",
                "15000.00",
                "--on",
                "2023-04-10",
            ]
        )
        == 0
    )
    assert main([*base, "policy", "list"]) == 0
    assert main([*base, "policy", "show", "PL-2023"]) == 0
    assert main([*base, "policy", "due", "--as-of", "2023-06-01"]) == 0
    assert main([*base, "policy", "report", "--as-of", "2023-06-01"]) == 0
    assert main([*base, "claim", "list"]) == 0
    assert main([*base, "claim", "show", "CLM-1"]) == 0
    assert main([*base, "validate"]) == 0
    out = capsys.readouterr().out
    assert '"valid": true' in out
