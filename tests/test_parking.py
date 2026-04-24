"""Parking: bay rules, overstay arithmetic, EV charging, permits."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import parking
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_carpark(store: Store) -> None:
    parking.create_zone(
        store,
        ACTOR,
        code="MAIN",
        name="Main car park",
        kind="main",
        max_stay_minutes=240,
        overstay_charge_per_hour="5.00",
        ev_price_per_kwh="0.50",
    )
    parking.create_bay(store, ACTOR, code="A-1", zone_code="MAIN")
    parking.create_bay(store, ACTOR, code="A-2", zone_code="MAIN", kind="accessible")
    parking.create_bay(
        store, ACTOR, code="EV-1", zone_code="MAIN", kind="ev", charger_kw=22
    )
    parking.create_bay(store, ACTOR, code="C-1", zone_code="MAIN", kind="coach")
    parking.create_bay(store, ACTOR, code="S-1", zone_code="MAIN", kind="staff")


def test_bay_and_zone_creation_rules() -> None:
    store = make_store()
    seed_carpark(store)
    with pytest.raises(ValidationError) as exc:
        parking.create_bay(store, ACTOR, code="EV-2", zone_code="MAIN", kind="ev")
    assert exc.value.code == "charger_required"
    with pytest.raises(ValidationError):
        parking.create_bay(store, ACTOR, code="A-9", zone_code="MAIN", charger_kw=7)
    zone = parking.get_zone(store, "MAIN")
    assert zone["bays_total"] == 5
    assert zone["occupancy_percent"] == 0.0


def test_accessible_and_coach_bay_rules() -> None:
    store = make_store()
    seed_carpark(store)
    with pytest.raises(ConflictError) as exc:
        parking.park(
            store,
            ACTOR,
            bay_code="A-2",
            registration="ABC123",
            parked_on="2026-01-05",
            parked_at="09:00",
        )
    assert exc.value.code == "badge_required"
    session = parking.park(
        store,
        ACTOR,
        bay_code="A-2",
        registration="ABC123",
        parked_on="2026-01-05",
        parked_at="09:00",
        blue_badge=True,
    )
    # Badge holders get two extra hours on the visitor clock.
    assert session["allowed_minutes"] == 360
    with pytest.raises(ConflictError) as exc:
        parking.park(
            store,
            ACTOR,
            bay_code="A-1",
            registration="XYZ9",
            parked_on="2026-01-05",
            vehicle_kind="coach",
        )
    assert exc.value.code == "coach_needs_coach_bay"
    with pytest.raises(ConflictError) as exc:
        parking.park(
            store,
            ACTOR,
            bay_code="C-1",
            registration="XYZ9",
            parked_on="2026-01-05",
        )
    assert exc.value.code == "coach_bay_only"
    coach = parking.park(
        store,
        ACTOR,
        bay_code="C-1",
        registration="COACH1",
        parked_on="2026-01-05",
        vehicle_kind="coach",
    )
    assert coach["status"] == "parked"
    # One vehicle, one bay; one bay, one vehicle.
    with pytest.raises(ConflictError):
        parking.park(
            store,
            ACTOR,
            bay_code="A-1",
            registration="ABC123",
            parked_on="2026-01-05",
        )
    with pytest.raises(ConflictError):
        parking.park(
            store,
            ACTOR,
            bay_code="A-2",
            registration="OTHER1",
            parked_on="2026-01-05",
            blue_badge=True,
        )
    assert domain_violations(store) == []


def test_overstay_arithmetic_and_charge() -> None:
    store = make_store()
    seed_carpark(store)
    assert parking.overstay_charge_cents(0, 500) == 0
    assert parking.overstay_charge_cents(1, 500) == 500
    assert parking.overstay_charge_cents(61, 500) == 1000
    session = parking.park(
        store,
        ACTOR,
        bay_code="A-1",
        registration="ABC123",
        parked_on="2026-01-05",
        parked_at="09:00",
    )
    assert session["allowed_minutes"] == 240
    due = parking.parking_due(store, as_of="2026-01-05", at="14:30")
    assert [s["id"] for s in due["overstaying"]] == [session["id"]]
    assert due["overstaying"][0]["overstay_minutes_now"] == 90
    departed = parking.depart(
        store,
        ACTOR,
        session["id"],
        departed_on="2026-01-05",
        departed_at="14:30",
    )
    assert departed["stayed_minutes"] == 330
    assert departed["overstay_minutes"] == 90
    assert departed["charge_cents"] == 1000
    report = parking.parking_report(store, as_of="2026-01-05")
    assert report["sessions_overstayed"] == 1
    assert report["overstay_charge_cents_total"] == 1000
    assert domain_violations(store) == []


def test_staff_bay_needs_valid_permit() -> None:
    store = make_store()
    seed_carpark(store)
    with pytest.raises(ConflictError) as exc:
        parking.park(
            store,
            ACTOR,
            bay_code="S-1",
            registration="STAFF1",
            parked_on="2026-01-05",
        )
    assert exc.value.code == "staff_permit_required"
    permit = parking.create_permit(
        store,
        ACTOR,
        code="P-1",
        holder="Ana Keeper",
        kind="staff",
        registration="STAFF1",
        issued_on="2026-01-01",
        expires_on="2026-12-31",
    )
    assert permit["code"] == "P-1"
    assert parking.get_permit(store, "P-1", as_of="2026-06-01")["valid"] is True
    assert parking.get_permit(store, "P-1", as_of="2027-06-01")["valid"] is False
    session = parking.park(
        store,
        ACTOR,
        bay_code="S-1",
        registration="STAFF1",
        parked_on="2026-01-05",
        parked_at="08:00",
    )
    assert session["permit_code"] == "P-1"
    assert session["allowed_minutes"] == 720
    parking.depart(
        store,
        ACTOR,
        session["id"],
        departed_on="2026-01-05",
        departed_at="17:00",
    )
    # An expired permit authorises nothing.
    with pytest.raises(ConflictError):
        parking.park(
            store,
            ACTOR,
            bay_code="S-1",
            registration="STAFF1",
            parked_on="2027-01-05",
        )
    due = parking.parking_due(store, as_of="2026-12-15")
    assert [p["code"] for p in due["permits_expiring_soon"]] == ["P-1"]
    due = parking.parking_due(store, as_of="2027-01-05")
    assert [p["code"] for p in due["permits_expired"]] == ["P-1"]
    with pytest.raises(ConflictError) as exc:
        parking.create_permit(
            store,
            ACTOR,
            code="P-2",
            holder="Ana Keeper",
            kind="annual",
            registration="STAFF1",
            issued_on="2026-06-01",
            expires_on="2027-05-31",
            fee="120.00",
        )
    assert exc.value.code == "permit_overlap"
    parking.revoke_permit(store, ACTOR, "P-1", reason="left employment")
    with pytest.raises(ConflictError):
        parking.park(
            store,
            ACTOR,
            bay_code="S-1",
            registration="STAFF1",
            parked_on="2026-06-01",
        )
    assert domain_violations(store) == []


def test_ev_charging_tied_to_bay_and_metered() -> None:
    store = make_store()
    seed_carpark(store)
    plain = parking.park(
        store,
        ACTOR,
        bay_code="A-1",
        registration="PETROL1",
        parked_on="2026-01-05",
        parked_at="09:00",
    )
    with pytest.raises(ConflictError) as exc:
        parking.start_charging(store, ACTOR, session_id=plain["id"])
    assert exc.value.code == "not_ev_bay"
    session = parking.park(
        store,
        ACTOR,
        bay_code="EV-1",
        registration="EV123",
        parked_on="2026-01-05",
        parked_at="09:00",
    )
    charging = parking.start_charging(
        store,
        ACTOR,
        session_id=session["id"],
        started_on="2026-01-05",
        started_at="09:05",
    )
    # The car cannot depart mid-charge.
    with pytest.raises(ConflictError) as exc:
        parking.depart(
            store,
            ACTOR,
            session["id"],
            departed_on="2026-01-05",
            departed_at="12:00",
        )
    assert exc.value.code == "still_charging"
    # 22 kW for 55 minutes cannot deliver 30 kWh.
    with pytest.raises(ValidationError) as exc:
        parking.finish_charging(
            store,
            ACTOR,
            charging["id"],
            kwh=30,
            finished_on="2026-01-05",
            finished_at="10:00",
        )
    assert exc.value.code == "energy_exceeds_charger"
    finished = parking.finish_charging(
        store,
        ACTOR,
        charging["id"],
        kwh=20,
        finished_on="2026-01-05",
        finished_at="10:05",
    )
    assert finished["cost_cents"] == 1000
    parking.depart(
        store,
        ACTOR,
        session["id"],
        departed_on="2026-01-05",
        departed_at="12:00",
    )
    report = parking.parking_report(store, as_of="2026-01-05")
    assert report["ev_kwh_total"] == 20.0
    assert report["ev_cost_cents_total"] == 1000
    assert domain_violations(store) == []


def test_coach_bookings_against_daily_capacity() -> None:
    store = make_store()
    seed_carpark(store)
    assert parking.coach_capacity(store) == 1
    booking = parking.create_coach_booking(
        store,
        ACTOR,
        code="CB-1",
        operator="Seaside Tours",
        visit_on="2026-01-06",
        passengers=40,
    )
    assert booking["status"] == "booked"
    with pytest.raises(ConflictError) as exc:
        parking.create_coach_booking(
            store,
            ACTOR,
            code="CB-2",
            operator="Other Tours",
            visit_on="2026-01-06",
        )
    assert exc.value.code == "coach_capacity_full"
    # Another day is fine.
    parking.create_coach_booking(
        store,
        ACTOR,
        code="CB-3",
        operator="Other Tours",
        visit_on="2026-01-07",
    )
    with pytest.raises(ConflictError) as exc:
        parking.set_coach_booking_status(store, ACTOR, "CB-1", status="departed")
    assert exc.value.code == "booking_transition"
    session = parking.park(
        store,
        ACTOR,
        bay_code="C-1",
        registration="COACH1",
        parked_on="2026-01-06",
        parked_at="10:00",
        vehicle_kind="coach",
    )
    arrived = parking.set_coach_booking_status(
        store, ACTOR, "CB-1", status="arrived", session_id=session["id"]
    )
    assert arrived["session_id"] == session["id"]
    parking.set_coach_booking_status(store, ACTOR, "CB-3", status="no-show")
    due = parking.parking_due(store, as_of="2026-01-06")
    assert [b["code"] for b in due["coach_bookings_today"]] == ["CB-1"]
    assert domain_violations(store) == []


def test_accessible_misuse_incidents_escalate() -> None:
    store = make_store()
    seed_carpark(store)
    with pytest.raises(ValidationError) as exc:
        parking.record_incident(
            store,
            ACTOR,
            bay_code="A-1",
            kind="accessible-misuse",
            registration="ABC123",
            observed_on="2026-01-05",
        )
    assert exc.value.code == "incident_bay_mismatch"
    first = parking.record_incident(
        store,
        ACTOR,
        bay_code="A-2",
        kind="accessible-misuse",
        registration="ABC123",
        observed_on="2026-01-05",
        observed_by="ana",
    )
    assert first["repeat_count"] == 1
    second = parking.record_incident(
        store,
        ACTOR,
        bay_code="A-2",
        kind="accessible-misuse",
        registration="ABC123",
        observed_on="2026-01-12",
        observed_by="ana",
    )
    assert second["repeat_count"] == 2
    resolved = parking.resolve_incident(
        store,
        ACTOR,
        first["id"],
        resolution="warning letter sent",
        resolved_on="2026-01-06",
    )
    assert resolved["status"] == "resolved"
    report = parking.parking_report(store, as_of="2026-01-12")
    assert report["incidents_open"] == 1
    assert report["incidents_total"] == 2
    assert domain_violations(store) == []


def test_zone_closes_only_empty() -> None:
    store = make_store()
    seed_carpark(store)
    session = parking.park(
        store,
        ACTOR,
        bay_code="A-1",
        registration="ABC123",
        parked_on="2026-01-05",
    )
    with pytest.raises(ConflictError) as exc:
        parking.set_zone_status(store, ACTOR, "MAIN", status="closed")
    assert exc.value.code == "zone_occupied"
    parking.depart(
        store,
        ACTOR,
        session["id"],
        departed_on="2026-01-05",
        departed_at="12:00",
    )
    parking.set_zone_status(store, ACTOR, "MAIN", status="closed")
    with pytest.raises(ConflictError) as exc:
        parking.park(
            store,
            ACTOR,
            bay_code="A-1",
            registration="XYZ9",
            parked_on="2026-01-06",
        )
    assert exc.value.code == "zone_closed"


def test_parking_cli_round_trip() -> None:
    from reefly.cli import build_parser, dispatch

    store = make_store()
    parser = build_parser()

    def run(*argv: str) -> object:
        args = parser.parse_args(["--actor", ACTOR, *argv])
        payload, _text = dispatch(store, args)
        return payload

    run(
        "parking",
        "zone-create",
        "MAIN",
        "--name",
        "Main car park",
        "--max-stay-minutes",
        "240",
        "--overstay-charge-per-hour",
        "5.00",
    )
    run("parking", "bay-create", "A-1", "--zone", "MAIN")
    session = run(
        "parking",
        "park",
        "A-1",
        "--registration",
        "ABC123",
        "--parked-on",
        "2026-01-05",
        "--parked-at",
        "09:00",
    )
    assert isinstance(session, dict) and session["allowed_minutes"] == 240
    report = run("parking", "report", "--as-of", "2026-01-05")
    assert isinstance(report, dict) and report["bays_occupied"] == 1
