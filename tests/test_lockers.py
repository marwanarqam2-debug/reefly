"""Lockers: deposit clock, forced opening, contents, cloakroom."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import lockers
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_bank(store: Store) -> None:
    lockers.create_bank(
        store,
        ACTOR,
        code="MAIN",
        location="entrance hall",
        deposit="10.00",
        overdue_fee_per_hour="2.00",
    )
    lockers.create_locker(store, ACTOR, code="L-1", bank_code="MAIN")
    lockers.create_locker(
        store,
        ACTOR,
        code="L-2",
        bank_code="MAIN",
        size="large",
        accessible=True,
    )


def test_locker_creation_rules() -> None:
    store = make_store()
    seed_bank(store)
    with pytest.raises(ValidationError) as exc:
        lockers.create_locker(
            store,
            ACTOR,
            code="L-3",
            bank_code="MAIN",
            size="small",
            accessible=True,
        )
    assert exc.value.code == "accessible_too_small"
    bank = lockers.get_bank(store, "MAIN")
    assert bank["lockers_total"] == 2
    assert bank["deposit_cents"] == 1000


def test_rental_clock_fee_capped_at_deposit() -> None:
    store = make_store()
    seed_bank(store)
    assert (
        lockers.overdue_fee_cents(480, fee_cents_per_hour=200, deposit_cents=1000) == 0
    )
    assert (
        lockers.overdue_fee_cents(481, fee_cents_per_hour=200, deposit_cents=1000)
        == 200
    )
    # A week overdue still cannot exceed the deposit held.
    assert (
        lockers.overdue_fee_cents(7 * 1440, fee_cents_per_hour=200, deposit_cents=1000)
        == 1000
    )
    rental = lockers.rent_locker(
        store,
        ACTOR,
        locker_code="L-1",
        renter_name="Sam Visitor",
        rented_on="2026-01-05",
        rented_at="10:00",
    )
    assert rental["deposit_cents"] == 1000
    with pytest.raises(ConflictError):
        lockers.rent_locker(
            store,
            ACTOR,
            locker_code="L-1",
            renter_name="Other",
            rented_on="2026-01-05",
        )
    due = lockers.lockers_due(store, as_of="2026-01-05", at="20:30")
    assert [r["id"] for r in due["rentals_overdue"]] == [rental["id"]]
    assert due["rentals_overdue"][0]["fee_cents_now"] == 600
    returned = lockers.return_locker(
        store,
        ACTOR,
        rental["id"],
        returned_on="2026-01-05",
        returned_at="20:30",
    )
    # 10.5 h stayed, 8 included: 3 started overdue hours at 200c.
    assert returned["fee_cents"] == 600
    assert returned["refund_cents"] == 400
    assert lockers.get_locker(store, "L-1")["available"] is True
    assert domain_violations(store) == []


def test_lost_key_forfeits_from_deposit() -> None:
    store = make_store()
    seed_bank(store)
    rental = lockers.rent_locker(
        store,
        ACTOR,
        locker_code="L-1",
        renter_name="Sam Visitor",
        rented_on="2026-01-05",
        rented_at="10:00",
    )
    returned = lockers.return_locker(
        store,
        ACTOR,
        rental["id"],
        returned_on="2026-01-05",
        returned_at="12:00",
        key_lost=True,
    )
    # Lock replacement is 1500c but the deposit caps it at 1000c.
    assert returned["fee_cents"] == 1000
    assert returned["refund_cents"] == 0
    assert lockers.get_locker(store, "L-1")["status"] == "out-of-service"
    assert domain_violations(store) == []


def test_forced_opening_needs_two_distinct_staff() -> None:
    store = make_store()
    seed_bank(store)
    rental = lockers.rent_locker(
        store,
        ACTOR,
        locker_code="L-1",
        renter_name="Sam Visitor",
        rented_on="2026-01-05",
        rented_at="10:00",
    )
    with pytest.raises(ValidationError) as exc:
        lockers.force_open(
            store,
            ACTOR,
            rental["id"],
            first_staff="ana",
            second_staff="Ana",
            reason="unclaimed at close",
            contents="red backpack with camera",
            opened_on="2026-01-05",
            opened_at="18:00",
        )
    assert exc.value.code == "two_staff_required"
    opened = lockers.force_open(
        store,
        ACTOR,
        rental["id"],
        first_staff="ana",
        second_staff="ben",
        reason="unclaimed at close",
        contents="red backpack with camera",
        valuable=True,
        opened_on="2026-01-05",
        opened_at="18:00",
    )
    assert opened["status"] == "held"
    assert opened["retention_until"] == "2026-04-05"
    assert opened["rental"]["status"] == "forced-open"
    assert opened["rental"]["refund_cents"] == 0
    # The locker stays out of service while contents are held.
    assert lockers.get_locker(store, "L-1")["status"] == "out-of-service"
    with pytest.raises(ConflictError) as exc:
        lockers.set_locker_status(store, ACTOR, "L-1", status="in-service")
    assert exc.value.code == "contents_held"
    # A claim must describe the contents.
    with pytest.raises(ConflictError) as exc:
        lockers.claim_contents(
            store,
            ACTOR,
            opened["id"],
            claimed_by="Sam Visitor",
            description_match="blue suitcase",
            claimed_on="2026-01-06",
        )
    assert exc.value.code == "description_mismatch"
    claimed = lockers.claim_contents(
        store,
        ACTOR,
        opened["id"],
        claimed_by="Sam Visitor",
        description_match="red backpack",
        claimed_on="2026-01-06",
    )
    assert claimed["status"] == "claimed"
    assert claimed["deposit_refund_cents"] == 1000
    lockers.set_locker_status(store, ACTOR, "L-1", status="in-service")
    assert domain_violations(store) == []


def test_contents_disposal_waits_out_retention() -> None:
    store = make_store()
    seed_bank(store)
    rental = lockers.rent_locker(
        store,
        ACTOR,
        locker_code="L-1",
        renter_name="Sam Visitor",
        rented_on="2026-01-05",
        rented_at="10:00",
    )
    opened = lockers.force_open(
        store,
        ACTOR,
        rental["id"],
        first_staff="ana",
        second_staff="ben",
        reason="unclaimed at close",
        contents="wet umbrella",
        opened_on="2026-01-05",
        opened_at="19:00",
    )
    assert opened["retention_until"] == "2026-02-04"
    with pytest.raises(ConflictError) as exc:
        lockers.dispose_contents(
            store,
            ACTOR,
            opened["id"],
            disposed_by="ana",
            disposed_on="2026-02-04",
        )
    assert exc.value.code == "retention_not_expired"
    due = lockers.lockers_due(store, as_of="2026-02-10")
    assert [c["id"] for c in due["contents_retention_expired"]] == [opened["id"]]
    disposed = lockers.dispose_contents(
        store,
        ACTOR,
        opened["id"],
        disposed_by="ana",
        disposed_on="2026-02-10",
    )
    assert disposed["status"] == "disposed"
    assert domain_violations(store) == []


def test_cloakroom_tickets_and_lost_ticket_release() -> None:
    store = make_store()
    item = lockers.check_in_cloakroom(
        store,
        ACTOR,
        ticket="T-101",
        kind="buggy",
        description="blue folding buggy",
        owner_name="Sam Visitor",
        checked_on="2026-01-05",
        checked_at="10:00",
    )
    assert item["retention_until"] == "2026-02-04"
    with pytest.raises(ConflictError):
        lockers.check_in_cloakroom(
            store,
            ACTOR,
            ticket="T-101",
            kind="coat",
            description="green coat",
            checked_on="2026-01-05",
        )
    # Lost ticket: needs a distinct second staff member and a match.
    with pytest.raises(ValidationError) as exc:
        lockers.collect_cloakroom(
            store,
            ACTOR,
            "T-101",
            released_by="ana",
            collected_on="2026-01-05",
            lost_ticket=True,
            description_match="blue buggy",
            second_staff="ana",
        )
    assert exc.value.code == "two_staff_required"
    with pytest.raises(ConflictError) as exc:
        lockers.collect_cloakroom(
            store,
            ACTOR,
            "T-101",
            released_by="ana",
            collected_on="2026-01-05",
            lost_ticket=True,
            description_match="red suitcase",
            second_staff="ben",
        )
    assert exc.value.code == "description_mismatch"
    collected = lockers.collect_cloakroom(
        store,
        ACTOR,
        "T-101",
        released_by="ana",
        collected_on="2026-01-05",
        lost_ticket=True,
        description_match="blue buggy",
        second_staff="ben",
    )
    assert collected["status"] == "collected"
    # The ticket number can be reused once collected.
    lockers.check_in_cloakroom(
        store,
        ACTOR,
        ticket="T-101",
        kind="coat",
        description="green winter coat",
        checked_on="2026-01-06",
    )
    with pytest.raises(ConflictError) as exc:
        lockers.dispose_cloakroom(
            store,
            ACTOR,
            "T-101",
            disposed_by="ana",
            disposed_on="2026-01-20",
        )
    assert exc.value.code == "retention_not_expired"
    due = lockers.lockers_due(store, as_of="2026-02-10")
    assert [c["ticket"] for c in due["cloakroom_retention_expired"]] == ["T-101"]
    lockers.dispose_cloakroom(
        store, ACTOR, "T-101", disposed_by="ana", disposed_on="2026-02-10"
    )
    report = lockers.lockers_report(store, as_of="2026-02-10")
    assert report["cloakroom_collected"] == 1
    assert report["cloakroom_checked_in"] == 0
    assert domain_violations(store) == []


def test_deposit_below_bank_minimum_refused() -> None:
    store = make_store()
    seed_bank(store)
    with pytest.raises(ValidationError) as exc:
        lockers.rent_locker(
            store,
            ACTOR,
            locker_code="L-1",
            renter_name="Sam",
            rented_on="2026-01-05",
            deposit="5.00",
        )
    assert exc.value.code == "deposit_too_small"


def test_lockers_cli_round_trip() -> None:
    from reefly.cli import build_parser, dispatch

    store = make_store()
    parser = build_parser()

    def run(*argv: str) -> object:
        args = parser.parse_args(["--actor", ACTOR, *argv])
        payload, _text = dispatch(store, args)
        return payload

    run(
        "lockers",
        "bank-create",
        "MAIN",
        "--location",
        "entrance hall",
        "--deposit",
        "10.00",
        "--overdue-fee-per-hour",
        "2.00",
    )
    run("lockers", "locker-create", "L-1", "--bank", "MAIN")
    rental = run(
        "lockers",
        "rent",
        "L-1",
        "--renter",
        "Sam Visitor",
        "--rented-on",
        "2026-01-05",
        "--rented-at",
        "10:00",
    )
    assert isinstance(rental, dict) and rental["deposit_cents"] == 1000
    report = run("lockers", "report", "--as-of", "2026-01-05")
    assert isinstance(report, dict) and report["lockers_rented"] == 1
