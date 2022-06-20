"""Giving: donors, campaigns, donations, pledges and sponsorships."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import giving, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seed_donor(store: Store, code: str = "PAT", **overrides: object) -> dict:
    kwargs: dict = {"code": code, "name": "Pat Patron", "joined_on": "2025-01-01"}
    kwargs.update(overrides)
    return giving.create_donor(store, ACTOR, **kwargs)


def seed_campaign(store: Store, code: str = "REEF26", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Save the Reef 2026",
        "goal": "10000.00",
        "starts_on": "2026-01-01",
        "ends_on": "2026-12-31",
    }
    kwargs.update(overrides)
    campaign = giving.create_campaign(store, ACTOR, **kwargs)
    giving.set_campaign_status(store, ACTOR, code, "active")
    return campaign


def seed_specimen(store: Store) -> dict:
    seed_tank(store)
    seed_species(store)
    return specimens.create_specimen(
        store,
        ACTOR,
        code="NEMO-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
        name="Nemo pair",
    )


# -- donors and campaigns -------------------------------------------------


def test_donor_create_and_anonymity() -> None:
    store = make_store()
    pat = seed_donor(store)
    assert pat["anonymous"] is False
    seed_donor(store, "SHY", name="Shy Giver", anonymous=True)
    rows = giving.list_donors(store)
    assert rows[1]["recognition_name"] == "Anonymous"
    assert giving.donor_summary(store, "SHY")["recognition_name"] == "Anonymous"
    with pytest.raises(ConflictError):
        seed_donor(store)
    with pytest.raises(ValidationError):
        seed_donor(store, "BAD", email="not-an-email")
    with pytest.raises(NotFoundError):
        giving.get_donor(store, "NOPE")


def test_campaign_lifecycle_and_progress() -> None:
    store = make_store()
    seed_donor(store)
    campaign = giving.create_campaign(
        store,
        ACTOR,
        code="REEF26",
        name="Save the Reef",
        goal="1000.00",
        starts_on="2026-01-01",
        ends_on="2026-06-30",
    )
    assert campaign["status"] == "draft"
    with pytest.raises(ConflictError):  # draft campaigns take no donations
        giving.record_donation(
            store,
            ACTOR,
            amount="50.00",
            donor_code="PAT",
            campaign_code="REEF26",
            donated_on="2026-02-01",
        )
    giving.set_campaign_status(store, ACTOR, "REEF26", "active")
    with pytest.raises(ConflictError):  # outside the window
        giving.record_donation(
            store,
            ACTOR,
            amount="50.00",
            donor_code="PAT",
            campaign_code="REEF26",
            donated_on="2026-09-01",
        )
    giving.record_donation(
        store,
        ACTOR,
        amount="250.00",
        donor_code="PAT",
        campaign_code="REEF26",
        donated_on="2026-02-01",
    )
    summary = giving.campaign_summary(store, "REEF26", as_of="2026-02-02")
    assert summary["raised_cents"] == 25_000
    assert summary["percent_of_goal"] == 25.0
    assert summary["goal_reached"] is False
    assert summary["remaining_cents"] == 75_000
    assert summary["donor_count"] == 1
    giving.record_donation(
        store,
        ACTOR,
        amount="750.00",
        campaign_code="REEF26",
        donated_on="2026-03-01",
    )
    assert giving.campaign_summary(store, "REEF26")["goal_reached"] is True
    giving.set_campaign_status(store, ACTOR, "REEF26", "closed")
    with pytest.raises(ConflictError):
        giving.set_campaign_status(store, ACTOR, "REEF26", "active")
    assert len(giving.list_campaigns(store, status="closed")) == 1
    with pytest.raises(ValidationError):
        giving.create_campaign(store, ACTOR, code="ZERO", name="Zero", goal="0")


# -- donations ------------------------------------------------------------


def test_donation_receipts_ledger_and_refund() -> None:
    store = make_store()
    seed_donor(store)
    first = giving.record_donation(
        store, ACTOR, amount="25.50", donor_code="PAT", donated_on="2026-01-10"
    )
    second = giving.record_donation(
        store, ACTOR, amount="10.00", donated_on="2026-01-11"
    )
    assert first["receipt_number"] == "DON-000001"
    assert second["receipt_number"] == "DON-000002"
    assert second["donor_code"] is None
    ledger = store.all("SELECT * FROM payments WHERE kind = 'donation' ORDER BY id")
    assert [row["amount_cents"] for row in ledger] == [2550, 1000]
    summary = giving.donor_summary(store, "PAT")
    assert summary["total_cents"] == 2550
    assert summary["donation_count"] == 1
    assert summary["last_gift_on"] == "2026-01-10"
    refunded = giving.refund_donation(
        store,
        ACTOR,
        int(first["id"]),
        reason="duplicate charge",
        on="2026-01-12",
    )
    assert refunded["status"] == "refunded"
    refunds = store.all("SELECT * FROM payments WHERE kind = 'refund'")
    assert refunds[0]["amount_cents"] == -2550
    assert giving.donor_summary(store, "PAT")["total_cents"] == 0
    with pytest.raises(ConflictError):
        giving.refund_donation(store, ACTOR, int(first["id"]), reason="again")
    with pytest.raises(ValidationError):
        giving.record_donation(store, ACTOR, amount="0")
    with pytest.raises(ValidationError):
        giving.record_donation(store, ACTOR, amount="5.00", method="comp")
    assert len(giving.list_donations(store, status="received")) == 1
    with pytest.raises(NotFoundError):
        giving.get_donation(store, 999)


# -- pledges --------------------------------------------------------------


def test_pledge_schedule_payments_and_completion() -> None:
    store = make_store()
    seed_donor(store)
    seed_campaign(store)
    pledge = giving.create_pledge(
        store,
        ACTOR,
        donor_code="PAT",
        total="1000.00",
        instalment="300.00",
        frequency="monthly",
        campaign_code="REEF26",
        starts_on="2026-01-15",
    )
    assert pledge["instalments_total"] == 4
    schedule = pledge["schedule"]
    assert [s["amount_cents"] for s in schedule] == [30000, 30000, 30000, 10000]
    assert schedule[1]["due_on"] == "2026-02-15"
    assert giving.expected_paid_by(pledge, "2026-02-20") == 60000
    paid = giving.pay_pledge_instalment(
        store, ACTOR, int(pledge["id"]), on="2026-01-15"
    )
    assert paid["paid_cents"] == 30000
    assert paid["percent_paid"] == 30.0
    with pytest.raises(ConflictError):  # more than remains
        giving.pay_pledge_instalment(
            store, ACTOR, int(pledge["id"]), amount="800.00", on="2026-02-15"
        )
    giving.pay_pledge_instalment(
        store, ACTOR, int(pledge["id"]), amount="700.00", on="2026-02-15"
    )
    done = giving.get_pledge(store, int(pledge["id"]))
    assert done["status"] == "completed"
    assert done["remaining_cents"] == 0
    with pytest.raises(ConflictError):
        giving.pay_pledge_instalment(store, ACTOR, int(pledge["id"]))
    # Instalments counted toward the campaign.
    assert giving.campaign_summary(store, "REEF26")["raised_cents"] == 100_000


def test_pledge_overdue_cancel_and_validation() -> None:
    store = make_store()
    seed_donor(store)
    with pytest.raises(ValidationError):
        giving.create_pledge(
            store, ACTOR, donor_code="PAT", total="100.00", instalment="200.00"
        )
    pledge = giving.create_pledge(
        store,
        ACTOR,
        donor_code="PAT",
        total="600.00",
        instalment="100.00",
        frequency="quarterly",
        starts_on="2026-01-01",
    )
    overdue = giving.overdue_pledges(store, "2026-05-01")
    assert len(overdue) == 1
    assert overdue[0]["expected_cents"] == 20000  # Jan + Apr instalments
    assert overdue[0]["shortfall"] == "$200.00"
    giving.pay_pledge_instalment(
        store, ACTOR, int(pledge["id"]), amount="200.00", on="2026-05-01"
    )
    assert giving.overdue_pledges(store, "2026-05-01") == []
    with pytest.raises(ValidationError):
        giving.set_pledge_status(
            store, ACTOR, int(pledge["id"]), "completed", reason="x"
        )
    cancelled = giving.set_pledge_status(
        store, ACTOR, int(pledge["id"]), "cancelled", reason="donor moved away"
    )
    assert cancelled["status"] == "cancelled"
    assert len(giving.list_pledges(store, donor_code="PAT")) == 1
    with pytest.raises(NotFoundError):
        giving.get_pledge(store, 999)


# -- sponsorships ---------------------------------------------------------


def test_sponsorship_lifecycle_and_exclusivity() -> None:
    store = make_store()
    seed_specimen(store)
    seed_donor(store)
    seed_donor(store, "SAM", name="Sam Sponsor")
    with pytest.raises(ValidationError):  # two targets
        giving.create_sponsorship(
            store,
            ACTOR,
            donor_code="PAT",
            monthly="20.00",
            specimen_code="NEMO-1",
            tank_code="REEF-1",
        )
    sponsorship = giving.create_sponsorship(
        store,
        ACTOR,
        donor_code="PAT",
        monthly="20.00",
        specimen_code="NEMO-1",
        term_months=3,
        starts_on="2026-01-01",
        exclusive=True,
    )
    assert sponsorship["target"] == "specimen NEMO-1"
    assert sponsorship["ends_on"] == "2026-04-01"
    assert sponsorship["next_due_on"] == "2026-01-01"
    with pytest.raises(ConflictError):  # exclusive blocks another sponsor
        giving.create_sponsorship(
            store,
            ACTOR,
            donor_code="SAM",
            monthly="15.00",
            specimen_code="NEMO-1",
            starts_on="2026-01-01",
        )
    paid = giving.pay_sponsorship(
        store, ACTOR, int(sponsorship["id"]), months=2, on="2026-01-01"
    )
    assert paid["paid_cents"] == 4000
    assert paid["next_due_on"] == "2026-03-01"
    with pytest.raises(ConflictError):  # runs past the term
        giving.pay_sponsorship(store, ACTOR, int(sponsorship["id"]), months=3)
    done = giving.pay_sponsorship(
        store, ACTOR, int(sponsorship["id"]), months=1, on="2026-03-01"
    )
    assert done["status"] == "completed"
    # Target is free again once the exclusive sponsorship completes.
    giving.create_sponsorship(
        store,
        ACTOR,
        donor_code="SAM",
        monthly="15.00",
        specimen_code="NEMO-1",
        starts_on="2026-04-01",
    )
    assert giving.donor_summary(store, "PAT")["total_cents"] == 6000


def test_sponsorship_lapse_renew_cancel() -> None:
    store = make_store()
    seed_tank(store)
    seed_donor(store)
    sponsorship = giving.create_sponsorship(
        store,
        ACTOR,
        donor_code="PAT",
        monthly="50.00",
        tank_code="REEF-1",
        term_months=12,
        starts_on="2026-01-01",
    )
    # Within the 30-day grace period nothing lapses.
    assert (
        giving.lapse_overdue_sponsorships(store, ACTOR, as_of="2026-01-20")[
            "lapsed_count"
        ]
        == 0
    )
    result = giving.lapse_overdue_sponsorships(store, ACTOR, as_of="2026-03-01")
    assert result["lapsed_ids"] == [int(sponsorship["id"])]
    assert giving.get_sponsorship(store, int(sponsorship["id"]))["status"] == "lapsed"
    renewed = giving.renew_sponsorship(
        store, ACTOR, int(sponsorship["id"]), term_months=6, on="2026-03-05"
    )
    assert renewed["status"] == "active"
    assert renewed["next_due_on"] == "2026-03-05"
    assert renewed["ends_on"] == "2027-07-01"
    cancelled = giving.cancel_sponsorship(
        store, ACTOR, int(sponsorship["id"]), reason="budget cut"
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(ConflictError):
        giving.renew_sponsorship(store, ACTOR, int(sponsorship["id"]))
    with pytest.raises(ConflictError):  # donor still has no commitments now
        giving.set_donor_status(store, ACTOR, "PAT", "active")
    assert (
        giving.set_donor_status(store, ACTOR, "PAT", "inactive")["status"] == "inactive"
    )
    with pytest.raises(NotFoundError):
        giving.get_sponsorship(store, 999)


def test_giving_report_masks_anonymous() -> None:
    store = make_store()
    seed_donor(store)
    seed_donor(store, "SHY", name="Shy Giver", anonymous=True)
    seed_campaign(store)
    giving.record_donation(
        store,
        ACTOR,
        amount="100.00",
        donor_code="PAT",
        campaign_code="REEF26",
        donated_on="2026-02-01",
    )
    giving.record_donation(
        store, ACTOR, amount="500.00", donor_code="SHY", donated_on="2026-02-02"
    )
    report = giving.giving_report(store, since="2026-01-01", until="2026-12-31")
    assert report["total_cents"] == 60_000
    assert report["donation_count"] == 2
    assert report["top_donors"][0]["name"] == "Anonymous"
    assert report["top_donors"][0]["recognition_name"] == "Anonymous"
    assert report["by_campaign"][0]["campaign_code"] == "GENERAL"
    with pytest.raises(ValidationError):
        giving.giving_report(store, since="2026-12-31", until="2026-01-01")


def test_giving_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["donor", "create", "PAT", "--name", "Pat Patron"]) == 0
    assert (
        main(
            base
            + [
                "campaign",
                "create",
                "REEF26",
                "--name",
                "Save Reef",
                "--goal",
                "10000.00",
                "--starts-on",
                "2026-01-01",
                "--ends-on",
                "2026-12-31",
            ]
        )
        == 0
    )
    assert main(base + ["campaign", "status", "REEF26", "active"]) == 0
    assert (
        main(
            base
            + [
                "donation",
                "record",
                "--amount",
                "100.00",
                "--donor",
                "PAT",
                "--campaign",
                "REEF26",
                "--on",
                "2026-02-01",
            ]
        )
        == 0
    )
    assert main(base + ["donation", "list"]) == 0
    assert (
        main(
            base
            + [
                "pledge",
                "create",
                "--donor",
                "PAT",
                "--total",
                "600.00",
                "--instalment",
                "100.00",
                "--starts-on",
                "2026-01-01",
            ]
        )
        == 0
    )
    assert main(base + ["pledge", "pay", "1", "--on", "2026-01-01"]) == 0
    assert main(base + ["pledge", "overdue", "--as-of", "2026-06-01"]) == 0
    assert main(base + ["exhibit", "create", "REEF", "--name", "Reef"]) == 0
    assert (
        main(
            base
            + [
                "sponsorship",
                "create",
                "--donor",
                "PAT",
                "--monthly",
                "25.00",
                "--exhibit",
                "REEF",
                "--starts-on",
                "2026-01-01",
            ]
        )
        == 0
    )
    assert main(base + ["sponsorship", "pay", "1", "--on", "2026-01-01"]) == 0
    assert main(base + ["sponsorship", "list"]) == 0
    assert main(base + ["giving", "report"]) == 0
    assert main(base + ["donor", "show", "PAT"]) == 0
    assert main(base + ["campaign", "list"]) == 0
    out = capsys.readouterr().out
    assert "DON-000001" in out
