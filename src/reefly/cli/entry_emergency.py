"""Timed-entry and emergency commands."""

from __future__ import annotations

import argparse

from reefly import (
    emergency,
    timed_entry,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.errors import NotFoundError
from reefly.store import Store


def register(sub: SubParsers) -> None:
    timed_cmd = sub.add_parser(
        "timed-entry", help="timed-entry slots, reservations and waitlists"
    )
    te_sub = timed_cmd.add_subparsers(dest="action", required=True)
    slot_create = te_sub.add_parser("slot-create")
    slot_create.add_argument("code")
    slot_create.add_argument("--date", required=True)
    slot_create.add_argument("--start-time", required=True)
    slot_create.add_argument("--end-time", required=True)
    slot_create.add_argument("--capacity", type=int, required=True)
    slot_create.add_argument("--exhibit")
    slot_create.add_argument("--member-reserve-percent", type=int, default=0)
    slot_create.add_argument("--notes", default="")
    slot_generate = te_sub.add_parser("slot-generate")
    slot_generate.add_argument("code_prefix")
    slot_generate.add_argument("--date", required=True)
    slot_generate.add_argument("--first-start", required=True)
    slot_generate.add_argument("--last-start", required=True)
    slot_generate.add_argument("--interval-minutes", type=int, default=60)
    slot_generate.add_argument("--duration-minutes", type=int, default=60)
    slot_generate.add_argument("--capacity", type=int, required=True)
    slot_generate.add_argument("--exhibit")
    slot_generate.add_argument("--member-reserve-percent", type=int, default=0)
    slots = te_sub.add_parser("slots")
    slots.add_argument("--date")
    slots.add_argument("--exhibit")
    slots.add_argument("--status")
    slot_show = te_sub.add_parser("slot-show")
    slot_show.add_argument("code")
    slot_status = te_sub.add_parser("slot-status")
    slot_status.add_argument("code")
    slot_status.add_argument("status")
    slot_status.add_argument("--reason", default="")
    reserve = te_sub.add_parser("reserve")
    reserve.add_argument("code")
    reserve.add_argument("--slot", required=True)
    reserve.add_argument("--kind", required=True)
    reserve.add_argument("--party-size", type=int, default=1)
    reserve.add_argument("--sale", type=int)
    reserve.add_argument("--member")
    reserve.add_argument("--group")
    reserve.add_argument("--contact-name", default="")
    reserve.add_argument("--reason", default="")
    reserve.add_argument("--waitlist", action="store_true")
    reserve.add_argument("--reserved-on")
    reserve.add_argument("--notes", default="")
    reservations = te_sub.add_parser("reservations")
    reservations.add_argument("--slot")
    reservations.add_argument("--date")
    reservations.add_argument("--status")
    reservations.add_argument("--kind")
    reservation_show = te_sub.add_parser("reservation-show")
    reservation_show.add_argument("code")
    reservation_cancel = te_sub.add_parser("cancel")
    reservation_cancel.add_argument("code")
    reservation_cancel.add_argument("--reason", default="")
    reservation_cancel.add_argument("--on")
    check_in = te_sub.add_parser("check-in")
    check_in.add_argument("code")
    check_in.add_argument("--on")
    check_in.add_argument("--at-time")
    check_in.add_argument("--party-size", type=int)
    no_shows = te_sub.add_parser("no-shows")
    no_shows.add_argument("--as-of")
    no_shows.add_argument("--at-time")
    report = te_sub.add_parser("report")
    report.add_argument("--from-date")
    report.add_argument("--to-date")

    emergency_cmd = sub.add_parser(
        "emergency", help="life-support emergency playbooks and response"
    )
    em_sub = emergency_cmd.add_subparsers(dest="action", required=True)
    playbook_create = em_sub.add_parser("playbook-create")
    playbook_create.add_argument("code")
    playbook_create.add_argument("--name", required=True)
    playbook_create.add_argument("--trigger", required=True)
    playbook_create.add_argument("--severity", default="high")
    playbook_create.add_argument("--response-target-minutes", type=int, default=60)
    playbook_create.add_argument("--review-interval-days", type=int, default=180)
    playbook_create.add_argument("--tank")
    playbook_create.add_argument("--exhibit")
    playbook_create.add_argument("--last-reviewed-on")
    playbook_create.add_argument("--notes", default="")
    playbooks = em_sub.add_parser("playbooks")
    playbooks.add_argument("--trigger")
    playbooks.add_argument("--status")
    playbooks.add_argument("--review-due", action="store_true")
    playbooks.add_argument("--as-of")
    playbook_show = em_sub.add_parser("playbook-show")
    playbook_show.add_argument("code")
    playbook_show.add_argument("--as-of")
    step_add = em_sub.add_parser("step-add")
    step_add.add_argument("playbook")
    step_add.add_argument("--seq", type=int, required=True)
    step_add.add_argument("--title", required=True)
    step_add.add_argument("--role", default="keeper")
    step_add.add_argument("--due-minutes", type=int, default=30)
    step_add.add_argument("--critical", action="store_true")
    step_add.add_argument("--notes", default="")
    playbook_review = em_sub.add_parser("playbook-review")
    playbook_review.add_argument("code")
    playbook_review.add_argument("--on")
    playbook_review.add_argument("--notes", default="")
    playbook_retire = em_sub.add_parser("playbook-retire")
    playbook_retire.add_argument("code")
    playbook_retire.add_argument("--reason", default="")
    match = em_sub.add_parser("match")
    match.add_argument("--trigger", required=True)
    match.add_argument("--tank")
    declare = em_sub.add_parser("declare")
    declare.add_argument("code")
    declare.add_argument("--trigger", required=True)
    declare.add_argument("--tank")
    declare.add_argument("--equipment")
    declare.add_argument("--playbook")
    declare.add_argument("--incident", type=int)
    declare.add_argument("--severity")
    declare.add_argument("--on")
    declare.add_argument("--at-time")
    declare.add_argument("--summary", default="")
    declare.add_argument("--keep-equipment-running", action="store_true")
    events = em_sub.add_parser("events")
    events.add_argument("--status")
    events.add_argument("--tank")
    events.add_argument("--trigger")
    event_show = em_sub.add_parser("show")
    event_show.add_argument("code")
    respond = em_sub.add_parser("respond")
    respond.add_argument("code")
    respond.add_argument("--notes", default="")
    escalate = em_sub.add_parser("escalate")
    escalate.add_argument("code")
    escalate.add_argument("--reason", required=True)
    step_done = em_sub.add_parser("step-done")
    step_done.add_argument("event")
    step_done.add_argument("step_id", type=int)
    step_done.add_argument("--skip", action="store_true")
    step_done.add_argument("--reason", default="")
    step_done.add_argument("--on")
    step_done.add_argument("--at-time")
    step_done.add_argument("--notes", default="")
    steps = em_sub.add_parser("steps")
    steps.add_argument("event")
    overdue = em_sub.add_parser("overdue-steps")
    overdue.add_argument("--as-of")
    overdue.add_argument("--at-time")
    stabilise = em_sub.add_parser("stabilise")
    stabilise.add_argument("code")
    stabilise.add_argument("--on")
    stabilise.add_argument("--at-time")
    stabilise.add_argument("--notes", default="")
    recover = em_sub.add_parser("recover")
    recover.add_argument("code")
    recover.add_argument("--on")
    recover.add_argument("--at-time")
    recover.add_argument("--restore-equipment", action="store_true")
    recover.add_argument("--override-reason", default="")
    recover.add_argument("--notes", default="")
    impact = em_sub.add_parser("impact")
    impact.add_argument("event")
    impact.add_argument("specimen")
    impact.add_argument("--outcome", required=True)
    impact.add_argument("--destination-tank")
    impact.add_argument("--on")
    impact.add_argument("--notes", default="")
    impacts = em_sub.add_parser("impacts")
    impacts.add_argument("event")
    action_add = em_sub.add_parser("action-add")
    action_add.add_argument("event")
    action_add.add_argument("--title", required=True)
    action_add.add_argument("--due-on", required=True)
    action_add.add_argument("--owner-keeper")
    action_add.add_argument("--owner-name", default="")
    action_add.add_argument("--notes", default="")
    actions = em_sub.add_parser("actions")
    actions.add_argument("--event")
    actions.add_argument("--status")
    actions.add_argument("--overdue-as-of")
    action_status = em_sub.add_parser("action-status")
    action_status.add_argument("action_id", type=int)
    action_status.add_argument("status")
    action_status.add_argument("--on")
    action_status.add_argument("--notes", default="")
    close = em_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--review-summary", required=True)
    close.add_argument("--on")
    report = em_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "timed-entry":
        if args.action == "slot-create":
            return _one(
                timed_entry.create_slot(
                    store,
                    actor,
                    code=args.code,
                    slot_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    capacity=args.capacity,
                    exhibit_code=args.exhibit,
                    member_reserve_percent=args.member_reserve_percent,
                    notes=args.notes,
                )
            )
        if args.action == "slot-generate":
            return _rows(
                timed_entry.generate_slots(
                    store,
                    actor,
                    code_prefix=args.code_prefix,
                    slot_date=args.date,
                    first_start=args.first_start,
                    last_start=args.last_start,
                    interval_minutes=args.interval_minutes,
                    duration_minutes=args.duration_minutes,
                    capacity=args.capacity,
                    exhibit_code=args.exhibit,
                    member_reserve_percent=args.member_reserve_percent,
                ),
                [
                    ("code", "CODE"),
                    ("slot_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("capacity", "CAPACITY"),
                    ("places_left", "LEFT"),
                ],
            )
        if args.action == "slots":
            return _rows(
                timed_entry.list_slots(
                    store,
                    slot_date=args.date,
                    exhibit_code=args.exhibit,
                    status=args.status,
                ),
                [
                    ("code", "CODE"),
                    ("slot_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("exhibit_code", "EXHIBIT"),
                    ("capacity", "CAPACITY"),
                    ("reserved_party", "RESERVED"),
                    ("places_left", "LEFT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "slot-show":
            return _one(timed_entry.get_slot(store, args.code))
        if args.action == "slot-status":
            return _one(
                timed_entry.set_slot_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "reserve":
            return _one(
                timed_entry.reserve(
                    store,
                    actor,
                    code=args.code,
                    slot_code=args.slot,
                    kind=args.kind,
                    party_size=args.party_size,
                    sale_id=args.sale,
                    member_code=args.member,
                    group_code=args.group,
                    contact_name=args.contact_name,
                    reason=args.reason,
                    waitlist=args.waitlist,
                    reserved_on=args.reserved_on,
                    notes=args.notes,
                )
            )
        if args.action == "reservations":
            return _rows(
                timed_entry.list_reservations(
                    store,
                    slot_code=args.slot,
                    slot_date=args.date,
                    status=args.status,
                    kind=args.kind,
                ),
                [
                    ("code", "CODE"),
                    ("slot_code", "SLOT"),
                    ("slot_date", "DATE"),
                    ("slot_start_time", "START"),
                    ("kind", "KIND"),
                    ("party_size", "PARTY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "reservation-show":
            return _one(timed_entry.get_reservation(store, args.code))
        if args.action == "cancel":
            return _one(
                timed_entry.cancel_reservation(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "check-in":
            return _one(
                timed_entry.check_in(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    party_size=args.party_size,
                )
            )
        if args.action == "no-shows":
            return _one(
                timed_entry.mark_no_shows(
                    store, actor, as_of=args.as_of, at_time=args.at_time
                )
            )
        if args.action == "report":
            return _one(
                timed_entry.timed_entry_report(
                    store, from_date=args.from_date, to_date=args.to_date
                )
            )
    if command == "emergency":
        if args.action == "playbook-create":
            return _one(
                emergency.create_playbook(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    trigger_kind=args.trigger,
                    severity=args.severity,
                    response_target_minutes=args.response_target_minutes,
                    review_interval_days=args.review_interval_days,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    last_reviewed_on=args.last_reviewed_on,
                    notes=args.notes,
                )
            )
        if args.action == "playbooks":
            return _rows(
                emergency.list_playbooks(
                    store,
                    trigger_kind=args.trigger,
                    status=args.status,
                    review_due=args.review_due,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("trigger_kind", "TRIGGER"),
                    ("severity", "SEVERITY"),
                    ("step_count", "STEPS"),
                    ("next_review_on", "REVIEW_BY"),
                    ("review_due", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "playbook-show":
            return _one(emergency.get_playbook(store, args.code, as_of=args.as_of))
        if args.action == "step-add":
            return _one(
                emergency.add_step(
                    store,
                    actor,
                    args.playbook,
                    seq=args.seq,
                    title=args.title,
                    role=args.role,
                    due_minutes=args.due_minutes,
                    critical=args.critical,
                    notes=args.notes,
                )
            )
        if args.action == "playbook-review":
            return _one(
                emergency.review_playbook(
                    store, actor, args.code, on=args.on, notes=args.notes
                )
            )
        if args.action == "playbook-retire":
            return _one(
                emergency.retire_playbook(store, actor, args.code, reason=args.reason)
            )
        if args.action == "match":
            matched = emergency.matching_playbook(
                store, trigger_kind=args.trigger, tank_code=args.tank
            )
            if matched is None:
                raise NotFoundError(
                    f"no active playbook matches {args.trigger}",
                    code="playbook_not_found",
                )
            return _one(matched)
        if args.action == "declare":
            return _one(
                emergency.declare(
                    store,
                    actor,
                    code=args.code,
                    trigger_kind=args.trigger,
                    tank_code=args.tank,
                    equipment_code=args.equipment,
                    playbook_code=args.playbook,
                    incident_id=args.incident,
                    severity=args.severity,
                    declared_on=args.on,
                    declared_time=args.at_time,
                    summary=args.summary,
                    mark_equipment_down=not args.keep_equipment_running,
                )
            )
        if args.action == "events":
            return _rows(
                emergency.list_events(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    trigger_kind=args.trigger,
                ),
                [
                    ("code", "CODE"),
                    ("trigger_kind", "TRIGGER"),
                    ("tank_code", "TANK"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("escalation_level", "ESC"),
                    ("animals_at_risk", "AT_RISK"),
                    ("declared_on", "DECLARED"),
                ],
            )
        if args.action == "show":
            return _one(emergency.get_event(store, args.code))
        if args.action == "respond":
            return _one(emergency.respond(store, actor, args.code, notes=args.notes))
        if args.action == "escalate":
            return _one(emergency.escalate(store, actor, args.code, reason=args.reason))
        if args.action == "step-done":
            return _one(
                emergency.complete_step(
                    store,
                    actor,
                    args.event,
                    args.step_id,
                    skip=args.skip,
                    reason=args.reason,
                    on=args.on,
                    at_time=args.at_time,
                    notes=args.notes,
                )
            )
        if args.action == "steps":
            return _rows(
                emergency.list_step_completions(store, args.event),
                [
                    ("step_seq", "SEQ"),
                    ("step_title", "TITLE"),
                    ("outcome", "OUTCOME"),
                    ("completed_by", "BY"),
                    ("completed_on", "ON"),
                    ("completed_time", "AT"),
                ],
            )
        if args.action == "overdue-steps":
            return _rows(
                emergency.overdue_steps(store, as_of=args.as_of, at_time=args.at_time),
                [
                    ("event_code", "EVENT"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("role", "ROLE"),
                    ("minutes_overdue", "OVERDUE_MIN"),
                    ("critical", "CRITICAL"),
                ],
            )
        if args.action == "stabilise":
            return _one(
                emergency.stabilise(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    notes=args.notes,
                )
            )
        if args.action == "recover":
            return _one(
                emergency.recover(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    restore_equipment=args.restore_equipment,
                    override_reason=args.override_reason,
                    notes=args.notes,
                )
            )
        if args.action == "impact":
            return _one(
                emergency.assess_impact(
                    store,
                    actor,
                    args.event,
                    args.specimen,
                    outcome=args.outcome,
                    destination_tank_code=args.destination_tank,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "impacts":
            return _rows(
                emergency.list_impacts(store, args.event),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("outcome", "OUTCOME"),
                    ("destination_tank_code", "TO"),
                    ("assessed_by", "BY"),
                    ("assessed_on", "ON"),
                ],
            )
        if args.action == "action-add":
            return _one(
                emergency.add_review_action(
                    store,
                    actor,
                    args.event,
                    title=args.title,
                    due_on=args.due_on,
                    owner_keeper_code=args.owner_keeper,
                    owner_name=args.owner_name,
                    notes=args.notes,
                )
            )
        if args.action == "actions":
            return _rows(
                emergency.list_review_actions(
                    store,
                    event_code=args.event,
                    status=args.status,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("event_code", "EVENT"),
                    ("title", "TITLE"),
                    ("owner_keeper_code", "KEEPER"),
                    ("owner_name", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "action-status":
            return _one(
                emergency.set_review_action_status(
                    store,
                    actor,
                    args.action_id,
                    args.status,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "close":
            return _one(
                emergency.close(
                    store,
                    actor,
                    args.code,
                    review_summary=args.review_summary,
                    on=args.on,
                )
            )
        if args.action == "report":
            return _one(emergency.emergency_report(store, as_of=args.as_of))
    return None
