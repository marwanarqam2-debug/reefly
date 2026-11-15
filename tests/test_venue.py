"""Venue hire: pricing, holds, overlap buffers, deposits, refunds."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import exhibits, keepers, ops, venue
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-10"
EVENT = "2023-10-20"  # 71 days after DAY


def seeded():
    store = make_store()
    seed_exhibit(store)  # REEF
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="MIA", name="Mia", role="manager")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    venue.create_space(
        store,
        ACTOR,
        code="REEF-GAL",
        name="Reef Gallery",
        kind="gallery",
        standing_capacity=200,
        seated_capacity=120,
        hourly_rate_cents=12000,
        exhibit_code="REEF",
        after_hours_allowed=True,
    )
    venue.create_space(
        store,
        ACTOR,
        code="CLASS-1",
        name="Classroom One",
        kind="classroom",
        standing_capacity=40,
        seated_capacity=30,
        hourly_rate_cents=3000,
    )
    return store


def booking(store, code="HIRE-1", **kwargs):
    kwargs.setdefault("space_code", "REEF-GAL")
    kwargs.setdefault("client_name", "Acme Ltd")
    kwargs.setdefault("client_kind", "corporate")
    kwargs.setdefault("event_on", EVENT)
    kwargs.setdefault("start_time", "19:00")
    kwargs.setdefault("end_time", "22:00")
    kwargs.setdefault("guests", 100)
    kwargs.setdefault("on", DAY)
    return venue.create_booking(store, ACTOR, code=code, **kwargs)


def confirmed(store, code="HIRE-1"):
    row = booking(store, code)
    venue.hold_booking(store, ACTOR, code, on=DAY)
    venue.set_duty_manager(store, ACTOR, code, keeper_code="BEN", on=DAY)
    venue.record_payment(
        store,
        ACTOR,
        code,
        kind="deposit",
        amount_cents=row["deposit_due_cents"],
        on=DAY,
    )
    return venue.confirm_booking(store, ACTOR, code, on=DAY)


def test_space_validation_and_retire_gate():
    store = seeded()
    with pytest.raises(ValidationError):
        venue.create_space(
            store,
            ACTOR,
            code="BAD",
            name="Bad",
            kind="gallery",
            standing_capacity=50,
            seated_capacity=80,
            hourly_rate_cents=1000,
        )
    with pytest.raises(ConflictError):
        venue.create_space(
            store,
            ACTOR,
            code="REEF-GAL",
            name="Again",
            kind="gallery",
            standing_capacity=50,
            seated_capacity=40,
            hourly_rate_cents=1000,
        )
    with pytest.raises(NotFoundError):
        venue.get_space(store, "NOPE")
    confirmed(store)
    with pytest.raises(ConflictError) as exc:
        venue.retire_space(store, ACTOR, "REEF-GAL", on=DAY)
    assert exc.value.code == "space_has_bookings"
    retired = venue.retire_space(store, ACTOR, "CLASS-1", on=DAY)
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        booking(store, "HIRE-2", space_code="CLASS-1", guests=10)
    assert [s["code"] for s in venue.list_spaces(store, status="active")] == [
        "REEF-GAL"
    ]


def test_pricing_discounts_and_deposit():
    store = seeded()
    row = booking(store)
    # 3 hours at 12000 cents, no discount, deposit a quarter.
    assert row["hire_fee_cents"] == 36000
    assert row["discount_cents"] == 0
    assert row["total_cents"] == 36000
    assert row["deposit_due_cents"] == 9000
    assert row["after_hours"] is True
    charity = booking(
        store,
        "HIRE-2",
        client_name="Ocean Trust",
        client_kind="charity",
        charity_number="CH-123",
        event_on="2023-10-21",
    )
    assert charity["discount_cents"] == 9000
    assert charity["total_cents"] == 27000
    member = booking(store, "HIRE-3", client_kind="member", event_on="2023-10-22")
    assert member["discount_cents"] == 3600
    with pytest.raises(ValidationError) as exc:
        booking(store, "HIRE-4", client_kind="charity", event_on="2023-10-23")
    assert exc.value.code == "charity_number_required"
    # Short hire bills the two-hour minimum, rounded to the half hour.
    short = booking(
        store,
        "HIRE-5",
        space_code="CLASS-1",
        start_time="10:00",
        end_time="10:40",
        guests=10,
    )
    assert short["hire_fee_cents"] == 6000
    assert venue.hire_fee_cents(12000, 150, 120) == 30000
    assert venue.deposit_due_cents(10001) == 2501


def test_capacity_layout_and_after_hours_rules():
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        booking(store, guests=201)
    assert exc.value.code == "capacity_exceeded"
    with pytest.raises(ConflictError):
        booking(store, layout="seated", guests=121)
    seated = booking(store, layout="seated", guests=120)
    assert seated["guests"] == 120
    with pytest.raises(ConflictError) as exc:
        booking(
            store,
            "HIRE-2",
            space_code="CLASS-1",
            start_time="19:00",
            end_time="21:00",
            guests=10,
        )
    assert exc.value.code == "after_hours_not_allowed"
    with pytest.raises(ValidationError):
        booking(store, "HIRE-3", start_time="22:00", end_time="21:00")
    with pytest.raises(ValidationError):
        booking(store, "HIRE-3", event_on="2023-08-01")


def test_overlap_includes_buffers_and_expired_holds_free_the_space():
    store = seeded()
    booking(store)
    venue.hold_booking(store, ACTOR, "HIRE-1", on=DAY)
    # 19:00-22:00 with 60m buffers blocks 18:00-23:00.
    booking(store, "HIRE-2", start_time="16:30", end_time="17:30", guests=50)
    with pytest.raises(ConflictError) as exc:
        venue.hold_booking(store, ACTOR, "HIRE-2", on=DAY)
    assert exc.value.code == "space_overlap"
    early = booking(store, "HIRE-3", start_time="15:00", end_time="16:00", guests=50)
    assert early["status"] == "enquiry"
    venue.hold_booking(store, ACTOR, "HIRE-3", on=DAY)
    # The first hold expires 2023-08-24; after that HIRE-2 can hold.
    venue.hold_booking(store, ACTOR, "HIRE-2", on="2023-08-25")
    assert venue.get_booking(store, "HIRE-2")["status"] == "provisional"


def test_addons_recompute_totals_and_escort_rules():
    store = seeded()
    booking(store)
    venue.hold_booking(store, ACTOR, "HIRE-1", on=DAY)
    venue.set_duty_manager(store, ACTOR, "HIRE-1", keeper_code="BEN", on=DAY)
    with pytest.raises(ConflictError) as exc:
        venue.add_addon(
            store, ACTOR, "HIRE-1", kind="catering", quantity=101, unit_cents=2500
        )
    assert exc.value.code == "addon_exceeds_guests"
    with pytest.raises(ValidationError):
        venue.add_addon(store, ACTOR, "HIRE-1", kind="av", quantity=2, unit_cents=5000)
    with pytest.raises(ConflictError) as exc:
        venue.add_addon(
            store, ACTOR, "HIRE-1", kind="encounter", quantity=10, unit_cents=4000
        )
    assert exc.value.code == "escort_required"
    with pytest.raises(ConflictError) as exc:
        venue.add_addon(
            store,
            ACTOR,
            "HIRE-1",
            kind="encounter",
            quantity=10,
            unit_cents=4000,
            keeper_code="BEN",
        )
    assert exc.value.code == "escort_not_independent"
    with pytest.raises(ConflictError) as exc:
        venue.add_addon(
            store,
            ACTOR,
            "HIRE-1",
            kind="encounter",
            quantity=21,
            unit_cents=4000,
            keeper_code="ANA",
        )
    assert exc.value.code == "encounter_capacity"
    venue.add_addon(
        store, ACTOR, "HIRE-1", kind="catering", quantity=100, unit_cents=2500
    )
    venue.add_addon(
        store,
        ACTOR,
        "HIRE-1",
        kind="encounter",
        quantity=10,
        unit_cents=4000,
        keeper_code="ANA",
    )
    row = venue.get_booking(store, "HIRE-1")
    assert row["addons_cents"] == 290000
    assert row["total_cents"] == 326000
    assert row["deposit_due_cents"] == 81500
    assert len(venue.list_addons(store, "HIRE-1")) == 2
    with pytest.raises(ConflictError):
        venue.set_duty_manager(store, ACTOR, "HIRE-1", keeper_code="ANA", on=DAY)


def test_confirm_gates_deposit_manager_and_exhibit():
    store = seeded()
    booking(store)
    with pytest.raises(ConflictError):
        venue.confirm_booking(store, ACTOR, "HIRE-1", on=DAY)
    venue.hold_booking(store, ACTOR, "HIRE-1", on=DAY)
    with pytest.raises(ConflictError) as exc:
        venue.confirm_booking(store, ACTOR, "HIRE-1", on=DAY)
    assert exc.value.code == "deposit_unpaid"
    venue.record_payment(
        store, ACTOR, "HIRE-1", kind="deposit", amount_cents=9000, on=DAY
    )
    with pytest.raises(ConflictError) as exc:
        venue.confirm_booking(store, ACTOR, "HIRE-1", on=DAY)
    assert exc.value.code == "duty_manager_required"
    with pytest.raises(ConflictError) as exc:
        venue.set_duty_manager(store, ACTOR, "HIRE-1", keeper_code="ANA", on=DAY)
    assert exc.value.code == "duty_manager_role_required"
    venue.set_duty_manager(store, ACTOR, "HIRE-1", keeper_code="BEN", on=DAY)
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance", reason="works")
    with pytest.raises(ConflictError) as exc:
        venue.confirm_booking(store, ACTOR, "HIRE-1", on=DAY)
    assert exc.value.code == "exhibit_not_open"
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "open")
    row = venue.confirm_booking(store, ACTOR, "HIRE-1", on=DAY)
    assert row["status"] == "confirmed"
    assert row["balance_due_on"] == "2023-10-06"


def test_payments_overpayment_and_completion():
    store = seeded()
    row = confirmed(store)
    assert row["outstanding_cents"] == 27000
    with pytest.raises(ConflictError) as exc:
        venue.record_payment(
            store, ACTOR, "HIRE-1", kind="balance", amount_cents=27001, on=DAY
        )
    assert exc.value.code == "overpayment"
    with pytest.raises(ValidationError):
        venue.complete_booking(store, ACTOR, "HIRE-1", actual_guests=90, on=DAY)
    with pytest.raises(ConflictError) as exc:
        venue.complete_booking(store, ACTOR, "HIRE-1", actual_guests=90, on=EVENT)
    assert exc.value.code == "balance_unpaid"
    venue.record_payment(
        store, ACTOR, "HIRE-1", kind="balance", amount_cents=27000, on="2023-10-01"
    )
    with pytest.raises(ConflictError):
        venue.complete_booking(store, ACTOR, "HIRE-1", actual_guests=201, on=EVENT)
    done = venue.complete_booking(store, ACTOR, "HIRE-1", actual_guests=112, on=EVENT)
    assert done["status"] == "completed"
    assert done["actual_guests"] == 112
    assert ops.domain_violations(store) == []


def test_cancellation_tiers_and_no_show():
    store = seeded()
    # 71 days out: full refund of everything paid.
    confirmed(store, "HIRE-1")
    venue.record_payment(
        store, ACTOR, "HIRE-1", kind="balance", amount_cents=27000, on=DAY
    )
    row = venue.cancel_booking(store, ACTOR, "HIRE-1", reason="postponed", on=DAY)
    assert row["cancellation_charge_cents"] == 0
    assert row["refund_cents"] == 36000
    # 45 days out: half the deposit is kept.
    confirmed(store, "HIRE-2")
    row = venue.cancel_booking(store, ACTOR, "HIRE-2", on="2023-09-05")
    assert row["cancellation_charge_cents"] == 4500
    assert row["refund_cents"] == 4500
    # 20 days out: the whole deposit is kept.
    confirmed(store, "HIRE-3")
    row = venue.cancel_booking(store, ACTOR, "HIRE-3", on="2023-09-30")
    assert row["cancellation_charge_cents"] == 9000
    assert row["refund_cents"] == 0
    # 5 days out: deposit plus half the balance.
    confirmed(store, "HIRE-4")
    venue.record_payment(
        store, ACTOR, "HIRE-4", kind="balance", amount_cents=27000, on=DAY
    )
    row = venue.cancel_booking(store, ACTOR, "HIRE-4", on="2023-10-15")
    assert row["cancellation_charge_cents"] == 9000 + 13500
    assert row["refund_cents"] == 13500
    # No-show charges the full total, no refund.
    confirmed(store, "HIRE-5")
    with pytest.raises(ValidationError):
        venue.mark_no_show(store, ACTOR, "HIRE-5", on=EVENT)
    row = venue.mark_no_show(store, ACTOR, "HIRE-5", on="2023-10-21")
    assert row["status"] == "no-show"
    assert row["cancellation_charge_cents"] == 36000
    assert row["refund_cents"] == 0
    assert venue.cancellation_charge_cents(36000, 9000, 60) == 0
    assert venue.cancellation_charge_cents(36000, 9000, 14) == 9000
    assert ops.domain_violations(store) == []


def test_expire_holds_refunds_and_due_list():
    store = seeded()
    booking(store)
    venue.hold_booking(store, ACTOR, "HIRE-1", on=DAY)
    venue.record_payment(
        store, ACTOR, "HIRE-1", kind="deposit", amount_cents=9000, on=DAY
    )
    due = venue.due_hire(store, as_of="2023-08-22")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("HIRE-1", "hold-expiring") in kinds
    assert ("HIRE-1", "duty-manager-missing") in kinds
    expired = venue.expire_holds(store, ACTOR, as_of="2023-08-25")
    assert [row["code"] for row in expired] == ["HIRE-1"]
    assert expired[0]["refund_cents"] == 9000
    assert expired[0]["status"] == "cancelled"
    # A confirmed booking with an overdue balance shows in due.
    confirmed(store, "HIRE-2")
    due = venue.due_hire(store, as_of="2023-10-10")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("HIRE-2", "balance-overdue") in kinds
    due = venue.due_hire(store, as_of="2023-10-21")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("HIRE-2", "event-passed-open") in kinds


def test_report_rollup():
    store = seeded()
    confirmed(store, "HIRE-1")
    venue.record_payment(
        store, ACTOR, "HIRE-1", kind="balance", amount_cents=27000, on=DAY
    )
    venue.complete_booking(store, ACTOR, "HIRE-1", actual_guests=110, on=EVENT)
    booking(
        store,
        "HIRE-2",
        client_kind="charity",
        charity_number="CH-9",
        event_on="2023-10-21",
    )
    venue.cancel_booking(store, ACTOR, "HIRE-2", on=DAY)
    report = venue.hire_report(store, as_of="2023-10-31", days=90)
    assert report["bookings"] == 2
    assert report["completed"] == 1
    assert report["cancelled"] == 1
    assert report["cancellation_percent"] == 50.0
    assert report["booked_cents"] == 36000
    assert report["collected_cents"] == 36000
    assert report["discount_cents"] == 9000
    assert report["avg_actual_guests"] == 110.0
    assert report["by_space"][0]["booked_hours"] == 3.0
    assert ops.domain_violations(store) == []


def test_cli_hire_flow(tmp_path, capsys):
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
    assert (
        main(
            base
            + ["keeper", "create", "BEN", "--name", "Ben", "--role", "senior-keeper"]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            base
            + [
                "hire",
                "space-create",
                "GAL",
                "--name",
                "Gallery",
                "--kind",
                "gallery",
                "--standing-capacity",
                "200",
                "--seated-capacity",
                "120",
                "--hourly-rate-cents",
                "12000",
                "--exhibit",
                "REEF",
                "--after-hours",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            base
            + [
                "hire",
                "create",
                "HIRE-1",
                "--space",
                "GAL",
                "--client",
                "Acme",
                "--client-kind",
                "corporate",
                "--event-on",
                EVENT,
                "--start-time",
                "19:00",
                "--end-time",
                "22:00",
                "--guests",
                "100",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["total_cents"] == 36000
    assert main(base + ["hire", "hold", "HIRE-1", "--on", DAY]) == 0
    capsys.readouterr()
    assert (
        main(base + ["hire", "duty-manager", "HIRE-1", "--keeper", "BEN", "--on", DAY])
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            base
            + [
                "hire",
                "pay",
                "HIRE-1",
                "--kind",
                "deposit",
                "--amount-cents",
                "9000",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(base + ["hire", "confirm", "HIRE-1", "--on", DAY]) == 0
    confirmed_row = json.loads(capsys.readouterr().out)
    assert confirmed_row["status"] == "confirmed"
    assert main(base + ["hire", "list", "--status", "confirmed"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in listed] == ["HIRE-1"]
    assert main(base + ["hire", "due", "--as-of", DAY]) == 0
    capsys.readouterr()
    assert main(base + ["hire", "report", "--as-of", "2023-10-31"]) == 0
    capsys.readouterr()
