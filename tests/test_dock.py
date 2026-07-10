"""Loading dock: door fit, segregation, inspection, overstay."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import dock
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_doors(store: Store) -> None:
    dock.create_door(
        store,
        ACTOR,
        code="DOOR-1",
        name="Cold-chain door",
        max_vehicle_length_m=12,
        cold_chain=True,
    )
    dock.create_door(
        store, ACTOR, code="DOOR-2", name="General door", max_vehicle_length_m=8
    )


def book(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "door_code": "DOOR-1",
        "supplier": "OceanFeed Ltd",
        "cargo_kind": "frozen",
        "vehicle_registration": "AB12 CDE",
        "vehicle_length_m": 10,
        "booked_on": "2026-01-05",
        "start_at": "08:00",
        "duration_minutes": 60,
    }
    kwargs.update(overrides)
    return dock.book_delivery(store, ACTOR, **kwargs)


def test_door_fit_and_cold_chain_rules() -> None:
    store = make_store()
    seed_doors(store)
    with pytest.raises(ValidationError) as exc:
        book(store, vehicle_length_m=13)
    assert exc.value.code == "vehicle_too_long"
    with pytest.raises(ValidationError) as exc:
        book(store, door_code="DOOR-2", vehicle_length_m=7)
    assert exc.value.code == "cold_chain_required"
    booking = book(store)
    assert booking["status"] == "booked"
    assert booking["inspection_required"] is True


def test_overlap_and_segregation() -> None:
    store = make_store()
    seed_doors(store)
    book(store)
    with pytest.raises(ConflictError) as exc:
        book(store, start_at="08:30", supplier="Other")
    assert exc.value.code == "door_overlap"
    # Chemicals on the other door still break segregation.
    with pytest.raises(ConflictError) as exc:
        book(
            store,
            door_code="DOOR-2",
            cargo_kind="chemicals",
            vehicle_length_m=6,
            start_at="08:30",
            seal_number="SEAL-9",
        )
    assert exc.value.code == "cargo_segregation"
    chemicals = book(
        store,
        door_code="DOOR-2",
        cargo_kind="chemicals",
        vehicle_length_m=6,
        start_at="09:00",
        seal_number="SEAL-9",
    )
    assert chemicals["cargo_kind"] == "chemicals"
    with pytest.raises(ValidationError) as exc:
        book(
            store,
            door_code="DOOR-2",
            cargo_kind="live-animals",
            vehicle_length_m=6,
            start_at="11:00",
        )
    assert exc.value.code == "seal_required"


def test_arrival_seal_and_inspection_flow() -> None:
    store = make_store()
    seed_doors(store)
    booking = book(
        store, cargo_kind="live-animals", seal_number="SEAL-1", start_at="10:00"
    )
    with pytest.raises(ValidationError) as exc:
        dock.arrive(
            store, ACTOR, int(booking["id"]), arrived_at="10:05", seal_number="X"
        )
    assert exc.value.code == "seal_mismatch"
    arrived = dock.arrive(
        store, ACTOR, int(booking["id"]), arrived_at="10:05", seal_number="SEAL-1"
    )
    assert arrived["late_minutes"] == 5
    with pytest.raises(ConflictError) as exc:
        dock.complete(store, ACTOR, int(booking["id"]), departed_at="11:00")
    assert exc.value.code == "inspection_missing"
    with pytest.raises(ValidationError) as exc:
        dock.inspect(
            store,
            ACTOR,
            int(booking["id"]),
            inspector="ana",
            quantity_expected=40,
            quantity_received=40,
        )
    assert exc.value.code == "temp_required"
    inspection = dock.inspect(
        store,
        ACTOR,
        int(booking["id"]),
        inspector="ana",
        quantity_expected=40,
        quantity_received=38,
        quantity_damaged=1,
        temp_c=20.0,
    )
    assert inspection["verdict"] == "pass"
    assert inspection["quantity_accepted"] == 38
    dock.start_unloading(store, ACTOR, int(booking["id"]), started_at="10:10")
    completed = dock.complete(store, ACTOR, int(booking["id"]), departed_at="11:20")
    assert completed["overstay_minutes"] == 20
    assert completed["dwell_minutes"] == 75


def test_failed_temperature_forces_rejection() -> None:
    store = make_store()
    seed_doors(store)
    booking = book(store)
    dock.arrive(store, ACTOR, int(booking["id"]), arrived_at="08:00")
    assert dock.temperature_verdict("frozen", -12.0) == "fail"
    assert dock.temperature_verdict("frozen", -20.0) == "pass"
    assert dock.temperature_verdict("general", 30.0) is None
    with pytest.raises(ValidationError) as exc:
        dock.inspect(
            store,
            ACTOR,
            int(booking["id"]),
            inspector="ana",
            quantity_expected=100,
            quantity_received=100,
            temp_c=-12.0,
        )
    assert exc.value.code == "temp_failed_accepted"
    inspection = dock.inspect(
        store,
        ACTOR,
        int(booking["id"]),
        inspector="ana",
        quantity_expected=100,
        quantity_received=100,
        quantity_rejected=100,
        temp_c=-12.0,
    )
    assert inspection["verdict"] == "fail"
    assert inspection["quantity_accepted"] == 0
    dock.complete(store, ACTOR, int(booking["id"]), departed_at="08:45")
    report = dock.dock_report(store, as_of="2026-01-05")
    assert report["temperature_failures_by_supplier"] == {"OceanFeed Ltd": 1}
    assert report["rejection_percent"] == 100.0


def test_no_show_cancel_and_due() -> None:
    store = make_store()
    seed_doors(store)
    missing = book(store, start_at="08:00")
    later = book(
        store,
        door_code="DOOR-2",
        cargo_kind="general",
        vehicle_length_m=6,
        start_at="12:00",
    )
    due = dock.dock_due(store, as_of="2026-01-05", at="09:00")
    assert [b["id"] for b in due["late_or_missing"]] == [missing["id"]]
    with pytest.raises(ValidationError) as exc:
        dock.mark_no_show(store, ACTOR, int(missing["id"]), as_of="2026-01-05")
    assert exc.value.code == "date_order"
    no_show = dock.mark_no_show(store, ACTOR, int(missing["id"]), as_of="2026-01-06")
    assert no_show["status"] == "no-show"
    cancelled = dock.cancel_booking(
        store, ACTOR, int(later["id"]), reason="supplier van broke down"
    )
    assert cancelled["status"] == "cancelled"
    # The cancelled slot can be rebooked.
    rebooked = book(
        store,
        door_code="DOOR-2",
        cargo_kind="general",
        vehicle_length_m=6,
        start_at="12:00",
    )
    assert rebooked["status"] == "booked"


def test_door_status_guard_and_report() -> None:
    store = make_store()
    seed_doors(store)
    booking = book(store, door_code="DOOR-2", cargo_kind="general", vehicle_length_m=6)
    dock.arrive(store, ACTOR, int(booking["id"]), arrived_at="08:10")
    with pytest.raises(ConflictError) as exc:
        dock.set_door_status(store, ACTOR, "DOOR-2", status="maintenance")
    assert exc.value.code == "door_occupied"
    # General cargo needs no inspection to complete.
    dock.complete(store, ACTOR, int(booking["id"]), departed_at="08:50")
    door = dock.set_door_status(store, ACTOR, "DOOR-2", status="maintenance")
    assert door["status"] == "maintenance"
    report = dock.dock_report(store, as_of="2026-01-05")
    assert report["completed"] == 1
    assert report["on_time_percent"] == 100.0
    assert report["median_dwell_minutes"] == 40.0
    assert report["bookings_by_cargo"]["general"] == 1
    assert domain_violations(store) == []
