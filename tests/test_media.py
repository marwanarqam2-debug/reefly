"""Media permits: derived fees, welfare/insurance gates, footage."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_tank

from reefly import exhibits, keepers, media, ops, tanks
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-10"
SHOOT = "2023-09-15"


def seeded():
    store = make_store()
    seed_exhibit(store)  # REEF
    seed_tank(store)  # REEF-1
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="MIA", name="Mia", role="manager")
    keepers.create_keeper(store, ACTOR, code="VET", name="Vera", role="vet-tech")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    return store


def request(store, code="MED-1", **kwargs):
    kwargs.setdefault("outlet", "Ocean Films")
    kwargs.setdefault("kind", "documentary")
    kwargs.setdefault("purpose", "reef restoration segment")
    kwargs.setdefault("shoot_on", SHOOT)
    kwargs.setdefault("start_time", "10:00")
    kwargs.setdefault("end_time", "13:00")
    kwargs.setdefault("crew_size", 4)
    kwargs.setdefault("exhibit_code", "REEF")
    kwargs.setdefault("insurance_reference", "PL-100")
    kwargs.setdefault("insurance_expiry_on", "2024-01-01")
    kwargs.setdefault("on", DAY)
    return media.create_request(store, ACTOR, code=code, **kwargs)


def approved(store, code="MED-1", **kwargs):
    row = request(store, code, **kwargs)
    media.start_review(store, ACTOR, code, reviewer_code="BEN", on=DAY)
    media.assign_escort(store, ACTOR, code, keeper_code="ANA", on=DAY)
    if row["needs_welfare"]:
        media.welfare_signoff(store, ACTOR, code, keeper_code="VET", on=DAY)
    return media.approve_request(store, ACTOR, code, on=DAY)


def test_fee_derivation():
    store = seeded()
    row = request(store)
    assert row["fee_cents"] == 25000
    assert row["needs_welfare"] is False
    big = request(
        store,
        "MED-2",
        kind="commercial",
        crew_size=9,
        drone=True,
        start_time="19:00",
        end_time="22:00",
    )
    # 50000 + 4*2000 crew + 10000 drone = 68000, +50% after hours.
    assert big["fee_cents"] == 102000
    assert big["after_hours"] is True
    news = request(
        store,
        "MED-3",
        kind="news",
        crew_size=2,
        insurance_reference="",
        insurance_expiry_on=None,
    )
    assert news["fee_cents"] == 0
    assert (
        media.location_fee_cents(
            "social", 5, drone=False, start_minutes=600, end_minutes=700
        )
        == 15000
    )
    with pytest.raises(ValidationError):
        request(store, "MED-4", shoot_on="2023-08-01")
    with pytest.raises(ValidationError) as exc:
        request(store, "MED-4", insurance_expiry_on=None)
    assert exc.value.code == "insurance_incomplete"
    with pytest.raises(NotFoundError):
        media.get_request(store, "NOPE")
    assert ops.domain_violations(store) == []


def test_tank_exhibit_linking():
    store = seeded()
    seed_exhibit(store, code="RIVER")
    with pytest.raises(ConflictError) as exc:
        request(store, exhibit_code="RIVER", tank_code="REEF-1")
    assert exc.value.code == "tank_exhibit_mismatch"
    row = request(store, "MED-2", exhibit_code=None, tank_code="REEF-1")
    assert row["exhibit_code"] == "REEF"


def test_approval_gates_escort_welfare_insurance():
    store = seeded()
    request(store, flash=True)
    with pytest.raises(ConflictError):
        media.approve_request(store, ACTOR, "MED-1", on=DAY)
    media.start_review(store, ACTOR, "MED-1", reviewer_code="BEN", on=DAY)
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-1", on=DAY)
    assert exc.value.code == "escort_required"
    media.assign_escort(store, ACTOR, "MED-1", keeper_code="ANA", on=DAY)
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-1", on=DAY)
    assert exc.value.code == "welfare_required"
    with pytest.raises(ConflictError) as exc:
        media.welfare_signoff(store, ACTOR, "MED-1", keeper_code="ANA", on=DAY)
    assert exc.value.code == "welfare_role_required"
    with pytest.raises(ConflictError) as exc:
        media.welfare_signoff(store, ACTOR, "MED-1", keeper_code="BEN", on=DAY)
    assert exc.value.code == "welfare_not_independent"
    media.welfare_signoff(store, ACTOR, "MED-1", keeper_code="VET", on=DAY)
    row = media.approve_request(
        store, ACTOR, "MED-1", conditions="no flash near nursery", on=DAY
    )
    assert row["status"] == "approved"
    # Insurance must cover the shoot date.
    request(
        store,
        "MED-2",
        shoot_on="2023-09-16",
        insurance_expiry_on="2023-09-01",
    )
    media.start_review(store, ACTOR, "MED-2", reviewer_code="BEN", on=DAY)
    media.assign_escort(store, ACTOR, "MED-2", keeper_code="ANA", on=DAY)
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-2", on=DAY)
    assert exc.value.code == "insurance_expired"
    media.record_insurance(
        store, ACTOR, "MED-2", reference="PL-200", expiry_on="2024-06-01", on=DAY
    )
    assert media.approve_request(store, ACTOR, "MED-2", on=DAY)["status"] == "approved"
    assert ops.domain_violations(store) == []


def test_overlap_one_crew_per_gallery():
    store = seeded()
    approved(store, "MED-1")
    request(store, "MED-2", start_time="12:00", end_time="14:00")
    media.start_review(store, ACTOR, "MED-2", reviewer_code="BEN", on=DAY)
    media.assign_escort(store, ACTOR, "MED-2", keeper_code="ANA", on=DAY)
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-2", on=DAY)
    assert exc.value.code == "shoot_overlap"
    # Back-to-back is fine.
    approved(store, "MED-3", start_time="13:00", end_time="15:00")
    assert ops.domain_violations(store) == []


def test_fee_waiver_rules():
    store = seeded()
    request(store, "MED-1", kind="educational", crew_size=3)
    with pytest.raises(ConflictError) as exc:
        media.waive_fee(
            store, ACTOR, "MED-1", approved_by="BEN", reason="school", on=DAY
        )
    assert exc.value.code == "waiver_role_required"
    row = media.waive_fee(
        store, ACTOR, "MED-1", approved_by="MIA", reason="curriculum film", on=DAY
    )
    assert row["fee_waived"] is True
    assert row["fee_due_cents"] == 0
    request(store, "MED-2", kind="commercial")
    with pytest.raises(ConflictError) as exc:
        media.waive_fee(
            store, ACTOR, "MED-2", approved_by="MIA", reason="friend", on=DAY
        )
    assert exc.value.code == "fee_not_waivable"
    assert ops.domain_violations(store) == []


def test_schedule_pay_complete_footage_publish():
    store = seeded()
    approved(store)
    with pytest.raises(ConflictError) as exc:
        media.schedule_request(store, ACTOR, "MED-1", on=DAY)
    assert exc.value.code == "fee_unpaid"
    with pytest.raises(ConflictError) as exc:
        media.record_payment(store, ACTOR, "MED-1", amount_cents=25001, on=DAY)
    assert exc.value.code == "overpayment"
    media.record_payment(store, ACTOR, "MED-1", amount_cents=25000, on=DAY)
    media.schedule_request(store, ACTOR, "MED-1", on=DAY)
    with pytest.raises(ValidationError):
        media.complete_request(store, ACTOR, "MED-1", on=DAY)
    row = media.complete_request(store, ACTOR, "MED-1", on=SHOOT)
    assert row["footage_due_on"] == "2023-10-15"
    due = media.due_media(store, as_of="2023-10-20")
    assert ("MED-1", "footage-overdue") in {(r["code"], r["kind"]) for r in due}
    media.record_footage(store, ACTOR, "MED-1", on="2023-10-20")
    with pytest.raises(ConflictError):
        media.record_footage(store, ACTOR, "MED-1", on="2023-10-21")
    row = media.record_publication(
        store, ACTOR, "MED-1", url="https://example.org/film", on="2023-11-01"
    )
    assert row["published_on"] == "2023-11-01"
    assert ops.domain_violations(store) == []


def test_decline_and_cancellation_refunds():
    store = seeded()
    request(store, "MED-1")
    media.start_review(store, ACTOR, "MED-1", reviewer_code="BEN", on=DAY)
    media.record_payment(store, ACTOR, "MED-1", amount_cents=25000, on=DAY)
    row = media.decline_request(
        store, ACTOR, "MED-1", reason="nursery closed that week", on=DAY
    )
    assert row["status"] == "declined"
    assert row["refund_cents"] == 25000
    # Cancel 20 days out: full refund. 10 days: half. 3 days: none.
    for code, cancel_on, refund in (
        ("MED-2", "2023-08-26", 25000),
        ("MED-3", "2023-09-05", 12500),
        ("MED-4", "2023-09-12", 0),
    ):
        approved(
            store, code, shoot_on="2023-09-15", start_time="14:00", end_time="16:00"
        )
        media.record_payment(store, ACTOR, code, amount_cents=25000, on=DAY)
        row = media.cancel_request(store, ACTOR, code, on=cancel_on)
        assert row["refund_cents"] == refund, code
    assert media.cancellation_refund_cents(10000, 14) == 10000
    assert media.cancellation_refund_cents(10000, 7) == 5000
    assert ops.domain_violations(store) == []


def test_closed_exhibit_and_inactive_tank_block_approval():
    store = seeded()
    request(store, "MED-1", tank_code="REEF-1")
    media.start_review(store, ACTOR, "MED-1", reviewer_code="BEN", on=DAY)
    media.assign_escort(store, ACTOR, "MED-1", keeper_code="ANA", on=DAY)
    tanks.set_tank_status(store, ACTOR, "REEF-1", "maintenance", reason="reseal")
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-1", on=DAY)
    assert exc.value.code == "tank_not_active"
    tanks.set_tank_status(store, ACTOR, "REEF-1", "active")
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance", reason="works")
    with pytest.raises(ConflictError) as exc:
        media.approve_request(store, ACTOR, "MED-1", on=DAY)
    assert exc.value.code == "exhibit_not_open"


def test_due_list_and_report():
    store = seeded()
    request(store, "MED-1", flash=True)
    due = media.due_media(store, as_of="2023-08-20")
    kinds = {(r["code"], r["kind"]) for r in due}
    assert ("MED-1", "review-overdue") in kinds
    assert ("MED-1", "welfare-missing") in kinds
    due = media.due_media(store, as_of="2023-09-10")
    kinds = {(r["code"], r["kind"]) for r in due}
    assert ("MED-1", "shoot-soon-unapproved") in kinds
    approved(store, "MED-2", shoot_on="2023-09-16")
    media.record_payment(store, ACTOR, "MED-2", amount_cents=25000, on=DAY)
    media.schedule_request(store, ACTOR, "MED-2", on=DAY)
    media.complete_request(store, ACTOR, "MED-2", on="2023-09-16")
    media.record_footage(store, ACTOR, "MED-2", on="2023-09-20")
    report = media.media_report(store, as_of="2023-09-30", days=90)
    assert report["permits"] == 2
    assert report["completed"] == 1
    assert report["charged_cents"] == 50000
    assert report["paid_cents"] == 25000
    assert report["footage_owed"] == 1
    assert report["footage_on_time_percent"] == 100.0
    assert ops.domain_violations(store) == []


def test_cli_media_flow(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef",
                "--visitor-capacity",
                "400",
            ]
        )
        == 0
    )
    capsys.readouterr()
    for code, role in (("ANA", "keeper"), ("BEN", "senior-keeper")):
        assert (
            main(base + ["keeper", "create", code, "--name", code, "--role", role]) == 0
        )
        capsys.readouterr()
    assert (
        main(
            base
            + [
                "media",
                "create",
                "MED-1",
                "--outlet",
                "Ocean Films",
                "--kind",
                "documentary",
                "--purpose",
                "reef film",
                "--shoot-on",
                SHOOT,
                "--start-time",
                "10:00",
                "--end-time",
                "13:00",
                "--crew-size",
                "4",
                "--exhibit",
                "REEF",
                "--insurance-reference",
                "PL-100",
                "--insurance-expiry-on",
                "2024-01-01",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["fee_cents"] == 25000
    assert (
        main(base + ["media", "review", "MED-1", "--reviewer", "BEN", "--on", DAY]) == 0
    )
    capsys.readouterr()
    assert (
        main(base + ["media", "escort", "MED-1", "--keeper", "ANA", "--on", DAY]) == 0
    )
    capsys.readouterr()
    assert main(base + ["media", "approve", "MED-1", "--on", DAY]) == 0
    capsys.readouterr()
    assert (
        main(base + ["media", "pay", "MED-1", "--amount-cents", "25000", "--on", DAY])
        == 0
    )
    capsys.readouterr()
    assert main(base + ["media", "schedule", "MED-1", "--on", DAY]) == 0
    capsys.readouterr()
    assert main(base + ["media", "complete", "MED-1", "--on", SHOOT]) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["footage_due_on"] == "2023-10-15"
    assert main(base + ["media", "list", "--status", "completed"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in listed] == ["MED-1"]
    assert main(base + ["media", "due", "--as-of", DAY]) == 0
    capsys.readouterr()
    assert main(base + ["media", "report", "--as-of", "2023-09-30"]) == 0
    capsys.readouterr()
