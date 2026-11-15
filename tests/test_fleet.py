"""Fleet: authorisation, trips, checks, servicing and costs."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import fleet
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_vehicle(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "VAN-1",
        "kind": "van",
        "registration": "ABC-123",
        "capacity_kg": 800,
        "seats": 3,
        "meter_value": 50_000,
        "expected_consumption_per_100": 9.0,
        "insurance_expires_on": "2024-01-01",
        "inspection_expires_on": "2023-12-01",
        "acquired_on": "2022-06-01",
        "last_service_on": "2023-01-01",
    }
    kwargs.update(overrides)
    return fleet.create_vehicle(store, ACTOR, **kwargs)


def make_driver(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "ANA",
        "name": "Ana Keeper",
        "licence_categories": "B,BE",
        "licence_expires_on": "2028-01-01",
    }
    kwargs.update(overrides)
    return fleet.create_driver(store, ACTOR, **kwargs)


def test_consumption_math() -> None:
    assert fleet.consumption_per_100(200, 18) == pytest.approx(9.0)
    assert fleet.consumption_per_100(0, 18) is None


def test_create_requires_insurance_and_unique_codes() -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        make_vehicle(store, insurance_expires_on=None)
    assert exc.value.code == "insurance_required"
    vehicle = make_vehicle(store)
    assert vehicle["meter_unit"] == "km"
    assert vehicle["required_licence"] == "B"
    with pytest.raises(ConflictError):
        make_vehicle(store)
    boat = make_vehicle(
        store,
        code="BOAT-1",
        kind="boat",
        seats=8,
        capacity_kg=500,
        meter_value=1_200,
    )
    assert boat["meter_unit"] == "hours"
    assert boat["required_licence"] == "PB"
    with pytest.raises(ValidationError):
        make_driver(store, licence_categories="X")
    driver = make_driver(store)
    assert driver["categories"] == ["B", "BE"]


def test_trip_authorisation_gates() -> None:
    store = make_store()
    make_vehicle(store)
    make_driver(store, licence_categories="FL")
    with pytest.raises(ValidationError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="ANA",
            purpose="feed-run",
            departed_on="2023-02-01",
        )
    assert exc.value.code == "licence_category_missing"
    make_driver(
        store,
        code="BEN",
        name="Ben",
        licence_categories="B",
        licence_expires_on="2023-01-01",
    )
    with pytest.raises(ValidationError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="BEN",
            purpose="feed-run",
            departed_on="2023-02-01",
        )
    assert exc.value.code == "licence_expired"
    make_driver(store, code="CY", name="Cy", licence_categories="B")
    with pytest.raises(ValidationError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="CY",
            purpose="feed-run",
            departed_on="2023-02-01",
            load_kg=900,
        )
    assert exc.value.code == "load_over_capacity"
    with pytest.raises(ValidationError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="CY",
            purpose="visitor-shuttle",
            departed_on="2023-02-01",
            passengers=4,
        )
    assert exc.value.code == "passengers_over_seats"
    with pytest.raises(ValidationError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="CY",
            purpose="feed-run",
            departed_on="2024-02-01",
        )
    assert exc.value.code == "insurance_expired"


def test_trip_lifecycle_and_consumption_flag() -> None:
    store = make_store()
    make_vehicle(store)
    make_driver(store)
    trip = fleet.start_trip(
        store,
        ACTOR,
        vehicle_code="VAN-1",
        driver_code="ANA",
        purpose="animal-collection",
        departed_on="2023-02-01",
        load_kg=200,
        destination="partner aquarium",
    )
    assert trip["status"] == "out"
    assert trip["start_meter"] == 50_000
    with pytest.raises(ConflictError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="ANA",
            purpose="general",
            departed_on="2023-02-01",
        )
    assert exc.value.code in ("vehicle_out", "driver_out")
    with pytest.raises(ValidationError) as exc:
        fleet.return_trip(
            store,
            ACTOR,
            trip["id"],
            end_meter=49_900,
            returned_on="2023-02-01",
        )
    assert exc.value.code == "meter_went_backwards"
    returned = fleet.return_trip(
        store,
        ACTOR,
        trip["id"],
        end_meter=50_200,
        fuel_litres=40,
        returned_on="2023-02-02",
    )
    assert returned["distance"] == 200
    assert returned["consumption_per_100"] == pytest.approx(20.0)
    assert returned["consumption_flagged"] == 1  # expected 9, factor 1.8
    assert fleet.get_vehicle(store, "VAN-1")["meter_value"] == 50_200
    with pytest.raises(ConflictError):
        fleet.return_trip(
            store,
            ACTOR,
            trip["id"],
            end_meter=50_300,
            returned_on="2023-02-03",
        )
    trip2 = fleet.start_trip(
        store,
        ACTOR,
        vehicle_code="VAN-1",
        driver_code="ANA",
        purpose="general",
        departed_on="2023-02-05",
    )
    cancelled = fleet.cancel_trip(
        store, ACTOR, trip2["id"], reason="collection postponed"
    )
    assert cancelled["status"] == "cancelled"


def test_pre_use_check_grounds_and_rectification_lifts() -> None:
    store = make_store()
    make_vehicle(store)
    make_driver(store)
    minor = fleet.record_check(
        store,
        ACTOR,
        "VAN-1",
        checked_by="ana",
        failed_items="bodywork",
        on="2023-02-01",
    )
    assert minor["verdict"] == "fail"
    assert minor["vehicle_status"] == "in-service"
    safety = fleet.record_check(
        store,
        ACTOR,
        "VAN-1",
        checked_by="ana",
        failed_items="brakes,lights",
        on="2023-02-02",
    )
    assert safety["vehicle_status"] == "out-of-service"
    with pytest.raises(ConflictError) as exc:
        fleet.start_trip(
            store,
            ACTOR,
            vehicle_code="VAN-1",
            driver_code="ANA",
            purpose="general",
            departed_on="2023-02-02",
        )
    assert exc.value.code == "vehicle_not_in_service"
    with pytest.raises(ConflictError) as exc:
        fleet.set_vehicle_status(store, ACTOR, "VAN-1", status="in-service")
    assert exc.value.code == "safety_defects_open"
    for defect_id in safety["defect_ids"]:
        fleet.rectify_defect(
            store,
            ACTOR,
            defect_id,
            rectified_by="garage",
            rectification="repaired and tested",
            on="2023-02-03",
        )
    assert fleet.get_vehicle(store, "VAN-1")["status"] == "in-service"
    passed = fleet.record_check(
        store, ACTOR, "VAN-1", checked_by="ana", on="2023-02-04"
    )
    assert passed["verdict"] == "pass"
    assert passed["defect_ids"] == []


def test_service_events_documents_and_report() -> None:
    store = make_store()
    make_vehicle(store, service_interval_meter=5_000)
    make_driver(store, licence_expires_on="2023-02-20")
    # Meter reaches the service interval after a long trip.
    trip = fleet.start_trip(
        store,
        ACTOR,
        vehicle_code="VAN-1",
        driver_code="ANA",
        purpose="feed-run",
        departed_on="2023-02-01",
    )
    fleet.return_trip(
        store,
        ACTOR,
        trip["id"],
        end_meter=55_100,
        fuel_litres=450,
        returned_on="2023-02-03",
    )
    due = fleet.fleet_due(store, as_of="2023-02-04")
    assert [v["code"] for v in due["service_due"]] == ["VAN-1"]
    assert [d["code"] for d in due["drivers_licence_expiring"]] == ["ANA"]
    with pytest.raises(ValidationError) as exc:
        fleet.record_event(
            store,
            ACTOR,
            "VAN-1",
            kind="insurance-renewal",
            on="2023-02-04",
            cost="900.00",
        )
    assert exc.value.code == "expiry_required"
    fleet.record_event(
        store,
        ACTOR,
        "VAN-1",
        kind="service",
        on="2023-02-05",
        cost="350.00",
        provider="city garage",
    )
    fleet.record_event(
        store,
        ACTOR,
        "VAN-1",
        kind="insurance-renewal",
        on="2023-02-05",
        cost="900.00",
        new_expiry_on="2028-01-01",
    )
    vehicle = fleet.get_vehicle(store, "VAN-1", as_of="2023-02-06")
    assert vehicle["service_due"] is False
    assert vehicle["insurance_expires_on"] == "2028-01-01"
    assert vehicle["last_service_meter"] == 55_100
    report = fleet.fleet_report(store, as_of="2023-02-06")
    entry = report["vehicles"][0]
    assert entry["trips"] == 1
    assert entry["distance"] == 5_100
    assert entry["event_cost_cents"] == 125_000
    assert entry["cost_cents_per_unit"] == pytest.approx(24.51, abs=0.01)
    with pytest.raises(NotFoundError):
        fleet.get_vehicle(store, "NOPE-1")
    listed = fleet.list_vehicles(store, kind="van")
    assert [v["code"] for v in listed] == ["VAN-1"]
    assert len(fleet.list_drivers(store, status="active")) == 1
