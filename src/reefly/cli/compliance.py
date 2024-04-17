"""Permit, inspection, finding and compliance commands."""

from __future__ import annotations

import argparse

from reefly import (
    compliance,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store
from reefly.values import today_iso


def register(sub: SubParsers) -> None:
    permit = sub.add_parser("permit", help="permits and licences")
    permit_sub = permit.add_subparsers(dest="action", required=True)
    create = permit_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--authority", required=True)
    create.add_argument("--reference", required=True)
    create.add_argument("--issued-on", required=True)
    create.add_argument("--expires-on", required=True)
    create.add_argument("--exhibit")
    create.add_argument("--renewal-lead-days", type=int, default=60)
    create.add_argument("--notes", default="")
    listing = permit_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = permit_sub.add_parser("show")
    show.add_argument("code")
    status = permit_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    renew = permit_sub.add_parser("renew")
    renew.add_argument("code")
    renew.add_argument("--expires-on", required=True)
    renew.add_argument("--reference")
    expiring = permit_sub.add_parser("expiring")
    expiring.add_argument("--as-of")
    expire = permit_sub.add_parser("expire-lapsed")
    expire.add_argument("--as-of")

    inspection = sub.add_parser("inspection", help="inspections and audits")
    inspection_sub = inspection.add_subparsers(dest="action", required=True)
    schedule = inspection_sub.add_parser("schedule")
    schedule.add_argument("--kind", required=True)
    schedule.add_argument("--inspector", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--organisation", default="")
    schedule.add_argument("--exhibit")
    schedule.add_argument("--permit")
    schedule.add_argument("--notes", default="")
    listing = inspection_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--due-before")
    show = inspection_sub.add_parser("show")
    show.add_argument("inspection_id", type=int)
    start = inspection_sub.add_parser("start")
    start.add_argument("inspection_id", type=int)
    complete = inspection_sub.add_parser("complete")
    complete.add_argument("inspection_id", type=int)
    complete.add_argument("--result", required=True)
    complete.add_argument("--on")
    complete.add_argument("--score", type=float)
    complete.add_argument("--summary", default="")
    cancel = inspection_sub.add_parser("cancel")
    cancel.add_argument("inspection_id", type=int)
    cancel.add_argument("--reason", required=True)

    finding = sub.add_parser("finding", help="inspection findings")
    finding_sub = finding.add_subparsers(dest="action", required=True)
    add = finding_sub.add_parser("add")
    add.add_argument("inspection_id", type=int)
    add.add_argument("--severity", required=True)
    add.add_argument("--area", required=True)
    add.add_argument("--description", required=True)
    add.add_argument("--tank")
    add.add_argument("--due-on")
    add.add_argument("--raised-on")
    listing = finding_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--severity")
    listing.add_argument("--inspection", type=int)
    overdue = finding_sub.add_parser("overdue")
    overdue.add_argument("--as-of")
    show = finding_sub.add_parser("show")
    show.add_argument("finding_id", type=int)
    correct = finding_sub.add_parser("correct")
    correct.add_argument("finding_id", type=int)
    correct.add_argument("--evidence", required=True)
    correct.add_argument("--corrected-by", required=True)
    correct.add_argument("--on")
    extend = finding_sub.add_parser("extend")
    extend.add_argument("finding_id", type=int)
    extend.add_argument("--days", type=int, required=True)
    extend.add_argument("--reason", required=True)
    accept = finding_sub.add_parser("accept-risk")
    accept.add_argument("finding_id", type=int)
    accept.add_argument("--reason", required=True)
    finding_sub.add_parser("repeats")

    compliance_cmd = sub.add_parser("compliance", help="compliance roll-up")
    compliance_sub = compliance_cmd.add_subparsers(dest="action", required=True)
    status = compliance_sub.add_parser("status")
    status.add_argument("--as-of")
    report = compliance_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "permit":
        if args.action == "create":
            return _one(
                compliance.create_permit(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    authority=args.authority,
                    reference_number=args.reference,
                    issued_on=args.issued_on,
                    expires_on=args.expires_on,
                    exhibit_code=args.exhibit,
                    renewal_lead_days=args.renewal_lead_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_permits(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("authority", "AUTHORITY"),
                    ("expires_on", "EXPIRES"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_permit(store, args.code))
        if args.action == "status":
            return _one(
                compliance.set_permit_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "renew":
            return _one(
                compliance.renew_permit(
                    store,
                    actor,
                    args.code,
                    new_expires_on=args.expires_on,
                    reference_number=args.reference,
                )
            )
        if args.action == "expiring":
            return _rows(
                compliance.expiring_permits(store, args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("expires_on", "EXPIRES"),
                    ("days_left", "DAYS_LEFT"),
                    ("lapsed", "LAPSED"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "expire-lapsed":
            return _one(
                compliance.expire_lapsed_permits(store, actor, as_of=args.as_of)
            )
    if command == "inspection":
        if args.action == "schedule":
            return _one(
                compliance.schedule_inspection(
                    store,
                    actor,
                    kind=args.kind,
                    inspector_name=args.inspector,
                    scheduled_on=args.date,
                    organisation=args.organisation,
                    exhibit_code=args.exhibit,
                    permit_code=args.permit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_inspections(
                    store,
                    status=args.status,
                    kind=args.kind,
                    due_before=args.due_before,
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("inspector_name", "INSPECTOR"),
                    ("scheduled_on", "DATE"),
                    ("status", "STATUS"),
                    ("result", "RESULT"),
                    ("score_percent", "SCORE"),
                    ("findings_open", "OPEN_FINDINGS"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_inspection(store, args.inspection_id))
        if args.action == "start":
            return _one(compliance.start_inspection(store, actor, args.inspection_id))
        if args.action == "complete":
            return _one(
                compliance.complete_inspection(
                    store,
                    actor,
                    args.inspection_id,
                    result=args.result,
                    completed_on=args.on,
                    score_percent=args.score,
                    summary=args.summary,
                )
            )
        if args.action == "cancel":
            return _one(
                compliance.cancel_inspection(
                    store, actor, args.inspection_id, reason=args.reason
                )
            )
    if command == "finding":
        if args.action == "add":
            return _one(
                compliance.add_finding(
                    store,
                    actor,
                    args.inspection_id,
                    severity=args.severity,
                    area=args.area,
                    description=args.description,
                    tank_code=args.tank,
                    due_on=args.due_on,
                    raised_on=args.raised_on,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_findings(
                    store,
                    status=args.status,
                    severity=args.severity,
                    inspection_id=args.inspection,
                ),
                [
                    ("id", "ID"),
                    ("inspection_id", "INSPECTION"),
                    ("severity", "SEVERITY"),
                    ("area", "AREA"),
                    ("tank_code", "TANK"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "overdue":
            return _rows(
                compliance.list_findings(
                    store, overdue_as_of=args.as_of or today_iso()
                ),
                [
                    ("id", "ID"),
                    ("severity", "SEVERITY"),
                    ("area", "AREA"),
                    ("due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_finding(store, args.finding_id))
        if args.action == "correct":
            return _one(
                compliance.correct_finding(
                    store,
                    actor,
                    args.finding_id,
                    evidence=args.evidence,
                    corrected_by=args.corrected_by,
                    corrected_on=args.on,
                )
            )
        if args.action == "extend":
            return _one(
                compliance.extend_finding(
                    store,
                    actor,
                    args.finding_id,
                    days=args.days,
                    reason=args.reason,
                )
            )
        if args.action == "accept-risk":
            return _one(
                compliance.accept_finding_risk(
                    store, actor, args.finding_id, reason=args.reason
                )
            )
        if args.action == "repeats":
            return _rows(
                compliance.repeat_findings(store),
                [
                    ("area", "AREA"),
                    ("tank_code", "TANK"),
                    ("finding_count", "FINDINGS"),
                    ("inspection_count", "INSPECTIONS"),
                    ("open_count", "OPEN"),
                    ("last_raised_on", "LAST_RAISED"),
                ],
            )
    if command == "compliance":
        if args.action == "status":
            return _one(compliance.compliance_status(store, args.as_of))
        if args.action == "report":
            return _one(compliance.compliance_report(store, args.as_of))
    return None
