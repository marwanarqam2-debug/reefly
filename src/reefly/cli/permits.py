"""Permit-to-work commands."""

from __future__ import annotations

import argparse

from reefly import permits
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("work-permit", help="permits to work")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--kind", choices=permits.KINDS, required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--requested-by", required=True)
    create.add_argument("--valid-from", required=True)
    create.add_argument("--valid-to", required=True)
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--location", default="")
    create.add_argument("--crew-size", type=int, default=1)
    create.add_argument("--fire-watch-minutes", type=int)
    create.add_argument("--rescue-plan", default="")
    create.add_argument("--risk-assessment-ref", default="")
    create.add_argument("--notes", default="")
    approve = cmd_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--approved-by", required=True)
    approve.add_argument("--on")
    approve.add_argument("--notes", default="")
    for name in ("activate", "resume"):
        action = cmd_sub.add_parser(name)
        action.add_argument("code")
        action.add_argument("--on")
        action.add_argument("--notes", default="")
    suspend = cmd_sub.add_parser("suspend")
    suspend.add_argument("code")
    suspend.add_argument("--on")
    suspend.add_argument("--reason", required=True)
    extend = cmd_sub.add_parser("extend")
    extend.add_argument("code")
    extend.add_argument("--valid-to", required=True)
    extend.add_argument("--on")
    extend.add_argument("--reason", required=True)
    cancel = cmd_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--on")
    cancel.add_argument("--reason", required=True)
    close = cmd_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--on")
    close.add_argument("--area-restored", action="store_true")
    close.add_argument("--fire-watch-observed-minutes", type=int)
    close.add_argument("--notes", default="")
    isolation = cmd_sub.add_parser("isolation-add")
    isolation.add_argument("permit_code")
    isolation.add_argument("--point", required=True)
    isolation.add_argument("--lock-number", required=True)
    isolation.add_argument("--isolated-by", required=True)
    isolation.add_argument("--on")
    remove = cmd_sub.add_parser("isolation-remove")
    remove.add_argument("isolation_id", type=int)
    remove.add_argument("--removed-by", required=True)
    remove.add_argument("--on")
    gas = cmd_sub.add_parser("gas-test")
    gas.add_argument("permit_code")
    gas.add_argument("--oxygen-percent", type=float, required=True)
    gas.add_argument("--lel-percent", type=float, required=True)
    gas.add_argument("--h2s-ppm", type=float, required=True)
    gas.add_argument("--co-ppm", type=float, required=True)
    gas.add_argument("--tested-by", required=True)
    gas.add_argument("--on")
    listing = cmd_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--as-of")
    show = cmd_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "work-permit":
        return None
    if args.action == "create":
        return _one(
            permits.create_permit(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                title=args.title,
                requested_by=args.requested_by,
                valid_from=args.valid_from,
                valid_to=args.valid_to,
                exhibit_code=args.exhibit,
                tank_code=args.tank,
                location=args.location,
                crew_size=args.crew_size,
                fire_watch_minutes=args.fire_watch_minutes,
                rescue_plan=args.rescue_plan,
                risk_assessment_ref=args.risk_assessment_ref,
                notes=args.notes,
            )
        )
    if args.action == "approve":
        return _one(
            permits.approve_permit(
                store,
                actor,
                args.code,
                approved_by=args.approved_by,
                on=args.on,
                notes=args.notes,
            )
        )
    if args.action == "activate":
        return _one(
            permits.activate_permit(
                store, actor, args.code, on=args.on, notes=args.notes
            )
        )
    if args.action == "resume":
        return _one(
            permits.resume_permit(store, actor, args.code, on=args.on, notes=args.notes)
        )
    if args.action == "suspend":
        return _one(
            permits.suspend_permit(
                store, actor, args.code, on=args.on, reason=args.reason
            )
        )
    if args.action == "extend":
        return _one(
            permits.extend_permit(
                store,
                actor,
                args.code,
                valid_to=args.valid_to,
                on=args.on,
                reason=args.reason,
            )
        )
    if args.action == "cancel":
        return _one(
            permits.cancel_permit(
                store, actor, args.code, on=args.on, reason=args.reason
            )
        )
    if args.action == "close":
        return _one(
            permits.close_permit(
                store,
                actor,
                args.code,
                on=args.on,
                area_restored=args.area_restored,
                fire_watch_observed_minutes=args.fire_watch_observed_minutes,
                notes=args.notes,
            )
        )
    if args.action == "isolation-add":
        return _one(
            permits.add_isolation(
                store,
                actor,
                args.permit_code,
                point=args.point,
                lock_number=args.lock_number,
                isolated_by=args.isolated_by,
                on=args.on,
            )
        )
    if args.action == "isolation-remove":
        return _one(
            permits.remove_isolation(
                store,
                actor,
                args.isolation_id,
                removed_by=args.removed_by,
                on=args.on,
            )
        )
    if args.action == "gas-test":
        return _one(
            permits.record_gas_test(
                store,
                actor,
                args.permit_code,
                oxygen_percent=args.oxygen_percent,
                lel_percent=args.lel_percent,
                h2s_ppm=args.h2s_ppm,
                co_ppm=args.co_ppm,
                tested_by=args.tested_by,
                on=args.on,
            )
        )
    if args.action == "list":
        return _rows(
            permits.list_permits(
                store,
                status=args.status,
                kind=args.kind,
                exhibit_code=args.exhibit,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("valid_from", "FROM"),
                ("valid_to", "TO"),
                ("requested_by", "REQUESTED_BY"),
                ("approved_by", "APPROVED_BY"),
            ],
        )
    if args.action == "show":
        return _one(permits.get_permit(store, args.code, as_of=args.as_of))
    if args.action == "due":
        return _one(permits.permits_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(permits.permits_report(store, as_of=args.as_of))
    return None
