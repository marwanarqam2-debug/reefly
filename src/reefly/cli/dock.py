"""Loading dock commands."""

from __future__ import annotations

import argparse

from reefly import dock
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "dock", help="delivery bookings, segregation, goods-in inspection"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    door = cmd_sub.add_parser("door-create")
    door.add_argument("code")
    door.add_argument("--name", required=True)
    door.add_argument("--max-vehicle-length-m", type=float, required=True)
    door.add_argument("--cold-chain", action="store_true")
    door.add_argument("--notes", default="")
    doors = cmd_sub.add_parser("doors")
    doors.add_argument("--status")
    door_status = cmd_sub.add_parser("door-status")
    door_status.add_argument("code")
    door_status.add_argument("new_status", choices=dock.DOOR_STATUSES)
    book = cmd_sub.add_parser("book")
    book.add_argument("door_code")
    book.add_argument("--supplier", required=True)
    book.add_argument("--cargo", choices=dock.CARGO_KINDS, required=True)
    book.add_argument("--vehicle", required=True)
    book.add_argument("--vehicle-length-m", type=float, required=True)
    book.add_argument("--booked-on")
    book.add_argument("--start-at", default="08:00")
    book.add_argument("--duration-minutes", type=int, default=60)
    book.add_argument("--driver", default="")
    book.add_argument("--seal", default="")
    book.add_argument("--notes", default="")
    bookings = cmd_sub.add_parser("bookings")
    bookings.add_argument("--door")
    bookings.add_argument("--status")
    bookings.add_argument("--on")
    bookings.add_argument("--supplier")
    arrive = cmd_sub.add_parser("arrive")
    arrive.add_argument("booking_id", type=int)
    arrive.add_argument("--arrived-at", required=True)
    arrive.add_argument("--seal", default="")
    unload = cmd_sub.add_parser("unload")
    unload.add_argument("booking_id", type=int)
    unload.add_argument("--started-at", required=True)
    inspect = cmd_sub.add_parser("inspect")
    inspect.add_argument("booking_id", type=int)
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--expected", type=int, required=True)
    inspect.add_argument("--received", type=int, required=True)
    inspect.add_argument("--damaged", type=int, default=0)
    inspect.add_argument("--rejected", type=int, default=0)
    inspect.add_argument("--temp-c", type=float)
    inspect.add_argument("--notes", default="")
    complete = cmd_sub.add_parser("complete")
    complete.add_argument("booking_id", type=int)
    complete.add_argument("--departed-at", required=True)
    cancel = cmd_sub.add_parser("cancel")
    cancel.add_argument("booking_id", type=int)
    cancel.add_argument("--reason", required=True)
    no_show = cmd_sub.add_parser("no-show")
    no_show.add_argument("booking_id", type=int)
    no_show.add_argument("--as-of", required=True)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--at")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "dock":
        return None
    if args.action == "door-create":
        return _one(
            dock.create_door(
                store,
                actor,
                code=args.code,
                name=args.name,
                max_vehicle_length_m=args.max_vehicle_length_m,
                cold_chain=args.cold_chain,
                notes=args.notes,
            )
        )
    if args.action == "doors":
        return _rows(
            dock.list_doors(store, status=args.status),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("max_vehicle_length_m", "MAX_M"),
                ("cold_chain", "COLD_CHAIN"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "door-status":
        return _one(
            dock.set_door_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "book":
        return _one(
            dock.book_delivery(
                store,
                actor,
                door_code=args.door_code,
                supplier=args.supplier,
                cargo_kind=args.cargo,
                vehicle_registration=args.vehicle,
                vehicle_length_m=args.vehicle_length_m,
                booked_on=args.booked_on,
                start_at=args.start_at,
                duration_minutes=args.duration_minutes,
                driver_name=args.driver,
                seal_number=args.seal,
                notes=args.notes,
            )
        )
    if args.action == "bookings":
        return _rows(
            dock.list_bookings(
                store,
                door_code=args.door,
                status=args.status,
                on=args.on,
                supplier=args.supplier,
            ),
            [
                ("id", "ID"),
                ("door_code", "DOOR"),
                ("supplier", "SUPPLIER"),
                ("cargo_kind", "CARGO"),
                ("booked_on", "ON"),
                ("start_at", "START"),
                ("planned_end_at", "END"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "arrive":
        return _one(
            dock.arrive(
                store,
                actor,
                args.booking_id,
                arrived_at=args.arrived_at,
                seal_number=args.seal,
            )
        )
    if args.action == "unload":
        return _one(
            dock.start_unloading(
                store, actor, args.booking_id, started_at=args.started_at
            )
        )
    if args.action == "inspect":
        return _one(
            dock.inspect(
                store,
                actor,
                args.booking_id,
                inspector=args.inspector,
                quantity_expected=args.expected,
                quantity_received=args.received,
                quantity_damaged=args.damaged,
                quantity_rejected=args.rejected,
                temp_c=args.temp_c,
                notes=args.notes,
            )
        )
    if args.action == "complete":
        return _one(
            dock.complete(store, actor, args.booking_id, departed_at=args.departed_at)
        )
    if args.action == "cancel":
        return _one(
            dock.cancel_booking(store, actor, args.booking_id, reason=args.reason)
        )
    if args.action == "no-show":
        return _one(dock.mark_no_show(store, actor, args.booking_id, as_of=args.as_of))
    if args.action == "due":
        return _one(dock.dock_due(store, as_of=args.as_of, at=args.at))
    if args.action == "report":
        return _one(dock.dock_report(store, as_of=args.as_of))
    return None
