"""Guest experience catalogue, session and booking commands."""

from __future__ import annotations

import argparse

from reefly import experiences
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    exp = sub.add_parser("experience", help="paid guest experiences")
    exp_sub = exp.add_subparsers(dest="action", required=True)
    create = exp_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--capacity", type=int, required=True)
    create.add_argument("--price", required=True)
    create.add_argument("--duration-minutes", type=int, default=60)
    create.add_argument("--min-age", type=int, default=0)
    create.add_argument("--requirement", default="none")
    create.add_argument("--guests-per-keeper", type=int, default=8)
    create.add_argument("--no-waiver", action="store_true")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = exp_sub.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    show = exp_sub.add_parser("show")
    show.add_argument("code")
    retire = exp_sub.add_parser("retire")
    retire.add_argument("code")
    retire.add_argument("--on")
    session = exp_sub.add_parser("session")
    session.add_argument("code")
    session.add_argument("--session", required=True)
    session.add_argument("--date", required=True)
    session.add_argument("--start-time", required=True)
    session.add_argument("--exhibit")
    session.add_argument("--tank")
    session.add_argument("--on")
    sessions = exp_sub.add_parser("sessions")
    sessions.add_argument("--experience")
    sessions.add_argument("--status")
    sessions.add_argument("--on-or-after")
    session_show = exp_sub.add_parser("session-show")
    session_show.add_argument("code")
    assign = exp_sub.add_parser("assign-keeper")
    assign.add_argument("code")
    assign.add_argument("--keeper", required=True)
    assign.add_argument("--lead", action="store_true")
    unassign = exp_sub.add_parser("unassign-keeper")
    unassign.add_argument("code")
    unassign.add_argument("--keeper", required=True)
    book = exp_sub.add_parser("book")
    book.add_argument("code")
    book.add_argument("--booking", required=True)
    book.add_argument("--guest-name", required=True)
    book.add_argument("--party-size", type=int, required=True)
    book.add_argument("--youngest-age", type=int, required=True)
    book.add_argument("--requirement-met", action="store_true")
    book.add_argument("--paid")
    book.add_argument("--on")
    bookings = exp_sub.add_parser("bookings")
    bookings.add_argument("--session")
    bookings.add_argument("--status")
    booking_show = exp_sub.add_parser("booking-show")
    booking_show.add_argument("code")
    waiver = exp_sub.add_parser("waiver")
    waiver.add_argument("code")
    waiver.add_argument("--on")
    pay = exp_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--amount", required=True)
    confirm = exp_sub.add_parser("confirm")
    confirm.add_argument("code")
    cancel_booking = exp_sub.add_parser("cancel-booking")
    cancel_booking.add_argument("code")
    cancel_booking.add_argument("--reason", default="")
    cancel_booking.add_argument("--on")
    no_show = exp_sub.add_parser("no-show")
    no_show.add_argument("code")
    no_show.add_argument("--on")
    cancel_session = exp_sub.add_parser("cancel-session")
    cancel_session.add_argument("code")
    cancel_session.add_argument("--kind", required=True)
    cancel_session.add_argument("--reason", required=True)
    cancel_session.add_argument("--on")
    complete = exp_sub.add_parser("complete-session")
    complete.add_argument("code")
    complete.add_argument("--on")
    due = exp_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--within-days", type=int, default=7)
    report = exp_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "experience":
        return None
    if args.action == "create":
        return _one(
            experiences.create_experience(
                store,
                actor,
                code=args.code,
                name=args.name,
                kind=args.kind,
                capacity=args.capacity,
                price=args.price,
                duration_minutes=args.duration_minutes,
                min_age=args.min_age,
                requirement=args.requirement,
                guests_per_keeper=args.guests_per_keeper,
                waiver_required=not args.no_waiver,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "list":
        return _rows(
            experiences.list_experiences(store, kind=args.kind, status=args.status),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("kind", "KIND"),
                ("capacity", "CAPACITY"),
                ("price_cents", "PRICE_C"),
                ("status", "STATUS"),
                ("sessions_scheduled", "SCHEDULED"),
                ("net_cents", "NET_C"),
            ],
        )
    if args.action == "show":
        return _one(experiences.get_experience(store, args.code))
    if args.action == "retire":
        return _one(experiences.retire_experience(store, actor, args.code, on=args.on))
    if args.action == "session":
        return _one(
            experiences.schedule_session(
                store,
                actor,
                args.code,
                code=args.session,
                session_date=args.date,
                start_time=args.start_time,
                exhibit_code=args.exhibit,
                tank_code=args.tank,
                on=args.on,
            )
        )
    if args.action == "sessions":
        return _rows(
            experiences.list_sessions(
                store,
                experience_code=args.experience,
                status=args.status,
                on_or_after=args.on_or_after,
            ),
            [
                ("code", "CODE"),
                ("experience_code", "EXPERIENCE"),
                ("session_date", "DATE"),
                ("start_time", "START"),
                ("status", "STATUS"),
                ("seats_held", "HELD"),
                ("seats_free", "FREE"),
                ("waitlisted_guests", "WAITLIST"),
                ("keepers_assigned", "KEEPERS"),
            ],
        )
    if args.action == "session-show":
        return _one(experiences.get_session(store, args.code))
    if args.action == "assign-keeper":
        return _one(
            experiences.assign_keeper(
                store, actor, args.code, args.keeper, lead=args.lead
            )
        )
    if args.action == "unassign-keeper":
        return _one(experiences.unassign_keeper(store, actor, args.code, args.keeper))
    if args.action == "book":
        return _one(
            experiences.book_session(
                store,
                actor,
                args.code,
                code=args.booking,
                guest_name=args.guest_name,
                party_size=args.party_size,
                youngest_age=args.youngest_age,
                requirement_met=args.requirement_met,
                paid=args.paid,
                on=args.on,
            )
        )
    if args.action == "bookings":
        return _rows(
            experiences.list_bookings(
                store, session_code=args.session, status=args.status
            ),
            [
                ("code", "CODE"),
                ("session_code", "SESSION"),
                ("guest_name", "GUEST"),
                ("party_size", "PARTY"),
                ("status", "STATUS"),
                ("paid_cents", "PAID_C"),
                ("refund_cents", "REFUND_C"),
            ],
        )
    if args.action == "booking-show":
        return _one(experiences.get_booking(store, args.code))
    if args.action == "waiver":
        return _one(experiences.sign_waiver(store, actor, args.code, on=args.on))
    if args.action == "pay":
        return _one(
            experiences.pay_booking(store, actor, args.code, amount=args.amount)
        )
    if args.action == "confirm":
        return _one(experiences.confirm_booking(store, actor, args.code))
    if args.action == "cancel-booking":
        return _one(
            experiences.cancel_booking(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "no-show":
        return _one(experiences.mark_no_show(store, actor, args.code, on=args.on))
    if args.action == "cancel-session":
        return _one(
            experiences.cancel_session(
                store,
                actor,
                args.code,
                kind=args.kind,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "complete-session":
        return _one(experiences.complete_session(store, actor, args.code, on=args.on))
    if args.action == "due":
        return _rows(
            experiences.due_experiences(
                store, as_of=args.as_of, within_days=args.within_days
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("detail", "DETAIL"),
            ],
        )
    if args.action == "report":
        payload = experiences.experience_report(store, as_of=args.as_of)
        head = key_values([(k, v) for k, v in payload.items() if k != "by_kind"])
        body = table(
            payload["by_kind"],
            [
                ("kind", "KIND"),
                ("sessions", "SESSIONS"),
                ("bookings", "BOOKINGS"),
                ("guests_attended", "ATTENDED"),
                ("guests_no_show", "NO_SHOW"),
                ("no_show_percent", "NO_SHOW_%"),
                ("gross_cents", "GROSS_C"),
                ("refunded_cents", "REFUNDED_C"),
                ("net_cents", "NET_C"),
            ],
        )
        return payload, f"{head}\n{body}"
    return None
