"""Visitor-feedback, media-permit and venue-hire commands."""

from __future__ import annotations

import argparse

from reefly import (
    feedback,
    media,
    venue,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    feedback_cmd = sub.add_parser(
        "feedback",
        help="visitor feedback cases and service recovery",
    )
    feedback_sub = feedback_cmd.add_subparsers(dest="action", required=True)
    create = feedback_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--channel", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--rating", type=int, required=True)
    create.add_argument("--summary", required=True)
    create.add_argument("--visit-on", required=True)
    create.add_argument("--reported-on")
    create.add_argument("--exhibit")
    create.add_argument("--event")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--notes", default="")
    listing = feedback_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--priority")
    listing.add_argument("--exhibit")
    listing.add_argument("--assignee")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = feedback_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    assign = feedback_sub.add_parser("assign")
    assign.add_argument("code")
    assign.add_argument("--keeper", required=True)
    assign.add_argument("--on")
    triage = feedback_sub.add_parser("triage")
    triage.add_argument("code")
    triage.add_argument("--keeper")
    triage.add_argument("--on")
    start = feedback_sub.add_parser("start")
    start.add_argument("code")
    start.add_argument("--keeper")
    start.add_argument("--on")
    respond = feedback_sub.add_parser("respond")
    respond.add_argument("code")
    respond.add_argument("--keeper", required=True)
    respond.add_argument("--kind", required=True)
    respond.add_argument("--body", required=True)
    respond.add_argument("--on")
    responses = feedback_sub.add_parser("responses")
    responses.add_argument("code")
    compensate = feedback_sub.add_parser("compensate")
    compensate.add_argument("code")
    compensate.add_argument("--kind", required=True)
    compensate.add_argument("--amount-cents", type=int, required=True)
    compensate.add_argument("--approved-by")
    compensate.add_argument("--on")
    link = feedback_sub.add_parser("link-safety")
    link.add_argument("code")
    link.add_argument("--incident")
    link.add_argument("--reference", default="")
    link.add_argument("--on")
    resolve = feedback_sub.add_parser("resolve")
    resolve.add_argument("code")
    resolve.add_argument("--keeper")
    resolve.add_argument("--resolution-note", required=True)
    resolve.add_argument("--on")
    close = feedback_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--keeper")
    close.add_argument("--on")
    reopen = feedback_sub.add_parser("reopen")
    reopen.add_argument("code")
    reopen.add_argument("--keeper")
    reopen.add_argument("--reason", required=True)
    reopen.add_argument("--on")
    due = feedback_sub.add_parser("due")
    due.add_argument("--as-of")
    report = feedback_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    media_cmd = sub.add_parser(
        "media",
        help="media and filming permits",
    )
    media_sub = media_cmd.add_subparsers(dest="action", required=True)
    create = media_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--outlet", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--shoot-on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--end-time", required=True)
    create.add_argument("--crew-size", type=int, required=True)
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--flash", action="store_true")
    create.add_argument("--night-work", action="store_true")
    create.add_argument("--animal-interaction", action="store_true")
    create.add_argument("--drone", action="store_true")
    create.add_argument("--insurance-reference", default="")
    create.add_argument("--insurance-expiry-on")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = media_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = media_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    review = media_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--on")
    escort = media_sub.add_parser("escort")
    escort.add_argument("code")
    escort.add_argument("--keeper", required=True)
    escort.add_argument("--on")
    welfare = media_sub.add_parser("welfare")
    welfare.add_argument("code")
    welfare.add_argument("--keeper", required=True)
    welfare.add_argument("--on")
    waive = media_sub.add_parser("waive-fee")
    waive.add_argument("code")
    waive.add_argument("--approved-by", required=True)
    waive.add_argument("--reason", required=True)
    waive.add_argument("--on")
    insurance = media_sub.add_parser("insurance")
    insurance.add_argument("code")
    insurance.add_argument("--reference", required=True)
    insurance.add_argument("--expiry-on", required=True)
    insurance.add_argument("--on")
    pay = media_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--amount-cents", type=int, required=True)
    pay.add_argument("--on")
    approve = media_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--conditions", default="")
    approve.add_argument("--on")
    decline = media_sub.add_parser("decline")
    decline.add_argument("code")
    decline.add_argument("--reason", required=True)
    decline.add_argument("--on")
    schedule = media_sub.add_parser("schedule")
    schedule.add_argument("code")
    schedule.add_argument("--on")
    complete = media_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    cancel = media_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")
    cancel.add_argument("--on")
    footage = media_sub.add_parser("footage")
    footage.add_argument("code")
    footage.add_argument("--on")
    publish = media_sub.add_parser("publish")
    publish.add_argument("code")
    publish.add_argument("--url", default="")
    publish.add_argument("--on")
    due = media_sub.add_parser("due")
    due.add_argument("--as-of")
    report = media_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    hire_cmd = sub.add_parser(
        "hire",
        help="venue hire spaces, bookings and deposits",
    )
    hire_sub = hire_cmd.add_subparsers(dest="action", required=True)
    space_create = hire_sub.add_parser("space-create")
    space_create.add_argument("code")
    space_create.add_argument("--name", required=True)
    space_create.add_argument("--kind", required=True)
    space_create.add_argument("--standing-capacity", type=int, required=True)
    space_create.add_argument("--seated-capacity", type=int, required=True)
    space_create.add_argument("--hourly-rate-cents", type=int, required=True)
    space_create.add_argument("--exhibit")
    space_create.add_argument("--min-minutes", type=int, default=120)
    space_create.add_argument("--setup-minutes", type=int, default=60)
    space_create.add_argument("--teardown-minutes", type=int, default=60)
    space_create.add_argument("--after-hours", action="store_true")
    space_create.add_argument("--notes", default="")
    space_list = hire_sub.add_parser("space-list")
    space_list.add_argument("--status")
    space_show = hire_sub.add_parser("space-show")
    space_show.add_argument("code")
    space_retire = hire_sub.add_parser("space-retire")
    space_retire.add_argument("code")
    space_retire.add_argument("--reason", default="")
    space_retire.add_argument("--on")
    create = hire_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--space", required=True)
    create.add_argument("--client", required=True)
    create.add_argument("--client-kind", required=True)
    create.add_argument("--event-on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--end-time", required=True)
    create.add_argument("--guests", type=int, required=True)
    create.add_argument("--layout", default="standing")
    create.add_argument("--charity-number", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = hire_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--space")
    listing.add_argument("--client-kind")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = hire_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    hold = hire_sub.add_parser("hold")
    hold.add_argument("code")
    hold.add_argument("--hold-days", type=int, default=14)
    hold.add_argument("--on")
    addon = hire_sub.add_parser("addon")
    addon.add_argument("code")
    addon.add_argument("--kind", required=True)
    addon.add_argument("--quantity", type=int, required=True)
    addon.add_argument("--unit-cents", type=int, required=True)
    addon.add_argument("--description", default="")
    addon.add_argument("--keeper")
    addon.add_argument("--on")
    addons = hire_sub.add_parser("addons")
    addons.add_argument("code")
    duty = hire_sub.add_parser("duty-manager")
    duty.add_argument("code")
    duty.add_argument("--keeper", required=True)
    duty.add_argument("--on")
    pay = hire_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--kind", required=True)
    pay.add_argument("--amount-cents", type=int, required=True)
    pay.add_argument("--on")
    confirm = hire_sub.add_parser("confirm")
    confirm.add_argument("code")
    confirm.add_argument("--on")
    complete = hire_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--actual-guests", type=int, required=True)
    complete.add_argument("--on")
    cancel = hire_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")
    cancel.add_argument("--on")
    no_show = hire_sub.add_parser("no-show")
    no_show.add_argument("code")
    no_show.add_argument("--on")
    expire = hire_sub.add_parser("expire-holds")
    expire.add_argument("--as-of")
    due = hire_sub.add_parser("due")
    due.add_argument("--as-of")
    report = hire_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "feedback":
        if args.action == "create":
            return _one(
                feedback.create_case(
                    store,
                    actor,
                    code=args.code,
                    channel=args.channel,
                    category=args.category,
                    rating=args.rating,
                    summary=args.summary,
                    visit_on=args.visit_on,
                    reported_on=args.reported_on,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                feedback.list_cases(
                    store,
                    status=args.status,
                    category=args.category,
                    priority=args.priority,
                    exhibit_code=args.exhibit,
                    assignee_code=args.assignee,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("rating", "RATING"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("assignee_code", "ASSIGNEE"),
                    ("sla_due_on", "SLA_DUE"),
                ],
            )
        if args.action == "show":
            return _one(feedback.get_case(store, args.code, as_of=args.as_of))
        if args.action == "assign":
            return _one(
                feedback.assign_case(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action in ("triage", "start", "close"):
            target = {
                "triage": "triaged",
                "start": "in-progress",
                "close": "closed",
            }[args.action]
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    target,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "respond":
            return _one(
                feedback.respond_to_case(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    kind=args.kind,
                    body=args.body,
                    on=args.on,
                )
            )
        if args.action == "responses":
            return _rows(
                feedback.list_responses(store, args.code),
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("kind", "KIND"),
                    ("responded_on", "ON"),
                    ("body", "BODY"),
                ],
            )
        if args.action == "compensate":
            return _one(
                feedback.set_compensation(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount_cents=args.amount_cents,
                    approved_by=args.approved_by,
                    on=args.on,
                )
            )
        if args.action == "link-safety":
            return _one(
                feedback.link_safety(
                    store,
                    actor,
                    args.code,
                    incident_code=args.incident,
                    reference=args.reference,
                    on=args.on,
                )
            )
        if args.action == "resolve":
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    "resolved",
                    keeper_code=args.keeper,
                    resolution_note=args.resolution_note,
                    on=args.on,
                )
            )
        if args.action == "reopen":
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    "in-progress",
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                feedback.due_feedback(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("category", "CATEGORY"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                feedback.feedback_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "media":
        if args.action == "create":
            return _one(
                media.create_request(
                    store,
                    actor,
                    code=args.code,
                    outlet=args.outlet,
                    kind=args.kind,
                    purpose=args.purpose,
                    shoot_on=args.shoot_on,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    crew_size=args.crew_size,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    flash=args.flash,
                    night_work=args.night_work,
                    animal_interaction=args.animal_interaction,
                    drone=args.drone,
                    insurance_reference=args.insurance_reference,
                    insurance_expiry_on=args.insurance_expiry_on,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                media.list_requests(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("outlet", "OUTLET"),
                    ("kind", "KIND"),
                    ("shoot_on", "SHOOT"),
                    ("crew_size", "CREW"),
                    ("status", "STATUS"),
                    ("fee_cents", "FEE_CENTS"),
                ],
            )
        if args.action == "show":
            return _one(media.get_request(store, args.code, as_of=args.as_of))
        if args.action == "review":
            return _one(
                media.start_review(
                    store, actor, args.code, reviewer_code=args.reviewer, on=args.on
                )
            )
        if args.action == "escort":
            return _one(
                media.assign_escort(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "welfare":
            return _one(
                media.welfare_signoff(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "waive-fee":
            return _one(
                media.waive_fee(
                    store,
                    actor,
                    args.code,
                    approved_by=args.approved_by,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "insurance":
            return _one(
                media.record_insurance(
                    store,
                    actor,
                    args.code,
                    reference=args.reference,
                    expiry_on=args.expiry_on,
                    on=args.on,
                )
            )
        if args.action == "pay":
            return _one(
                media.record_payment(
                    store, actor, args.code, amount_cents=args.amount_cents, on=args.on
                )
            )
        if args.action == "approve":
            return _one(
                media.approve_request(
                    store, actor, args.code, conditions=args.conditions, on=args.on
                )
            )
        if args.action == "decline":
            return _one(
                media.decline_request(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "schedule":
            return _one(media.schedule_request(store, actor, args.code, on=args.on))
        if args.action == "complete":
            return _one(media.complete_request(store, actor, args.code, on=args.on))
        if args.action == "cancel":
            return _one(
                media.cancel_request(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "footage":
            return _one(media.record_footage(store, actor, args.code, on=args.on))
        if args.action == "publish":
            return _one(
                media.record_publication(
                    store, actor, args.code, url=args.url, on=args.on
                )
            )
        if args.action == "due":
            return _rows(
                media.due_media(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("outlet", "OUTLET"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(media.media_report(store, as_of=args.as_of, days=args.days))
    if command == "hire":
        if args.action == "space-create":
            return _one(
                venue.create_space(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    standing_capacity=args.standing_capacity,
                    seated_capacity=args.seated_capacity,
                    hourly_rate_cents=args.hourly_rate_cents,
                    exhibit_code=args.exhibit,
                    min_minutes=args.min_minutes,
                    setup_minutes=args.setup_minutes,
                    teardown_minutes=args.teardown_minutes,
                    after_hours_allowed=args.after_hours,
                    notes=args.notes,
                )
            )
        if args.action == "space-list":
            return _rows(
                venue.list_spaces(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("standing_capacity", "STANDING"),
                    ("seated_capacity", "SEATED"),
                    ("hourly_rate_cents", "RATE_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "space-show":
            return _one(venue.get_space(store, args.code))
        if args.action == "space-retire":
            return _one(
                venue.retire_space(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "create":
            return _one(
                venue.create_booking(
                    store,
                    actor,
                    code=args.code,
                    space_code=args.space,
                    client_name=args.client,
                    client_kind=args.client_kind,
                    event_on=args.event_on,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    guests=args.guests,
                    layout=args.layout,
                    charity_number=args.charity_number,
                    contact_email=args.contact_email,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                venue.list_bookings(
                    store,
                    status=args.status,
                    space_code=args.space,
                    client_kind=args.client_kind,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("space_code", "SPACE"),
                    ("client_name", "CLIENT"),
                    ("event_on", "EVENT"),
                    ("start_time", "START"),
                    ("guests", "GUESTS"),
                    ("status", "STATUS"),
                    ("total_cents", "TOTAL_CENTS"),
                ],
            )
        if args.action == "show":
            return _one(venue.get_booking(store, args.code, as_of=args.as_of))
        if args.action == "hold":
            return _one(
                venue.hold_booking(
                    store, actor, args.code, hold_days=args.hold_days, on=args.on
                )
            )
        if args.action == "addon":
            return _one(
                venue.add_addon(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    quantity=args.quantity,
                    unit_cents=args.unit_cents,
                    description=args.description,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "addons":
            return _rows(
                venue.list_addons(store, args.code),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("quantity", "QTY"),
                    ("unit_cents", "UNIT_CENTS"),
                    ("total_cents", "TOTAL_CENTS"),
                    ("keeper_code", "KEEPER"),
                ],
            )
        if args.action == "duty-manager":
            return _one(
                venue.set_duty_manager(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "pay":
            return _one(
                venue.record_payment(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount_cents=args.amount_cents,
                    on=args.on,
                )
            )
        if args.action == "confirm":
            return _one(venue.confirm_booking(store, actor, args.code, on=args.on))
        if args.action == "complete":
            return _one(
                venue.complete_booking(
                    store,
                    actor,
                    args.code,
                    actual_guests=args.actual_guests,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                venue.cancel_booking(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "no-show":
            return _one(venue.mark_no_show(store, actor, args.code, on=args.on))
        if args.action == "expire-holds":
            return _rows(
                venue.expire_holds(store, actor, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("space_code", "SPACE"),
                    ("event_on", "EVENT"),
                    ("refund_cents", "REFUND_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "due":
            return _rows(
                venue.due_hire(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("space_code", "SPACE"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(venue.hire_report(store, as_of=args.as_of, days=args.days))
    return None
