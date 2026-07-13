"""Uniform and PPE commands."""

from __future__ import annotations

import argparse

from reefly import uniforms
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "uniform", help="uniform and PPE issue, laundry, damage charges"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    garment_type = cmd_sub.add_parser("type-create")
    garment_type.add_argument("code")
    garment_type.add_argument("--name", required=True)
    garment_type.add_argument("--category", choices=uniforms.CATEGORIES, required=True)
    garment_type.add_argument("--replacement-charge", required=True)
    garment_type.add_argument("--max-washes", type=int, default=50)
    garment_type.add_argument("--laundry-cycle-days", type=int, default=7)
    garment_type.add_argument("--min-stock-per-size", type=int, default=2)
    garment_type.add_argument("--notes", default="")
    types = cmd_sub.add_parser("types")
    types.add_argument("--category")
    garment = cmd_sub.add_parser("garment-add")
    garment.add_argument("code")
    garment.add_argument("--type", required=True)
    garment.add_argument("--size", required=True)
    garment.add_argument("--notes", default="")
    garments = cmd_sub.add_parser("garments")
    garments.add_argument("--type")
    garments.add_argument("--status")
    garments.add_argument("--size")
    issue = cmd_sub.add_parser("issue")
    issue.add_argument("garment_code")
    issue.add_argument("--keeper", required=True)
    issue.add_argument("--issued-on")
    issue.add_argument("--loan-days", type=int, default=uniforms.DEFAULT_LOAN_DAYS)
    issues = cmd_sub.add_parser("issues")
    issues.add_argument("--keeper")
    issues.add_argument("--status")
    give_back = cmd_sub.add_parser("return")
    give_back.add_argument("issue_id", type=int)
    give_back.add_argument(
        "--condition", choices=uniforms.RETURN_CONDITIONS, default="good"
    )
    give_back.add_argument("--returned-on")
    waive = cmd_sub.add_parser("waive")
    waive.add_argument("issue_id", type=int)
    waive.add_argument("--waived-by", required=True)
    waive.add_argument("--reason", required=True)
    launder = cmd_sub.add_parser("launder")
    launder.add_argument("garment_code")
    launder.add_argument("--laundered-on")
    retire = cmd_sub.add_parser("retire")
    retire.add_argument("garment_code")
    retire.add_argument("--reason", required=True)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "uniform":
        return None
    if args.action == "type-create":
        return _one(
            uniforms.create_type(
                store,
                actor,
                code=args.code,
                name=args.name,
                category=args.category,
                replacement_charge=args.replacement_charge,
                max_washes=args.max_washes,
                laundry_cycle_days=args.laundry_cycle_days,
                min_stock_per_size=args.min_stock_per_size,
                notes=args.notes,
            )
        )
    if args.action == "types":
        return _rows(
            uniforms.list_types(store, category=args.category),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("category", "CATEGORY"),
                ("in_stock", "IN_STOCK"),
                ("issued", "ISSUED"),
                ("garments_total", "TOTAL"),
            ],
        )
    if args.action == "garment-add":
        return _one(
            uniforms.add_garment(
                store,
                actor,
                code=args.code,
                type_code=args.type,
                size=args.size,
                notes=args.notes,
            )
        )
    if args.action == "garments":
        return _rows(
            uniforms.list_garments(
                store, type_code=args.type, status=args.status, size=args.size
            ),
            [
                ("code", "CODE"),
                ("type_code", "TYPE"),
                ("size", "SIZE"),
                ("status", "STATUS"),
                ("wash_count", "WASHES"),
                ("washes_remaining", "LEFT"),
            ],
        )
    if args.action == "issue":
        return _one(
            uniforms.issue_garment(
                store,
                actor,
                garment_code=args.garment_code,
                keeper_code=args.keeper,
                issued_on=args.issued_on,
                loan_days=args.loan_days,
            )
        )
    if args.action == "issues":
        return _rows(
            uniforms.list_issues(store, keeper_code=args.keeper, status=args.status),
            [
                ("id", "ID"),
                ("garment_code", "GARMENT"),
                ("keeper_code", "KEEPER"),
                ("issued_on", "ISSUED"),
                ("due_back_on", "DUE_BACK"),
                ("charge_cents", "CHARGE_CENTS"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "return":
        return _one(
            uniforms.return_garment(
                store,
                actor,
                args.issue_id,
                condition=args.condition,
                returned_on=args.returned_on,
            )
        )
    if args.action == "waive":
        return _one(
            uniforms.waive_charge(
                store,
                actor,
                args.issue_id,
                waived_by=args.waived_by,
                reason=args.reason,
            )
        )
    if args.action == "launder":
        return _one(
            uniforms.launder(
                store, actor, args.garment_code, laundered_on=args.laundered_on
            )
        )
    if args.action == "retire":
        return _one(
            uniforms.retire_garment(store, actor, args.garment_code, reason=args.reason)
        )
    if args.action == "due":
        return _one(uniforms.uniform_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(uniforms.uniform_report(store, as_of=args.as_of))
    return None
