"""Sleepover commands: nights, bookings, staffing, go/no-go."""

from __future__ import annotations

import argparse

from reefly import sleepovers
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "sleepover", help="overnight sleepovers: nights, bookings, staffing"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    night = cmd_sub.add_parser("night-create")
    night.add_argument("code")
    night.add_argument("--exhibit", required=True)
    night.add_argument("--date", required=True)
    night.add_argument("--theme", default="")
    night.add_argument("--capacity", type=int, required=True)
    night.add_argument("--min-guests", type=int, default=20)
    night.add_argument("--price", required=True)
    night.add_argument("--deposit-percent", type=int, default=25)
    night.add_argument("--balance-due-days-before", type=int, default=14)
    night.add_argument("--decision-days-before", type=int, default=21)
    night.add_argument("--notes", default="")
    nights = cmd_sub.add_parser("nights")
    nights.add_argument("--status")
    nights.add_argument("--exhibit")
    one_night = cmd_sub.add_parser("night")
    one_night.add_argument("code")
    book = cmd_sub.add_parser("book")
    book.add_argument("night_code")
    book.add_argument("--group", required=True)
    book.add_argument("--email", default="")
    book.add_argument("--adults", type=int, required=True)
    book.add_argument("--children", type=int, default=0)
    book.add_argument("--youngest-age", type=int)
    book.add_argument("--booked-on")
    book.add_argument("--dietary", default="")
    book.add_argument("--zone", default="")
    bookings = cmd_sub.add_parser("bookings")
    bookings.add_argument("--night")
    bookings.add_argument("--status")
    pay = cmd_sub.add_parser("pay")
    pay.add_argument("booking_id", type=int)
    pay.add_argument("--amount", required=True)
    cancel_booking = cmd_sub.add_parser("cancel-booking")
    cancel_booking.add_argument("booking_id", type=int)
    cancel_booking.add_argument("--cancelled-on")
    staff_add = cmd_sub.add_parser("staff-add")
    staff_add.add_argument("night_code")
    staff_add.add_argument("--role", choices=sleepovers.STAFF_ROLES, required=True)
    staff_add.add_argument("--keeper")
    staff_add.add_argument("--volunteer")
    staff = cmd_sub.add_parser("staff")
    staff.add_argument("night_code")
    staff_remove = cmd_sub.add_parser("staff-remove")
    staff_remove.add_argument("staff_id", type=int)
    confirm = cmd_sub.add_parser("confirm")
    confirm.add_argument("night_code")
    confirm.add_argument("--decided-on")
    cancel_night = cmd_sub.add_parser("cancel-night")
    cancel_night.add_argument("night_code")
    cancel_night.add_argument("--reason", required=True)
    cancel_night.add_argument("--cancelled-on")
    check_in = cmd_sub.add_parser("check-in")
    check_in.add_argument("booking_id", type=int)
    check_in.add_argument("--checked-in-on")
    complete = cmd_sub.add_parser("complete")
    complete.add_argument("night_code")
    complete.add_argument("--completed-on")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "sleepover":
        return None
    if args.action == "night-create":
        return _one(
            sleepovers.create_night(
                store,
                actor,
                code=args.code,
                exhibit_code=args.exhibit,
                night_date=args.date,
                theme=args.theme,
                capacity=args.capacity,
                min_guests=args.min_guests,
                price=args.price,
                deposit_percent=args.deposit_percent,
                balance_due_days_before=args.balance_due_days_before,
                decision_days_before=args.decision_days_before,
                notes=args.notes,
            )
        )
    if args.action == "nights":
        return _rows(
            sleepovers.list_nights(
                store, status=args.status, exhibit_code=args.exhibit
            ),
            [
                ("code", "CODE"),
                ("exhibit_code", "EXHIBIT"),
                ("night_date", "DATE"),
                ("status", "STATUS"),
                ("booked_guests", "GUESTS"),
                ("capacity", "CAPACITY"),
                ("spots_left", "LEFT"),
                ("staff_count", "STAFF"),
            ],
        )
    if args.action == "night":
        return _one(sleepovers.get_night(store, args.code))
    if args.action == "book":
        return _one(
            sleepovers.book(
                store,
                actor,
                night_code=args.night_code,
                group_name=args.group,
                contact_email=args.email,
                adults=args.adults,
                children=args.children,
                youngest_age=args.youngest_age,
                booked_on=args.booked_on,
                dietary_notes=args.dietary,
                sleeping_zone=args.zone,
            )
        )
    if args.action == "bookings":
        return _rows(
            sleepovers.list_bookings(store, night_code=args.night, status=args.status),
            [
                ("id", "ID"),
                ("night_code", "NIGHT"),
                ("group_name", "GROUP"),
                ("guests", "GUESTS"),
                ("status", "STATUS"),
                ("total_cents", "TOTAL_CENTS"),
                ("paid_cents", "PAID_CENTS"),
                ("balance_due_on", "BALANCE_DUE"),
            ],
        )
    if args.action == "pay":
        return _one(
            sleepovers.record_payment(store, actor, args.booking_id, amount=args.amount)
        )
    if args.action == "cancel-booking":
        return _one(
            sleepovers.cancel_booking(
                store, actor, args.booking_id, cancelled_on=args.cancelled_on
            )
        )
    if args.action == "staff-add":
        return _one(
            sleepovers.add_staff(
                store,
                actor,
                night_code=args.night_code,
                role=args.role,
                keeper_code=args.keeper,
                volunteer_code=args.volunteer,
            )
        )
    if args.action == "staff":
        return _rows(
            sleepovers.list_staff(store, args.night_code),
            [
                ("id", "ID"),
                ("person", "PERSON"),
                ("kind", "KIND"),
                ("role", "ROLE"),
            ],
        )
    if args.action == "staff-remove":
        return _one(sleepovers.remove_staff(store, actor, args.staff_id))
    if args.action == "confirm":
        return _one(
            sleepovers.confirm_night(
                store, actor, args.night_code, decided_on=args.decided_on
            )
        )
    if args.action == "cancel-night":
        return _one(
            sleepovers.cancel_night(
                store,
                actor,
                args.night_code,
                reason=args.reason,
                cancelled_on=args.cancelled_on,
            )
        )
    if args.action == "check-in":
        return _one(
            sleepovers.check_in(
                store, actor, args.booking_id, checked_in_on=args.checked_in_on
            )
        )
    if args.action == "complete":
        return _one(
            sleepovers.complete_night(
                store, actor, args.night_code, completed_on=args.completed_on
            )
        )
    if args.action == "due":
        return _one(sleepovers.sleepover_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(sleepovers.sleepover_report(store, as_of=args.as_of))
    return None
