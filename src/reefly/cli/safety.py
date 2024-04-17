"""Incident, drill, hazard and safety commands."""

from __future__ import annotations

import argparse

from reefly import (
    safety,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    incident = sub.add_parser("incident", help="safety incidents")
    incident_sub = incident.add_subparsers(dest="action", required=True)
    create = incident_sub.add_parser("report")
    create.add_argument("--kind", required=True)
    create.add_argument("--severity", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--description", default="")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--specimen")
    create.add_argument("--equipment")
    create.add_argument("--on")
    create.add_argument("--time", default="")
    create.add_argument("--animals-affected", type=int, default=0)
    create.add_argument("--people-affected", type=int, default=0)
    create.add_argument("--estimated-cost")
    create.add_argument("--regulatory", action="store_true")
    create.add_argument("--follow-up-due-on")
    create.add_argument("--notes", default="")
    listing = incident_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--severity")
    listing.add_argument("--exhibit")
    listing.add_argument("--tank")
    listing.add_argument("--open", action="store_true", dest="open_only")
    listing.add_argument("--as-of")
    show = incident_sub.add_parser("show")
    show.add_argument("incident_id", type=int)
    contain = incident_sub.add_parser("contain")
    contain.add_argument("incident_id", type=int)
    contain.add_argument("--containment", required=True)
    contain.add_argument("--on")
    investigate = incident_sub.add_parser("investigate")
    investigate.add_argument("incident_id", type=int)
    investigate.add_argument("--note", default="")
    investigate.add_argument("--on")
    resolve = incident_sub.add_parser("resolve")
    resolve.add_argument("incident_id", type=int)
    resolve.add_argument("--root-cause", required=True)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--estimated-cost")
    resolve.add_argument("--on")
    regulatory = incident_sub.add_parser("regulatory")
    regulatory.add_argument("incident_id", type=int)
    regulatory.add_argument("--on")
    close = incident_sub.add_parser("close")
    close.add_argument("incident_id", type=int)
    close.add_argument("--note", default="")
    close.add_argument("--on")
    action_add = incident_sub.add_parser("action-add")
    action_add.add_argument("incident_id", type=int)
    action_add.add_argument("--title", required=True)
    action_add.add_argument("--due-on", required=True)
    action_add.add_argument("--owner-keeper")
    action_add.add_argument("--owner-name", default="")
    actions = incident_sub.add_parser("actions")
    actions.add_argument("--incident", type=int)
    actions.add_argument("--status")
    actions.add_argument("--owner-keeper")
    actions.add_argument("--overdue-as-of")
    for verb in ("action-start", "action-done", "action-cancel"):
        cmd = incident_sub.add_parser(verb)
        cmd.add_argument("action_id", type=int)
        cmd.add_argument("--note", default="")
        cmd.add_argument("--on")
    overdue = incident_sub.add_parser("overdue")
    overdue.add_argument("--as-of")

    drill = sub.add_parser("drill", help="safety drills")
    drill_sub = drill.add_subparsers(dest="action", required=True)
    schedule = drill_sub.add_parser("schedule")
    schedule.add_argument("--kind", required=True)
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--exhibit")
    schedule.add_argument("--notes", default="")
    listing = drill_sub.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--exhibit")
    show = drill_sub.add_parser("show")
    show.add_argument("drill_id", type=int)
    complete = drill_sub.add_parser("complete")
    complete.add_argument("drill_id", type=int)
    complete.add_argument("--result", required=True)
    complete.add_argument("--participants", type=int, default=0)
    complete.add_argument("--duration-minutes", type=int)
    complete.add_argument("--findings", default="")
    complete.add_argument("--on")
    cancel = drill_sub.add_parser("cancel")
    cancel.add_argument("drill_id", type=int)
    cancel.add_argument("--reason", required=True)
    compliance_cmd = drill_sub.add_parser("compliance")
    compliance_cmd.add_argument("--as-of")

    hazard = sub.add_parser("hazard", help="hazard register")
    hazard_sub = hazard.add_subparsers(dest="action", required=True)
    create = hazard_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--category", required=True)
    create.add_argument("--description", required=True)
    create.add_argument("--likelihood", type=int, required=True)
    create.add_argument("--severity", type=int, required=True)
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--controls", default="")
    create.add_argument("--owner-keeper")
    create.add_argument("--on")
    create.add_argument("--review-due-on")
    create.add_argument("--notes", default="")
    listing = hazard_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--exhibit")
    listing.add_argument("--band")
    listing.add_argument("--as-of")
    show = hazard_sub.add_parser("show")
    show.add_argument("code")
    review = hazard_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--residual-likelihood", type=int, required=True)
    review.add_argument("--residual-severity", type=int, required=True)
    review.add_argument("--controls", default="")
    review.add_argument("--on")
    review.add_argument("--review-due-on")
    close = hazard_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--reason", required=True)
    close.add_argument("--on")

    safety_cmd = sub.add_parser("safety", help="safety reports")
    safety_sub = safety_cmd.add_subparsers(dest="action", required=True)
    report = safety_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")
    overdue = safety_sub.add_parser("overdue")
    overdue.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "incident":
        if args.action == "report":
            return _one(
                safety.report_incident(
                    store,
                    actor,
                    kind=args.kind,
                    severity=args.severity,
                    title=args.title,
                    description=args.description,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    specimen_code=args.specimen,
                    equipment_code=args.equipment,
                    occurred_on=args.on,
                    occurred_time=args.time,
                    animals_affected=args.animals_affected,
                    people_affected=args.people_affected,
                    estimated_cost=args.estimated_cost,
                    regulatory=args.regulatory,
                    follow_up_due_on=args.follow_up_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_incidents(
                    store,
                    status=args.status,
                    kind=args.kind,
                    severity=args.severity,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    open_only=args.open_only,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("occurred_on", "OCCURRED"),
                    ("title", "TITLE"),
                    ("containment_overdue", "CONTAIN_OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_incident(store, args.incident_id))
        if args.action == "contain":
            return _one(
                safety.contain_incident(
                    store,
                    actor,
                    args.incident_id,
                    containment=args.containment,
                    on=args.on,
                )
            )
        if args.action == "investigate":
            return _one(
                safety.investigate_incident(
                    store, actor, args.incident_id, note=args.note, on=args.on
                )
            )
        if args.action == "resolve":
            return _one(
                safety.resolve_incident(
                    store,
                    actor,
                    args.incident_id,
                    root_cause=args.root_cause,
                    resolution=args.resolution,
                    estimated_cost=args.estimated_cost,
                    on=args.on,
                )
            )
        if args.action == "regulatory":
            return _one(
                safety.record_regulatory_report(
                    store, actor, args.incident_id, on=args.on
                )
            )
        if args.action == "close":
            return _one(
                safety.close_incident(
                    store, actor, args.incident_id, note=args.note, on=args.on
                )
            )
        if args.action == "action-add":
            return _one(
                safety.add_action(
                    store,
                    actor,
                    args.incident_id,
                    title=args.title,
                    due_on=args.due_on,
                    owner_keeper_code=args.owner_keeper,
                    owner_name=args.owner_name,
                )
            )
        if args.action == "actions":
            return _rows(
                safety.list_actions(
                    store,
                    incident_id=args.incident,
                    status=args.status,
                    owner_keeper_code=args.owner_keeper,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("incident_code", "INCIDENT"),
                    ("title", "TITLE"),
                    ("owner_name", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action in ("action-start", "action-done", "action-cancel"):
            target = {
                "action-start": "in-progress",
                "action-done": "done",
                "action-cancel": "cancelled",
            }[args.action]
            return _one(
                safety.set_action_status(
                    store, actor, args.action_id, target, note=args.note, on=args.on
                )
            )
        if args.action == "overdue":
            return _one(safety.overdue_safety(store, as_of=args.as_of))
    if command == "drill":
        if args.action == "schedule":
            return _one(
                safety.schedule_drill(
                    store,
                    actor,
                    kind=args.kind,
                    scheduled_on=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_drills(
                    store, kind=args.kind, status=args.status, exhibit_code=args.exhibit
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("scheduled_on", "SCHEDULED"),
                    ("status", "STATUS"),
                    ("result", "RESULT"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_drill(store, args.drill_id))
        if args.action == "complete":
            return _one(
                safety.complete_drill(
                    store,
                    actor,
                    args.drill_id,
                    result=args.result,
                    participants=args.participants,
                    duration_minutes=args.duration_minutes,
                    findings=args.findings,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                safety.cancel_drill(store, actor, args.drill_id, reason=args.reason)
            )
        if args.action == "compliance":
            return _rows(
                safety.drill_compliance(store, as_of=args.as_of),
                [
                    ("kind", "KIND"),
                    ("cadence_days", "CADENCE_D"),
                    ("last_completed_on", "LAST"),
                    ("last_result", "RESULT"),
                    ("next_due_on", "NEXT_DUE"),
                    ("next_scheduled_on", "SCHEDULED"),
                    ("overdue", "OVERDUE"),
                ],
            )
    if command == "hazard":
        if args.action == "create":
            return _one(
                safety.create_hazard(
                    store,
                    actor,
                    code=args.code,
                    category=args.category,
                    description=args.description,
                    likelihood=args.likelihood,
                    severity=args.severity,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    controls=args.controls,
                    owner_keeper_code=args.owner_keeper,
                    identified_on=args.on,
                    review_due_on=args.review_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_hazards(
                    store,
                    status=args.status,
                    category=args.category,
                    exhibit_code=args.exhibit,
                    band=args.band,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("risk_score", "SCORE"),
                    ("risk_band", "BAND"),
                    ("residual_score", "RESIDUAL"),
                    ("status", "STATUS"),
                    ("review_due_on", "REVIEW_DUE"),
                    ("review_overdue", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_hazard(store, args.code))
        if args.action == "review":
            return _one(
                safety.review_hazard(
                    store,
                    actor,
                    args.code,
                    residual_likelihood=args.residual_likelihood,
                    residual_severity=args.residual_severity,
                    controls=args.controls,
                    on=args.on,
                    review_due_on=args.review_due_on,
                )
            )
        if args.action == "close":
            return _one(
                safety.close_hazard(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
    if command == "safety":
        if args.action == "report":
            return _one(
                safety.safety_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
        if args.action == "overdue":
            return _one(safety.overdue_safety(store, as_of=args.as_of))
    return None
