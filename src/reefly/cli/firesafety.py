"""Fire and life-safety commands."""

from __future__ import annotations

import argparse

from reefly import firesafety
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("fire", help="fire and life safety")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("asset-create")
    create.add_argument("code")
    create.add_argument("--kind", choices=firesafety.KINDS, required=True)
    create.add_argument("--exhibit")
    create.add_argument("--location", default="")
    create.add_argument("--spec", default="")
    create.add_argument("--installed-on")
    create.add_argument("--last-inspected-on")
    create.add_argument("--interval-days", type=int)
    create.add_argument("--consumable-expires-on")
    create.add_argument("--notes", default="")
    assets = cmd_sub.add_parser("assets")
    assets.add_argument("--kind")
    assets.add_argument("--status")
    assets.add_argument("--exhibit")
    assets.add_argument("--as-of")
    show = cmd_sub.add_parser("asset-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    decommission = cmd_sub.add_parser("decommission")
    decommission.add_argument("code")
    decommission.add_argument("--reason", required=True)
    inspect = cmd_sub.add_parser("inspect")
    inspect.add_argument("asset_code")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--result", choices=("pass", "fail"), default="pass")
    inspect.add_argument("--reading", type=float)
    inspect.add_argument("--defects-found", type=int, default=0)
    inspect.add_argument(
        "--defect-severity",
        choices=firesafety.SEVERITIES,
        default="major",
    )
    inspect.add_argument("--defect-description", default="")
    inspect.add_argument("--on")
    inspect.add_argument("--notes", default="")
    inspections = cmd_sub.add_parser("inspections")
    inspections.add_argument("asset_code")
    inspections.add_argument("--limit", type=int, default=50)
    defects = cmd_sub.add_parser("defects")
    defects.add_argument("--asset")
    defects.add_argument("--status")
    defects.add_argument("--severity")
    rectify = cmd_sub.add_parser("defect-rectify")
    rectify.add_argument("defect_id", type=int)
    rectify.add_argument("--rectified-by", required=True)
    rectify.add_argument("--rectification", required=True)
    rectify.add_argument("--on")
    impair = cmd_sub.add_parser("impair")
    impair.add_argument("asset_code")
    impair.add_argument("--reason", required=True)
    impair.add_argument("--fire-watch-by", default="")
    impair.add_argument("--on")
    restore = cmd_sub.add_parser("restore")
    restore.add_argument("asset_code")
    restore.add_argument("--restored-by", required=True)
    restore.add_argument("--on")
    restore.add_argument("--notes", default="")
    impairments = cmd_sub.add_parser("impairments")
    impairments.add_argument("--asset")
    impairments.add_argument("--open-only", action="store_true")
    coverage = cmd_sub.add_parser("coverage")
    coverage.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "fire":
        return None
    if args.action == "asset-create":
        return _one(
            firesafety.create_asset(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                exhibit_code=args.exhibit,
                location=args.location,
                spec=args.spec,
                installed_on=args.installed_on,
                last_inspected_on=args.last_inspected_on,
                interval_days=args.interval_days,
                consumable_expires_on=args.consumable_expires_on,
                notes=args.notes,
            )
        )
    if args.action == "assets":
        return _rows(
            firesafety.list_assets(
                store,
                kind=args.kind,
                status=args.status,
                exhibit_code=args.exhibit,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("exhibit_code", "EXHIBIT"),
                ("next_inspection_due_on", "DUE"),
                ("inspection_overdue_days", "OVERDUE_D"),
                ("open_defects", "DEFECTS"),
            ],
        )
    if args.action == "asset-show":
        return _one(firesafety.get_asset(store, args.code, as_of=args.as_of))
    if args.action == "decommission":
        return _one(
            firesafety.decommission_asset(store, actor, args.code, reason=args.reason)
        )
    if args.action == "inspect":
        return _one(
            firesafety.record_inspection(
                store,
                actor,
                args.asset_code,
                inspector=args.inspector,
                result=args.result,
                reading=args.reading,
                defects_found=args.defects_found,
                defect_severity=args.defect_severity,
                defect_description=args.defect_description,
                on=args.on,
                notes=args.notes,
            )
        )
    if args.action == "inspections":
        return _rows(
            firesafety.list_inspections(store, args.asset_code, limit=args.limit),
            [
                ("id", "ID"),
                ("inspected_on", "ON"),
                ("inspector", "INSPECTOR"),
                ("reading", "READING"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "defects":
        return _rows(
            firesafety.list_defects(
                store,
                asset_code=args.asset,
                status=args.status,
                severity=args.severity,
            ),
            [
                ("id", "ID"),
                ("asset_code", "ASSET"),
                ("opened_on", "OPENED"),
                ("severity", "SEVERITY"),
                ("status", "STATUS"),
                ("description", "DESCRIPTION"),
            ],
        )
    if args.action == "defect-rectify":
        return _one(
            firesafety.rectify_defect(
                store,
                actor,
                args.defect_id,
                rectified_by=args.rectified_by,
                rectification=args.rectification,
                on=args.on,
            )
        )
    if args.action == "impair":
        return _one(
            firesafety.impair_asset(
                store,
                actor,
                args.asset_code,
                reason=args.reason,
                fire_watch_by=args.fire_watch_by,
                on=args.on,
            )
        )
    if args.action == "restore":
        return _one(
            firesafety.restore_asset(
                store,
                actor,
                args.asset_code,
                restored_by=args.restored_by,
                on=args.on,
                notes=args.notes,
            )
        )
    if args.action == "impairments":
        return _rows(
            firesafety.list_impairments(
                store, asset_code=args.asset, open_only=args.open_only
            ),
            [
                ("id", "ID"),
                ("asset_code", "ASSET"),
                ("started_on", "FROM"),
                ("restored_on", "RESTORED"),
                ("fire_watch_by", "FIRE_WATCH"),
                ("reason", "REASON"),
            ],
        )
    if args.action == "coverage":
        return _rows(
            firesafety.coverage(store),
            [
                ("exhibit_code", "EXHIBIT"),
                ("missing_coverage", "MISSING"),
            ],
        )
    if args.action == "due":
        return _one(firesafety.fire_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(firesafety.fire_report(store, as_of=args.as_of))
    return None
