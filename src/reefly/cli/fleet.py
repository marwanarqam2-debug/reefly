"""Fleet commands."""

from __future__ import annotations

import argparse

from reefly import fleet
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("fleet", help="vehicles, boats and drivers")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("vehicle-create")
    create.add_argument("code")
    create.add_argument("--kind", choices=fleet.VEHICLE_KINDS, required=True)
    create.add_argument("--registration", default="")
    create.add_argument("--capacity-kg", type=float, default=0)
    create.add_argument("--seats", type=int, default=1)
    create.add_argument(
        "--fuel-type",
        choices=("diesel", "petrol", "electric", "none"),
        default="diesel",
    )
    create.add_argument("--meter-value", type=float, default=0)
    create.add_argument("--expected-consumption-per-100", type=float)
    create.add_argument("--service-interval-meter", type=float, default=10_000)
    create.add_argument("--service-interval-days", type=int, default=365)
    create.add_argument("--last-service-on")
    create.add_argument("--insurance-expires-on")
    create.add_argument("--inspection-expires-on")
    create.add_argument("--acquired-on")
    create.add_argument("--notes", default="")
    vehicles = cmd_sub.add_parser("vehicles")
    vehicles.add_argument("--kind")
    vehicles.add_argument("--status")
    vehicles.add_argument("--as-of")
    show = cmd_sub.add_parser("vehicle-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    status = cmd_sub.add_parser("vehicle-status")
    status.add_argument("code")
    status.add_argument("new_status", choices=fleet.VEHICLE_STATUSES)
    status.add_argument("--reason", default="")
    driver = cmd_sub.add_parser("driver-create")
    driver.add_argument("code")
    driver.add_argument("--name", required=True)
    driver.add_argument("--licence-categories", required=True)
    driver.add_argument("--licence-expires-on", required=True)
    driver.add_argument("--medical-expires-on")
    driver.add_argument("--notes", default="")
    drivers = cmd_sub.add_parser("drivers")
    drivers.add_argument("--status")
    drivers.add_argument("--as-of")
    driver_status = cmd_sub.add_parser("driver-status")
    driver_status.add_argument("code")
    driver_status.add_argument("new_status", choices=fleet.DRIVER_STATUSES)
    driver_status.add_argument("--reason", default="")
    trip = cmd_sub.add_parser("trip-start")
    trip.add_argument("vehicle_code")
    trip.add_argument("--driver", required=True)
    trip.add_argument("--purpose", choices=fleet.PURPOSES, default="general")
    trip.add_argument("--departed-on")
    trip.add_argument("--start-meter", type=float)
    trip.add_argument("--load-kg", type=float, default=0)
    trip.add_argument("--passengers", type=int, default=0)
    trip.add_argument("--destination", default="")
    trip.add_argument("--notes", default="")
    trip_return = cmd_sub.add_parser("trip-return")
    trip_return.add_argument("trip_id", type=int)
    trip_return.add_argument("--end-meter", type=float, required=True)
    trip_return.add_argument("--fuel-litres", type=float)
    trip_return.add_argument("--returned-on")
    trip_return.add_argument("--notes", default="")
    trip_cancel = cmd_sub.add_parser("trip-cancel")
    trip_cancel.add_argument("trip_id", type=int)
    trip_cancel.add_argument("--reason", required=True)
    trips = cmd_sub.add_parser("trips")
    trips.add_argument("--vehicle")
    trips.add_argument("--driver")
    trips.add_argument("--status")
    trips.add_argument("--limit", type=int, default=100)
    check = cmd_sub.add_parser("check")
    check.add_argument("vehicle_code")
    check.add_argument("--checked-by", required=True)
    check.add_argument("--failed-items", default="")
    check.add_argument("--on")
    check.add_argument("--notes", default="")
    defects = cmd_sub.add_parser("defects")
    defects.add_argument("--vehicle")
    defects.add_argument("--status")
    rectify = cmd_sub.add_parser("defect-rectify")
    rectify.add_argument("defect_id", type=int)
    rectify.add_argument("--rectified-by", required=True)
    rectify.add_argument("--rectification", required=True)
    rectify.add_argument("--on")
    event = cmd_sub.add_parser("event")
    event.add_argument("vehicle_code")
    event.add_argument("--kind", choices=fleet.EVENT_KINDS, required=True)
    event.add_argument("--on")
    event.add_argument("--meter-value", type=float)
    event.add_argument("--cost")
    event.add_argument("--new-expiry-on")
    event.add_argument("--provider", default="")
    event.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("vehicle_code")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "fleet":
        return None
    if args.action == "vehicle-create":
        return _one(
            fleet.create_vehicle(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                registration=args.registration,
                capacity_kg=args.capacity_kg,
                seats=args.seats,
                fuel_type=args.fuel_type,
                meter_value=args.meter_value,
                expected_consumption_per_100=(args.expected_consumption_per_100),
                service_interval_meter=args.service_interval_meter,
                service_interval_days=args.service_interval_days,
                last_service_on=args.last_service_on,
                insurance_expires_on=args.insurance_expires_on,
                inspection_expires_on=args.inspection_expires_on,
                acquired_on=args.acquired_on,
                notes=args.notes,
            )
        )
    if args.action == "vehicles":
        return _rows(
            fleet.list_vehicles(
                store, kind=args.kind, status=args.status, as_of=args.as_of
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("meter_value", "METER"),
                ("meter_unit", "UNIT"),
                ("service_due", "SERVICE_DUE"),
                ("open_defects", "DEFECTS"),
            ],
        )
    if args.action == "vehicle-show":
        return _one(fleet.get_vehicle(store, args.code, as_of=args.as_of))
    if args.action == "vehicle-status":
        return _one(
            fleet.set_vehicle_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "driver-create":
        return _one(
            fleet.create_driver(
                store,
                actor,
                code=args.code,
                name=args.name,
                licence_categories=args.licence_categories,
                licence_expires_on=args.licence_expires_on,
                medical_expires_on=args.medical_expires_on,
                notes=args.notes,
            )
        )
    if args.action == "drivers":
        return _rows(
            fleet.list_drivers(store, status=args.status, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("licence_categories", "LICENCE"),
                ("licence_expires_on", "EXPIRES"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "driver-status":
        return _one(
            fleet.set_driver_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "trip-start":
        return _one(
            fleet.start_trip(
                store,
                actor,
                vehicle_code=args.vehicle_code,
                driver_code=args.driver,
                purpose=args.purpose,
                departed_on=args.departed_on,
                start_meter=args.start_meter,
                load_kg=args.load_kg,
                passengers=args.passengers,
                destination=args.destination,
                notes=args.notes,
            )
        )
    if args.action == "trip-return":
        return _one(
            fleet.return_trip(
                store,
                actor,
                args.trip_id,
                end_meter=args.end_meter,
                fuel_litres=args.fuel_litres,
                returned_on=args.returned_on,
                notes=args.notes,
            )
        )
    if args.action == "trip-cancel":
        return _one(fleet.cancel_trip(store, actor, args.trip_id, reason=args.reason))
    if args.action == "trips":
        return _rows(
            fleet.list_trips(
                store,
                vehicle_code=args.vehicle,
                driver_code=args.driver,
                status=args.status,
                limit=args.limit,
            ),
            [
                ("id", "ID"),
                ("vehicle_code", "VEHICLE"),
                ("driver_code", "DRIVER"),
                ("purpose", "PURPOSE"),
                ("departed_on", "OUT"),
                ("distance", "DISTANCE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "check":
        return _one(
            fleet.record_check(
                store,
                actor,
                args.vehicle_code,
                checked_by=args.checked_by,
                failed_items=args.failed_items,
                on=args.on,
                notes=args.notes,
            )
        )
    if args.action == "defects":
        return _rows(
            fleet.list_defects(store, vehicle_code=args.vehicle, status=args.status),
            [
                ("id", "ID"),
                ("vehicle_code", "VEHICLE"),
                ("item", "ITEM"),
                ("safety_critical", "SAFETY"),
                ("status", "STATUS"),
                ("opened_on", "OPENED"),
            ],
        )
    if args.action == "defect-rectify":
        return _one(
            fleet.rectify_defect(
                store,
                actor,
                args.defect_id,
                rectified_by=args.rectified_by,
                rectification=args.rectification,
                on=args.on,
            )
        )
    if args.action == "event":
        return _one(
            fleet.record_event(
                store,
                actor,
                args.vehicle_code,
                kind=args.kind,
                on=args.on,
                meter_value=args.meter_value,
                cost=args.cost,
                new_expiry_on=args.new_expiry_on,
                provider=args.provider,
                notes=args.notes,
            )
        )
    if args.action == "events":
        return _rows(
            fleet.list_events(store, args.vehicle_code),
            [
                ("id", "ID"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("meter_value", "METER"),
                ("cost_cents", "COST_CENTS"),
            ],
        )
    if args.action == "due":
        return _one(fleet.fleet_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(fleet.fleet_report(store, as_of=args.as_of))
    return None
