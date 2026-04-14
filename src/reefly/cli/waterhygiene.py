"""Building water-hygiene commands."""

from __future__ import annotations

import argparse

from reefly import waterhygiene
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "hygiene", help="building water outlets, flushing and Legionella"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    outlet = cmd_sub.add_parser("outlet-create")
    outlet.add_argument("code")
    outlet.add_argument("--kind", choices=waterhygiene.OUTLET_KINDS, required=True)
    outlet.add_argument("--supply", choices=waterhygiene.SUPPLIES, required=True)
    outlet.add_argument("--location", required=True)
    outlet.add_argument("--exhibit")
    outlet.add_argument("--sentinel", action="store_true")
    outlet.add_argument("--flush-interval-days", type=int, default=7)
    outlet.add_argument("--installed-on")
    outlet.add_argument("--notes", default="")
    outlets = cmd_sub.add_parser("outlets")
    outlets.add_argument("--status")
    outlets.add_argument("--exhibit")
    outlets.add_argument("--sentinel", action="store_true")
    outlets.add_argument("--as-of")
    show = cmd_sub.add_parser("outlet-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    status = cmd_sub.add_parser("outlet-status")
    status.add_argument("code")
    status.add_argument("new_status", choices=waterhygiene.OUTLET_STATUSES)
    status.add_argument("--on")
    status.add_argument("--reason", default="")
    flush = cmd_sub.add_parser("flush")
    flush.add_argument("outlet_code")
    flush.add_argument("--flushed-by", required=True)
    flush.add_argument("--duration-minutes", type=float, required=True)
    flush.add_argument("--flushed-on")
    flush.add_argument("--notes", default="")
    temp = cmd_sub.add_parser("temp-check")
    temp.add_argument("outlet_code")
    temp.add_argument("--checked-by", required=True)
    temp.add_argument("--temp-c", type=float, required=True)
    temp.add_argument("--seconds-to-temp", type=int, default=0)
    temp.add_argument("--checked-on")
    temp.add_argument("--notes", default="")
    sample = cmd_sub.add_parser("sample")
    sample.add_argument("outlet_code")
    sample.add_argument("--legionella-cfu", type=int, required=True)
    sample.add_argument("--sampled-on")
    sample.add_argument("--lab-reference", default="")
    sample.add_argument("--sampled-by", default="")
    sample.add_argument("--notes", default="")
    actions = cmd_sub.add_parser("actions")
    actions.add_argument("--outlet")
    actions.add_argument("--status")
    actions.add_argument("--as-of")
    complete = cmd_sub.add_parser("action-complete")
    complete.add_argument("action_id", type=int)
    complete.add_argument("--completed-by", required=True)
    complete.add_argument("--evidence", required=True)
    complete.add_argument("--completed-on")
    complete.add_argument("--cost")
    cancel = cmd_sub.add_parser("action-cancel")
    cancel.add_argument("action_id", type=int)
    cancel.add_argument("--reason", required=True)
    assess = cmd_sub.add_parser("assess")
    assess.add_argument("code")
    assess.add_argument("--area", required=True)
    assess.add_argument("--assessor", required=True)
    assess.add_argument(
        "--risk-rating", choices=waterhygiene.RISK_RATINGS, required=True
    )
    assess.add_argument("--assessed-on")
    assess.add_argument("--exhibit")
    assess.add_argument("--findings", default="")
    assess.add_argument("--notes", default="")
    assessments = cmd_sub.add_parser("assessments")
    assessments.add_argument("--status")
    assessments.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "hygiene":
        return None
    if args.action == "outlet-create":
        return _one(
            waterhygiene.create_outlet(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                supply=args.supply,
                location=args.location,
                exhibit_code=args.exhibit,
                sentinel=args.sentinel,
                flush_interval_days=args.flush_interval_days,
                installed_on=args.installed_on,
                notes=args.notes,
            )
        )
    if args.action == "outlets":
        return _rows(
            waterhygiene.list_outlets(
                store,
                status=args.status,
                exhibit_code=args.exhibit,
                sentinel=True if args.sentinel else None,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("supply", "SUPPLY"),
                ("location", "LOCATION"),
                ("status", "STATUS"),
                ("flush_due_on", "FLUSH_DUE"),
            ],
        )
    if args.action == "outlet-show":
        return _one(waterhygiene.get_outlet(store, args.code, as_of=args.as_of))
    if args.action == "outlet-status":
        return _one(
            waterhygiene.set_outlet_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                on=args.on,
                reason=args.reason,
            )
        )
    if args.action == "flush":
        return _one(
            waterhygiene.record_flush(
                store,
                actor,
                args.outlet_code,
                flushed_by=args.flushed_by,
                duration_minutes=args.duration_minutes,
                flushed_on=args.flushed_on,
                notes=args.notes,
            )
        )
    if args.action == "temp-check":
        return _one(
            waterhygiene.record_temp_check(
                store,
                actor,
                args.outlet_code,
                checked_by=args.checked_by,
                temp_c=args.temp_c,
                seconds_to_temp=args.seconds_to_temp,
                checked_on=args.checked_on,
                notes=args.notes,
            )
        )
    if args.action == "sample":
        return _one(
            waterhygiene.record_sample(
                store,
                actor,
                args.outlet_code,
                legionella_cfu=args.legionella_cfu,
                sampled_on=args.sampled_on,
                lab_reference=args.lab_reference,
                sampled_by=args.sampled_by,
                notes=args.notes,
            )
        )
    if args.action == "actions":
        return _rows(
            waterhygiene.list_actions(
                store,
                outlet_code=args.outlet,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("id", "ID"),
                ("outlet_code", "OUTLET"),
                ("kind", "KIND"),
                ("severity", "SEVERITY"),
                ("due_on", "DUE"),
                ("days_overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "action-complete":
        return _one(
            waterhygiene.complete_action(
                store,
                actor,
                args.action_id,
                completed_by=args.completed_by,
                evidence=args.evidence,
                completed_on=args.completed_on,
                cost=args.cost,
            )
        )
    if args.action == "action-cancel":
        return _one(
            waterhygiene.cancel_action(store, actor, args.action_id, reason=args.reason)
        )
    if args.action == "assess":
        return _one(
            waterhygiene.record_risk_assessment(
                store,
                actor,
                code=args.code,
                area=args.area,
                assessor=args.assessor,
                risk_rating=args.risk_rating,
                assessed_on=args.assessed_on,
                exhibit_code=args.exhibit,
                findings=args.findings,
                notes=args.notes,
            )
        )
    if args.action == "assessments":
        return _rows(
            waterhygiene.list_assessments(store, status=args.status, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("area", "AREA"),
                ("risk_rating", "RISK"),
                ("next_review_on", "REVIEW_BY"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "due":
        return _one(waterhygiene.hygiene_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(waterhygiene.hygiene_report(store, as_of=args.as_of))
    return None
