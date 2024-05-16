"""Experiences: eligibility, waivers, supervision, waitlist, refunds."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_tank

from reefly import events, experiences, keepers, ops
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_people(store) -> None:  # type: ignore[no-untyped-def]
    keepers.create_keeper(
        store,
        ACTOR,
        code="ANA",
        name="Ana",
        role="senior-keeper",
        dive_cert_level="divemaster",
        dive_cert_expires_on="2027-01-01",
    )
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.create_keeper(
        store,
        ACTOR,
        code="BEN",
        name="Ben",
        role="diver",
        dive_cert_level="rescue",
        dive_cert_expires_on="2026-06-01",
    )


def seed_experience(store, code: str = "PENGUIN", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "name": "Penguin Encounter",
        "kind": "animal-encounter",
        "capacity": 4,
        "price": "50.00",
        "duration_minutes": 45,
        "min_age": 6,
        "guests_per_keeper": 2,
        "on": "2026-01-05",
    }
    kwargs.update(overrides)
    return experiences.create_experience(store, ACTOR, **kwargs)


def seed_session(store, code: str = "SES-1", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "session_date": "2026-02-01",
        "start_time": "10:00",
        "exhibit_code": "REEF",
        "on": "2026-01-05",
    }
    kwargs.update(overrides)
    return experiences.schedule_session(store, ACTOR, "PENGUIN", **kwargs)


def seed_live(store) -> dict:  # type: ignore[no-untyped-def]
    seed_exhibit(store)
    seed_people(store)
    seed_experience(store)
    return seed_session(store)


def book(store, code: str, party: int = 2, **overrides: object) -> dict:  # type: ignore[no-untyped-def]
    kwargs: dict = {
        "code": code,
        "guest_name": f"Guest {code}",
        "party_size": party,
        "youngest_age": 10,
        "on": "2026-01-10",
    }
    kwargs.update(overrides)
    return experiences.book_session(store, ACTOR, "SES-1", **kwargs)


def test_refund_tiers_and_supervision_math() -> None:
    assert experiences.refund_percent(30) == 100
    assert experiences.refund_percent(7) == 100
    assert experiences.refund_percent(6) == 50
    assert experiences.refund_percent(3) == 50
    assert experiences.refund_percent(2) == 25
    assert experiences.refund_percent(1) == 25
    assert experiences.refund_percent(0) == 0
    assert experiences.refund_percent(-1) == 0
    assert experiences.required_keepers(0, 8) == 0
    assert experiences.required_keepers(8, 8) == 1
    assert experiences.required_keepers(9, 8) == 2


def test_catalogue_rules() -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        seed_experience(store, "SHARK", kind="shark-dive", requirement="swim")
    assert exc.value.code == "requirement_too_weak"
    with pytest.raises(ValidationError):
        seed_experience(store, "SNORK", kind="snorkel", requirement="none")
    with pytest.raises(ValidationError):
        seed_experience(store, price="0")
    created = seed_experience(store)
    assert created["status"] == "active"
    assert created["price_cents"] == 5000
    with pytest.raises(ConflictError):
        seed_experience(store)
    with pytest.raises(NotFoundError):
        experiences.get_experience(store, "NOPE")
    assert [e["code"] for e in experiences.list_experiences(store)] == ["PENGUIN"]
    assert experiences.list_experiences(store, kind="snorkel") == []


def test_session_scheduling_rules() -> None:
    store = make_store()
    seed_exhibit(store)
    seed_tank(store)
    seed_people(store)
    seed_experience(store)
    seed_experience(
        store,
        "SHARK",
        name="Shark Dive",
        kind="shark-dive",
        requirement="diving-cert",
        min_age=16,
    )
    with pytest.raises(ValidationError) as exc:
        experiences.schedule_session(
            store,
            ACTOR,
            "SHARK",
            code="SH-1",
            session_date="2026-02-01",
            start_time="10:00",
            exhibit_code="REEF",
            on="2026-01-05",
        )
    assert exc.value.code == "tank_required"
    dive = experiences.schedule_session(
        store,
        ACTOR,
        "SHARK",
        code="SH-1",
        session_date="2026-02-01",
        start_time="10:00",
        tank_code="REEF-1",
        on="2026-01-05",
    )
    assert dive["exhibit_code"] == "REEF"
    # Overlapping session in the same exhibit clashes.
    with pytest.raises(ConflictError) as exc:
        seed_session(store, "SES-2", start_time="10:30")
    assert exc.value.code == "session_clash"
    # A public event in the exhibit blocks the slot too.
    events.create_event(
        store,
        ACTOR,
        code="TALK-1",
        title="Reef talk",
        kind="talk",
        event_date="2026-02-02",
        start_time="10:00",
        duration_minutes=60,
        capacity=50,
        exhibit_code="REEF",
    )
    with pytest.raises(ConflictError):
        seed_session(store, "SES-3", session_date="2026-02-02", start_time="10:30")
    ok = seed_session(store, "SES-3", session_date="2026-02-02", start_time="11:00")
    assert ok["ends_at"] == "11:45"
    with pytest.raises(ValidationError):
        seed_session(store, "SES-4", session_date="2026-01-01")
    with pytest.raises(ConflictError):
        experiences.retire_experience(store, ACTOR, "PENGUIN", on="2026-01-06")
    assert ops.domain_violations(store) == []


def test_booking_eligibility_and_confirmation() -> None:
    store = make_store()
    seed_live(store)
    with pytest.raises(ConflictError) as exc:
        book(store, "BK-AGE", youngest_age=5)
    assert exc.value.code == "ineligible_age"
    with pytest.raises(ConflictError) as exc:
        book(store, "BK-BIG", party=5)
    assert exc.value.code == "party_too_large"
    booking = book(store, "BK-1", paid="40.00")
    assert booking["status"] == "reserved"
    assert booking["total_cents"] == 10000
    assert booking["balance_cents"] == 6000
    with pytest.raises(ConflictError) as exc:
        experiences.confirm_booking(store, ACTOR, "BK-1")
    assert exc.value.code == "waiver_required"
    experiences.sign_waiver(store, ACTOR, "BK-1", on="2026-01-11")
    with pytest.raises(ConflictError):
        experiences.sign_waiver(store, ACTOR, "BK-1", on="2026-01-11")
    with pytest.raises(ConflictError) as exc:
        experiences.confirm_booking(store, ACTOR, "BK-1")
    assert exc.value.code == "payment_incomplete"
    with pytest.raises(ValidationError):
        experiences.pay_booking(store, ACTOR, "BK-1", amount="61.00")
    experiences.pay_booking(store, ACTOR, "BK-1", amount="60.00")
    # Two guests at two per keeper need a keeper before confirming.
    with pytest.raises(ConflictError) as exc:
        experiences.confirm_booking(store, ACTOR, "BK-1")
    assert exc.value.code == "supervision_ratio"
    experiences.assign_keeper(store, ACTOR, "SES-1", "ANA", lead=True)
    with pytest.raises(ConflictError) as exc:
        experiences.assign_keeper(store, ACTOR, "SES-1", "EVE", lead=True)
    assert exc.value.code == "lead_exists"
    confirmed = experiences.confirm_booking(store, ACTOR, "BK-1")
    assert confirmed["status"] == "confirmed"
    with pytest.raises(ConflictError):
        experiences.confirm_booking(store, ACTOR, "BK-1")
    # The only keeper cannot leave confirmed guests unsupervised.
    with pytest.raises(ConflictError) as exc:
        experiences.unassign_keeper(store, ACTOR, "SES-1", "ANA")
    assert exc.value.code == "supervision_ratio"
    assert ops.domain_violations(store) == []


def test_requirement_attestation_and_dive_supervision() -> None:
    store = make_store()
    seed_exhibit(store)
    seed_tank(store)
    seed_people(store)
    seed_experience(
        store,
        "SHARK",
        name="Shark Dive",
        kind="shark-dive",
        requirement="diving-cert",
        min_age=16,
        capacity=2,
        guests_per_keeper=2,
    )
    experiences.schedule_session(
        store,
        ACTOR,
        "SHARK",
        code="SH-1",
        session_date="2026-07-01",
        start_time="09:00",
        tank_code="REEF-1",
        on="2026-01-05",
    )
    with pytest.raises(ConflictError) as exc:
        experiences.book_session(
            store,
            ACTOR,
            "SH-1",
            code="BK-DIVE",
            guest_name="Diver",
            party_size=1,
            youngest_age=30,
            on="2026-01-10",
        )
    assert exc.value.code == "ineligible_requirement"
    # EVE has no dive cert; BEN's expires before the session.
    for keeper in ("EVE", "BEN"):
        with pytest.raises(ConflictError) as exc:
            experiences.assign_keeper(store, ACTOR, "SH-1", keeper)
        assert exc.value.code == "no_dive_cert"
    session = experiences.assign_keeper(store, ACTOR, "SH-1", "ANA", lead=True)
    assert session["keepers_assigned"] == 1


def test_waitlist_promotion_and_refund_tiers() -> None:
    store = make_store()
    seed_live(store)
    experiences.assign_keeper(store, ACTOR, "SES-1", "ANA", lead=True)
    experiences.assign_keeper(store, ACTOR, "SES-1", "EVE")
    book(store, "BK-1")
    book(store, "BK-2")
    waiting = book(store, "BK-3", party=3)
    assert waiting["status"] == "waitlisted"
    assert waiting["waitlist_position"] == 1
    small = book(store, "BK-4", party=1)
    assert small["waitlist_position"] == 2
    for code in ("BK-1", "BK-2"):
        experiences.sign_waiver(store, ACTOR, code, on="2026-01-11")
        experiences.confirm_booking(store, ACTOR, code)
    # Cancel five days out: 50% refund, freed 2 seats promote the
    # party of 1 past the party of 3 that cannot fit.
    cancelled = experiences.cancel_booking(store, ACTOR, "BK-1", on="2026-01-27")
    assert cancelled["refund_percent"] == 50
    assert cancelled["refund_cents"] == 5000
    assert cancelled["promoted"] == ["BK-4"]
    assert experiences.get_booking(store, "BK-4")["status"] == "reserved"
    assert experiences.get_booking(store, "BK-3")["status"] == "waitlisted"
    # Reserved (never confirmed) cancellation refunds in full.
    cancelled = experiences.cancel_booking(store, ACTOR, "BK-4", on="2026-01-28")
    assert cancelled["refund_percent"] == 100
    assert ops.domain_violations(store) == []


def test_session_cancellation_refunds_everyone() -> None:
    store = make_store()
    seed_live(store)
    experiences.assign_keeper(store, ACTOR, "SES-1", "ANA", lead=True)
    book(store, "BK-1")
    experiences.sign_waiver(store, ACTOR, "BK-1", on="2026-01-11")
    experiences.confirm_booking(store, ACTOR, "BK-1")
    book(store, "BK-2", party=3)  # waitlisted, still paid
    result = experiences.cancel_session(
        store,
        ACTOR,
        "SES-1",
        kind="animal-welfare",
        reason="penguin moulting",
        on="2026-01-31",
    )
    assert result["status"] == "cancelled"
    assert result["bookings_refunded"] == 2
    assert result["refunded_cents"] == 10000 + 15000
    for code in ("BK-1", "BK-2"):
        booking = experiences.get_booking(store, code)
        assert booking["status"] == "cancelled"
        assert booking["refund_cents"] == booking["paid_cents"]
    with pytest.raises(ConflictError):
        book(store, "BK-3", party=1)
    assert ops.domain_violations(store) == []


def test_completion_no_show_and_report() -> None:
    store = make_store()
    seed_live(store)
    experiences.assign_keeper(store, ACTOR, "SES-1", "ANA", lead=True)
    experiences.assign_keeper(store, ACTOR, "SES-1", "EVE")
    book(store, "BK-1")
    book(store, "BK-2")
    book(store, "BK-3", party=1)  # waitlisted
    for code in ("BK-1", "BK-2"):
        experiences.sign_waiver(store, ACTOR, code, on="2026-01-11")
        experiences.confirm_booking(store, ACTOR, code)
    with pytest.raises(ValidationError):
        experiences.mark_no_show(store, ACTOR, "BK-2", on="2026-01-31")
    with pytest.raises(ValidationError):
        experiences.complete_session(store, ACTOR, "SES-1", on="2026-01-31")
    experiences.mark_no_show(store, ACTOR, "BK-2", on="2026-02-01")
    result = experiences.complete_session(store, ACTOR, "SES-1", on="2026-02-01")
    assert result["attended_bookings"] == 1
    assert result["expired_bookings"] == 1
    assert experiences.get_booking(store, "BK-1")["status"] == "attended"
    expired = experiences.get_booking(store, "BK-3")
    assert expired["refund_cents"] == expired["paid_cents"] == 5000
    report = experiences.experience_report(store, as_of="2026-02-02")
    assert report["guests_attended"] == 2
    assert report["guests_no_show"] == 2
    assert report["no_show_percent"] == 50.0
    assert report["gross_cents"] == 25000
    assert report["refunded_cents"] == 5000
    assert report["net_cents"] == 20000
    assert report["by_kind"][0]["kind"] == "animal-encounter"
    # Retiring works once no scheduled sessions remain.
    retired = experiences.retire_experience(store, ACTOR, "PENGUIN", on="2026-02-02")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        seed_session(store, "SES-9", session_date="2026-03-01", on="2026-02-02")
    assert ops.domain_violations(store) == []


def test_due_list() -> None:
    store = make_store()
    seed_live(store)
    book(store, "BK-1", paid="10.00")
    due = experiences.due_experiences(store, as_of="2026-01-30")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("SES-1", "supervision") in kinds
    assert ("BK-1", "confirmation") in kinds
    assert experiences.due_experiences(store, as_of="2026-01-01") == []


def test_import_validate_invariants() -> None:
    store = make_store()
    seed_live(store)
    book(store, "BK-1")
    payload = ops.export_data(store)
    other = make_store()
    result = ops.import_data(other, ACTOR, payload)
    assert result["domain_violations"] == []
    # Corrupt a copy: confirm without a waiver behind the rules.
    store.conn.execute(
        "UPDATE experience_bookings SET status = 'confirmed' WHERE code = 'BK-1'"
    )
    violations = ops.domain_violations(store)
    assert any("waiver" in v for v in violations)


def test_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["exhibit", "create", "REEF", "--name", "Reef"]) == 0
    assert (
        main(
            base
            + [
                "experience",
                "create",
                "PENGUIN",
                "--name",
                "Penguin Encounter",
                "--kind",
                "animal-encounter",
                "--capacity",
                "4",
                "--price",
                "50.00",
                "--min-age",
                "6",
                "--guests-per-keeper",
                "2",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "experience",
                "session",
                "PENGUIN",
                "--session",
                "SES-1",
                "--date",
                "2099-02-01",
                "--start-time",
                "10:00",
                "--exhibit",
                "REEF",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "experience",
                "book",
                "SES-1",
                "--booking",
                "BK-1",
                "--guest-name",
                "Sam",
                "--party-size",
                "2",
                "--youngest-age",
                "10",
            ]
        )
        == 0
    )
    assert main(base + ["experience", "waiver", "BK-1"]) == 0
    assert main(base + ["keeper", "create", "ANA", "--name", "Ana"]) == 0
    assert main(base + ["experience", "assign-keeper", "SES-1", "--keeper", "ANA"]) == 0
    assert main(base + ["experience", "confirm", "BK-1"]) == 0
    assert main(base + ["--json", "experience", "report"]) == 0
    assert main(base + ["experience", "due"]) == 0
    assert main(base + ["experience", "list"]) == 0
    assert main(base + ["experience", "sessions"]) == 0
    assert main(base + ["experience", "bookings"]) == 0
    out = capsys.readouterr().out
    assert "animal-encounter" in out
    # Unknown booking is a negative answer (exit 1).
    assert main(base + ["experience", "booking-show", "BK-404"]) == 1
