"""Ticketing, membership, group, visitor and event commands."""

from __future__ import annotations

import argparse

from reefly import (
    events,
    groups,
    visitors,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    tt = sub.add_parser("ticket-type", help="ticket types and prices")
    tt_sub = tt.add_subparsers(dest="action", required=True)
    create = tt_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--price", required=True)
    create.add_argument("--valid-days", type=int, default=1)
    create.add_argument("--notes", default="")
    listing = tt_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    show = tt_sub.add_parser("show")
    show.add_argument("code")
    status = tt_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    price = tt_sub.add_parser("price")
    price.add_argument("code")
    price.add_argument("--price", required=True)
    price.add_argument("--reason", default="")

    plan_cmd = sub.add_parser("membership-plan", help="membership plans")
    plan_sub = plan_cmd.add_subparsers(dest="action", required=True)
    create = plan_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--price", required=True)
    create.add_argument("--duration-days", type=int, default=365)
    create.add_argument("--max-household", type=int, default=2)
    create.add_argument("--guest-passes", type=int, default=0)
    create.add_argument("--ticket-discount-percent", type=int, default=0)
    create.add_argument("--notes", default="")
    listing = plan_sub.add_parser("list")
    listing.add_argument("--status")
    show = plan_sub.add_parser("show")
    show.add_argument("code")
    status = plan_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    member = sub.add_parser("member", help="members and admission")
    member_sub = member.add_subparsers(dest="action", required=True)
    join = member_sub.add_parser("join")
    join.add_argument("code")
    join.add_argument("--plan", required=True)
    join.add_argument("--name", required=True)
    join.add_argument("--email", default="")
    join.add_argument("--household-size", type=int, default=1)
    join.add_argument("--joined-on")
    join.add_argument("--method", default="card")
    join.add_argument("--notes", default="")
    listing = member_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--plan")
    listing.add_argument("--expiring-within-days", type=int)
    show = member_sub.add_parser("show")
    show.add_argument("code")
    renew = member_sub.add_parser("renew")
    renew.add_argument("code")
    renew.add_argument("--renewed-on")
    renew.add_argument("--plan")
    renew.add_argument("--method", default="card")
    status = member_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    lapse = member_sub.add_parser("lapse-expired")
    lapse.add_argument("--on")
    admit = member_sub.add_parser("admit")
    admit.add_argument("code")
    admit.add_argument("--party-size", type=int, default=1)
    admit.add_argument("--on")
    admit.add_argument("--exhibit")
    admit.add_argument("--notes", default="")

    ticket = sub.add_parser("ticket", help="ticket sales and admission")
    ticket_sub = ticket.add_subparsers(dest="action", required=True)
    sell = ticket_sub.add_parser("sell")
    sell.add_argument("--type", required=True, dest="ticket_type")
    sell.add_argument("--quantity", type=int, default=1)
    sell.add_argument("--sold-on")
    sell.add_argument("--valid-from")
    sell.add_argument("--channel", default="walkup")
    sell.add_argument("--buyer-name", default="")
    sell.add_argument("--member")
    sell.add_argument("--method", default="card")
    listing = ticket_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="sold_from")
    listing.add_argument("--to", dest="sold_to")
    listing.add_argument("--member")
    listing.add_argument("--limit", type=int, default=100)
    show = ticket_sub.add_parser("show")
    show.add_argument("sale_id", type=int)
    admit = ticket_sub.add_parser("admit")
    admit.add_argument("sale_id", type=int)
    admit.add_argument("--party-size", type=int, default=1)
    admit.add_argument("--on")
    admit.add_argument("--exhibit")
    admit.add_argument("--notes", default="")
    refund = ticket_sub.add_parser("refund")
    refund.add_argument("sale_id", type=int)
    refund.add_argument("--on")
    refund.add_argument("--reason", required=True)
    refund.add_argument("--method", default="card")

    group = sub.add_parser("group", help="group bookings")
    group_sub = group.add_subparsers(dest="action", required=True)
    create = group_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--organisation", required=True)
    create.add_argument("--visit-on", required=True)
    create.add_argument("--adults", type=int, required=True)
    create.add_argument("--children", type=int, default=0)
    create.add_argument("--adult-price", default="0")
    create.add_argument("--child-price", default="0")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--exhibit")
    create.add_argument("--notes", default="")
    listing = group_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="visit_from")
    listing.add_argument("--to", dest="visit_to")
    show = group_sub.add_parser("show")
    show.add_argument("code")
    deposit = group_sub.add_parser("deposit")
    deposit.add_argument("code")
    deposit.add_argument("--amount", required=True)
    deposit.add_argument("--paid-on")
    deposit.add_argument("--method", default="transfer")
    status = group_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--on")
    status.add_argument("--actual-party-size", type=int)
    status.add_argument("--reason", default="")

    visitor = sub.add_parser("visitor", help="admissions and revenue")
    visitor_sub = visitor.add_subparsers(dest="action", required=True)
    summary = visitor_sub.add_parser("summary")
    summary.add_argument("--on")
    listing = visitor_sub.add_parser("admissions")
    listing.add_argument("--on")
    listing.add_argument("--kind")
    listing.add_argument("--limit", type=int, default=100)
    comp = visitor_sub.add_parser("comp")
    comp.add_argument("--party-size", type=int, default=1)
    comp.add_argument("--on")
    comp.add_argument("--reason", required=True)
    comp.add_argument("--exhibit")
    revenue = visitor_sub.add_parser("revenue")
    revenue.add_argument("--from", dest="date_from")
    revenue.add_argument("--to", dest="date_to")
    payments = visitor_sub.add_parser("payments")
    payments.add_argument("--kind")
    payments.add_argument("--limit", type=int, default=100)

    event = sub.add_parser("event", help="events, shows and bookings")
    event_sub = event.add_subparsers(dest="action", required=True)
    create = event_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--date", required=True, dest="event_date")
    create.add_argument("--start-time", required=True)
    create.add_argument("--duration-minutes", type=int, default=45)
    create.add_argument("--capacity", type=int, default=50)
    create.add_argument("--price", default="0")
    create.add_argument("--member-price")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--presenter", default="")
    create.add_argument("--min-age", type=int, default=0)
    create.add_argument("--description", default="")
    series = event_sub.add_parser("series")
    series.add_argument("code_prefix")
    series.add_argument("--occurrences", type=int, required=True)
    series.add_argument("--interval-days", type=int, default=7)
    series.add_argument("--title", required=True)
    series.add_argument("--kind", required=True)
    series.add_argument("--date", required=True, dest="event_date")
    series.add_argument("--start-time", required=True)
    series.add_argument("--duration-minutes", type=int, default=45)
    series.add_argument("--capacity", type=int, default=50)
    series.add_argument("--price", default="0")
    series.add_argument("--member-price")
    series.add_argument("--exhibit")
    series.add_argument("--tank")
    series.add_argument("--presenter", default="")
    series.add_argument("--min-age", type=int, default=0)
    series.add_argument("--description", default="")
    listing = event_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--presenter")
    listing.add_argument("--from", dest="date_from")
    listing.add_argument("--to", dest="date_to")
    upcoming = event_sub.add_parser("upcoming")
    upcoming.add_argument("--on")
    upcoming.add_argument("--days", type=int, default=14)
    show = event_sub.add_parser("show")
    show.add_argument("code")
    reschedule = event_sub.add_parser("reschedule")
    reschedule.add_argument("code")
    reschedule.add_argument("--date", required=True, dest="event_date")
    reschedule.add_argument("--start-time")
    reschedule.add_argument("--reason", default="")
    cancel = event_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    complete = event_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    book = event_sub.add_parser("book")
    book.add_argument("code")
    book.add_argument("--party-size", type=int, default=1)
    book.add_argument("--name", default="")
    book.add_argument("--email", default="")
    book.add_argument("--member")
    book.add_argument("--booked-on")
    book.add_argument("--no-waitlist", action="store_true")
    book.add_argument("--method", default="card")
    bookings = event_sub.add_parser("bookings")
    bookings.add_argument("--event")
    bookings.add_argument("--status")
    bookings.add_argument("--member")
    cancel_booking = event_sub.add_parser("cancel-booking")
    cancel_booking.add_argument("booking_id", type=int)
    cancel_booking.add_argument("--on")
    cancel_booking.add_argument("--reason", default="")
    check_in = event_sub.add_parser("check-in")
    check_in.add_argument("booking_id", type=int)
    check_in.add_argument("--on")
    check_in.add_argument("--actual-party-size", type=int)
    report = event_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "ticket-type":
        if args.action == "create":
            return _one(
                visitors.create_ticket_type(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    price=args.price,
                    valid_days=args.valid_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_ticket_types(
                    store, status=args.status, category=args.category
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("price", "PRICE"),
                    ("valid_days", "VALID_D"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.ticket_type_summary(store, args.code))
        if args.action == "status":
            return _one(
                visitors.set_ticket_type_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "price":
            return _one(
                visitors.update_ticket_price(
                    store,
                    actor,
                    args.code,
                    price=args.price,
                    reason=args.reason,
                )
            )
    if command == "membership-plan":
        if args.action == "create":
            return _one(
                visitors.create_plan(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    price=args.price,
                    duration_days=args.duration_days,
                    max_household=args.max_household,
                    guest_passes=args.guest_passes,
                    ticket_discount_percent=args.ticket_discount_percent,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_plans(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("price", "PRICE"),
                    ("duration_days", "DAYS"),
                    ("max_household", "HOUSEHOLD"),
                    ("guest_passes", "GUEST_PASSES"),
                    ("ticket_discount_percent", "DISCOUNT_%"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.plan_summary(store, args.code))
        if args.action == "status":
            return _one(
                visitors.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
    if command == "member":
        if args.action == "join":
            return _one(
                visitors.join_member(
                    store,
                    actor,
                    code=args.code,
                    plan_code=args.plan,
                    name=args.name,
                    email=args.email,
                    household_size=args.household_size,
                    joined_on=args.joined_on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_members(
                    store,
                    status=args.status,
                    plan_code=args.plan,
                    expiring_within_days=args.expiring_within_days,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("plan_code", "PLAN"),
                    ("household_size", "HOUSEHOLD"),
                    ("expires_on", "EXPIRES"),
                    ("status", "STATUS"),
                    ("guest_passes_remaining", "GUEST_PASSES"),
                ],
            )
        if args.action == "show":
            return _one(visitors.member_summary(store, args.code))
        if args.action == "renew":
            return _one(
                visitors.renew_member(
                    store,
                    actor,
                    args.code,
                    renewed_on=args.renewed_on,
                    plan_code=args.plan,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                visitors.set_member_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "lapse-expired":
            return _one(visitors.lapse_expired_members(store, actor, on=args.on))
        if args.action == "admit":
            return _one(
                visitors.admit_member(
                    store,
                    actor,
                    args.code,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
    if command == "ticket":
        if args.action == "sell":
            return _one(
                visitors.sell_tickets(
                    store,
                    actor,
                    ticket_type_code=args.ticket_type,
                    quantity=args.quantity,
                    sold_on=args.sold_on,
                    valid_from=args.valid_from,
                    channel=args.channel,
                    buyer_name=args.buyer_name,
                    member_code=args.member,
                    method=args.method,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_sales(
                    store,
                    status=args.status,
                    sold_from=args.sold_from,
                    sold_to=args.sold_to,
                    member_code=args.member,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("ticket_type_code", "TYPE"),
                    ("quantity", "QTY"),
                    ("remaining_quantity", "LEFT"),
                    ("total", "TOTAL"),
                    ("valid_from", "FROM"),
                    ("valid_until", "UNTIL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.sale_summary(store, args.sale_id))
        if args.action == "admit":
            return _one(
                visitors.admit_ticket(
                    store,
                    actor,
                    args.sale_id,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "refund":
            return _one(
                visitors.refund_sale(
                    store,
                    actor,
                    args.sale_id,
                    refunded_on=args.on,
                    reason=args.reason,
                    method=args.method,
                )
            )
    if command == "group":
        if args.action == "create":
            return _one(
                groups.create_group(
                    store,
                    actor,
                    code=args.code,
                    organisation=args.organisation,
                    visit_on=args.visit_on,
                    adults=args.adults,
                    children=args.children,
                    adult_price=args.adult_price,
                    child_price=args.child_price,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                groups.list_groups(
                    store,
                    status=args.status,
                    visit_from=args.visit_from,
                    visit_to=args.visit_to,
                ),
                [
                    ("code", "CODE"),
                    ("organisation", "ORG"),
                    ("visit_on", "VISIT"),
                    ("party_size", "PARTY"),
                    ("total", "TOTAL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(groups.group_summary(store, args.code))
        if args.action == "deposit":
            return _one(
                groups.pay_group_deposit(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    paid_on=args.paid_on,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                groups.set_group_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    on=args.on,
                    actual_party_size=args.actual_party_size,
                    reason=args.reason,
                )
            )
    if command == "visitor":
        if args.action == "summary":
            return _one(visitors.admissions_summary(store, on=args.on))
        if args.action == "admissions":
            return _rows(
                visitors.list_admissions(
                    store, on=args.on, kind=args.kind, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("party_size", "PARTY"),
                    ("admitted_on", "ON"),
                    ("member_code", "MEMBER"),
                    ("group_code", "GROUP"),
                    ("sale_id", "SALE"),
                ],
            )
        if args.action == "comp":
            return _one(
                visitors.admit_comp(
                    store,
                    actor,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    reason=args.reason,
                    exhibit_code=args.exhibit,
                )
            )
        if args.action == "revenue":
            return _one(
                visitors.revenue_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "payments":
            return _rows(
                visitors.list_payments(store, kind=args.kind, limit=args.limit),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("amount", "AMOUNT"),
                    ("reference", "REF"),
                    ("paid_on", "ON"),
                    ("method", "METHOD"),
                ],
            )
    if command == "event":
        if args.action in ("create", "series"):
            kwargs = dict(
                title=args.title,
                kind=args.kind,
                event_date=args.event_date,
                start_time=args.start_time,
                duration_minutes=args.duration_minutes,
                capacity=args.capacity,
                price=args.price,
                member_price=args.member_price,
                exhibit_code=args.exhibit,
                tank_code=args.tank,
                presenter=args.presenter,
                min_age=args.min_age,
                description=args.description,
            )
            if args.action == "create":
                return _one(events.create_event(store, actor, code=args.code, **kwargs))
            return _one(
                events.create_series(
                    store,
                    actor,
                    code_prefix=args.code_prefix,
                    occurrences=args.occurrences,
                    interval_days=args.interval_days,
                    **kwargs,
                )
            )
        if args.action == "list":
            return _rows(
                events.list_events(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    presenter=args.presenter,
                    date_from=args.date_from,
                    date_to=args.date_to,
                ),
                [
                    ("code", "CODE"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("event_date", "DATE"),
                    ("start_time", "START"),
                    ("presenter", "PRESENTER"),
                    ("booked_seats", "BOOKED"),
                    ("seats_left", "LEFT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "upcoming":
            return _rows(
                events.upcoming_events(store, on=args.on, days=args.days),
                [
                    ("code", "CODE"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("event_date", "DATE"),
                    ("start_time", "START"),
                    ("seats_left", "LEFT"),
                ],
            )
        if args.action == "show":
            return _one(events.event_summary(store, args.code))
        if args.action == "reschedule":
            return _one(
                events.reschedule_event(
                    store,
                    actor,
                    args.code,
                    event_date=args.event_date,
                    start_time=args.start_time,
                    reason=args.reason,
                )
            )
        if args.action == "cancel":
            return _one(
                events.cancel_event(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    cancelled_on=args.on,
                )
            )
        if args.action == "complete":
            return _one(events.complete_event(store, actor, args.code, on=args.on))
        if args.action == "book":
            return _one(
                events.book_event(
                    store,
                    actor,
                    event_code=args.code,
                    party_size=args.party_size,
                    name=args.name,
                    email=args.email,
                    member_code=args.member,
                    booked_on=args.booked_on,
                    allow_waitlist=not args.no_waitlist,
                    method=args.method,
                )
            )
        if args.action == "bookings":
            return _rows(
                events.list_bookings(
                    store,
                    event_code=args.event,
                    status=args.status,
                    member_code=args.member,
                ),
                [
                    ("id", "ID"),
                    ("event_code", "EVENT"),
                    ("party_size", "PARTY"),
                    ("name", "NAME"),
                    ("member_code", "MEMBER"),
                    ("total", "TOTAL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "cancel-booking":
            return _one(
                events.cancel_booking(
                    store,
                    actor,
                    args.booking_id,
                    cancelled_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "check-in":
            return _one(
                events.check_in_booking(
                    store,
                    actor,
                    args.booking_id,
                    on=args.on,
                    actual_party_size=args.actual_party_size,
                )
            )
        if args.action == "report":
            return _one(
                events.events_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
    return None
