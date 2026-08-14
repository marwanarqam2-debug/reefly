"""Housekeeping commands: zones, cleans, inspections, spills."""

from __future__ import annotations

import argparse

from reefly import housekeeping
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "housekeeping", help="cleaning zones, inspections, spill response"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    zone = cmd_sub.add_parser("zone-create")
    zone.add_argument("code")
    zone.add_argument("--name", required=True)
    zone.add_argument("--kind", choices=housekeeping.ZONE_KINDS, required=True)
    zone.add_argument("--exhibit")
    zone.add_argument("--area-m2", type=float, default=0.0)
    zone.add_argument("--routine-interval-hours", type=float, default=24.0)
    zone.add_argument("--deep-interval-days", type=int, default=30)
    zone.add_argument("--inspection-interval-days", type=int, default=7)
    zone.add_argument("--pass-score", type=int, default=80)
    zone.add_argument("--created-on")
    zone.add_argument("--notes", default="")
    zones = cmd_sub.add_parser("zones")
    zones.add_argument("--kind")
    zones.add_argument("--status")
    one_zone = cmd_sub.add_parser("zone")
    one_zone.add_argument("code")
    status = cmd_sub.add_parser("zone-status")
    status.add_argument("code")
    status.add_argument("status", choices=housekeeping.ZONE_STATUSES)
    clean = cmd_sub.add_parser("clean")
    clean.add_argument("zone_code")
    clean.add_argument("--kind", choices=housekeeping.CLEAN_KINDS, default="routine")
    clean.add_argument("--cleaned-on")
    clean.add_argument("--cleaned-at", default="07:00")
    clean.add_argument("--keeper")
    clean.add_argument("--contractor", default="")
    clean.add_argument("--duration-minutes", type=int, default=30)
    clean.add_argument("--consumables-cost", default="0")
    clean.add_argument("--notes", default="")
    cleans = cmd_sub.add_parser("cleans")
    cleans.add_argument("--zone")
    cleans.add_argument("--kind")
    inspect = cmd_sub.add_parser("inspect")
    inspect.add_argument("zone_code")
    inspect.add_argument("--score", type=int, required=True)
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--inspected-on")
    inspect.add_argument("--findings", default="")
    actions = cmd_sub.add_parser("actions")
    actions.add_argument("--open", action="store_true")
    complete = cmd_sub.add_parser("action-complete")
    complete.add_argument("action_id", type=int)
    complete.add_argument("--cleaning", type=int, required=True)
    complete.add_argument("--completed-on")
    spill = cmd_sub.add_parser("spill-report")
    spill.add_argument("zone_code")
    spill.add_argument("--kind", choices=housekeeping.REPORT_KINDS, default="spill")
    spill.add_argument("--reported-on")
    spill.add_argument("--reported-at", default="12:00")
    spill.add_argument("--description", default="")
    resolve = cmd_sub.add_parser("spill-resolve")
    resolve.add_argument("report_id", type=int)
    resolve.add_argument("--cleaning", type=int, required=True)
    reports = cmd_sub.add_parser("spill-reports")
    reports.add_argument("--open", action="store_true")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "housekeeping":
        return None
    if args.action == "zone-create":
        return _one(
            housekeeping.create_zone(
                store,
                actor,
                code=args.code,
                name=args.name,
                kind=args.kind,
                exhibit_code=args.exhibit,
                area_m2=args.area_m2,
                routine_interval_hours=args.routine_interval_hours,
                deep_interval_days=args.deep_interval_days,
                inspection_interval_days=args.inspection_interval_days,
                pass_score=args.pass_score,
                created_on=args.created_on,
                notes=args.notes,
            )
        )
    if args.action == "zones":
        return _rows(
            housekeeping.list_zones(store, kind=args.kind, status=args.status),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("routine_due", "ROUTINE_DUE"),
                ("deep_due_on", "DEEP_DUE"),
                ("last_inspection_score", "LAST_SCORE"),
                ("open_actions", "ACTIONS"),
                ("open_reports", "REPORTS"),
            ],
        )
    if args.action == "zone":
        return _one(housekeeping.get_zone(store, args.code))
    if args.action == "zone-status":
        return _one(housekeeping.set_zone_status(store, actor, args.code, args.status))
    if args.action == "clean":
        return _one(
            housekeeping.record_cleaning(
                store,
                actor,
                args.zone_code,
                kind=args.kind,
                cleaned_on=args.cleaned_on,
                cleaned_at=args.cleaned_at,
                keeper_code=args.keeper,
                contractor=args.contractor,
                duration_minutes=args.duration_minutes,
                consumables_cost=args.consumables_cost,
                notes=args.notes,
            )
        )
    if args.action == "cleans":
        return _rows(
            housekeeping.list_cleanings(store, args.zone, kind=args.kind),
            [
                ("id", "ID"),
                ("zone_code", "ZONE"),
                ("kind", "KIND"),
                ("cleaned_on", "ON"),
                ("duration_minutes", "MINUTES"),
                ("consumables_cost_cents", "COST_CENTS"),
            ],
        )
    if args.action == "inspect":
        return _one(
            housekeeping.record_inspection(
                store,
                actor,
                args.zone_code,
                score=args.score,
                inspector=args.inspector,
                inspected_on=args.inspected_on,
                findings=args.findings,
            )
        )
    if args.action == "actions":
        return _rows(
            housekeeping.list_actions(store, open_only=args.open),
            [
                ("id", "ID"),
                ("zone_code", "ZONE"),
                ("opened_on", "OPENED"),
                ("deadline_on", "DEADLINE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "action-complete":
        return _one(
            housekeeping.complete_action(
                store,
                actor,
                args.action_id,
                cleaning_id=args.cleaning,
                completed_on=args.completed_on,
            )
        )
    if args.action == "spill-report":
        return _one(
            housekeeping.report_spill(
                store,
                actor,
                args.zone_code,
                kind=args.kind,
                reported_on=args.reported_on,
                reported_at=args.reported_at,
                description=args.description,
            )
        )
    if args.action == "spill-resolve":
        return _one(
            housekeeping.resolve_spill(
                store, actor, args.report_id, cleaning_id=args.cleaning
            )
        )
    if args.action == "spill-reports":
        return _rows(
            housekeeping.list_reports(store, open_only=args.open),
            [
                ("id", "ID"),
                ("zone_code", "ZONE"),
                ("kind", "KIND"),
                ("reported_on", "REPORTED"),
                ("target_minutes", "TARGET"),
                ("response_minutes", "RESPONSE"),
                ("target_met", "MET"),
            ],
        )
    if args.action == "due":
        return _one(housekeeping.housekeeping_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(housekeeping.housekeeping_report(store, as_of=args.as_of))
    return None
