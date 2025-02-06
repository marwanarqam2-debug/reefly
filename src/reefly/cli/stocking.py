"""What-if stocking simulator commands."""

from __future__ import annotations

import argparse

from reefly import stocking
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.errors import ValidationError
from reefly.store import Store


def _parse_changes(
    adds: list[str] | None, removes: list[str] | None
) -> list[tuple[str, str, int]]:
    changes: list[tuple[str, str, int]] = []
    for action, entries in (("add", adds), ("remove", removes)):
        for entry in entries or []:
            code, sep, qty = entry.partition(":")
            if not sep or not qty.isdigit():
                raise ValidationError(
                    f"--{action} expects SPECIES:QUANTITY, got {entry!r}",
                    code="invalid_change",
                )
            changes.append((code, action, int(qty)))
    return changes


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("stocking", help="what-if stocking scenarios for a tank")
    actions = cmd.add_subparsers(dest="action", required=True)
    simulate = actions.add_parser("simulate")
    simulate.add_argument("tank")
    simulate.add_argument("--add", action="append", default=[])
    simulate.add_argument("--remove", action="append", default=[])
    create = actions.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--notes", default="")
    change = actions.add_parser("change")
    change.add_argument("code")
    change.add_argument("change_action", choices=["add", "remove"])
    change.add_argument("species")
    change.add_argument("quantity", type=int)
    change.add_argument("--notes", default="")
    drop = actions.add_parser("drop-change")
    drop.add_argument("code")
    drop.add_argument("change_action", choices=["add", "remove"])
    drop.add_argument("species")
    evaluate = actions.add_parser("evaluate")
    evaluate.add_argument("code")
    evaluate.add_argument("--on")
    show = actions.add_parser("show")
    show.add_argument("code")
    listing = actions.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--status")
    listing.add_argument("--verdict")
    decide = actions.add_parser("decide")
    decide.add_argument("code")
    decide.add_argument("decision", choices=["approved", "rejected"])
    decide.add_argument("--reason", default="")
    decide.add_argument("--on")
    archive = actions.add_parser("archive")
    archive.add_argument("code")
    compare = actions.add_parser("compare")
    compare.add_argument("code_a")
    compare.add_argument("code_b")
    actions.add_parser("report")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    if args.command != "stocking":
        return None
    actor = args.actor or ""
    if args.action == "simulate":
        return _one(
            stocking.simulate(store, args.tank, _parse_changes(args.add, args.remove))
        )
    if args.action == "create":
        return _one(
            stocking.create_scenario(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                title=args.title,
                notes=args.notes,
            )
        )
    if args.action == "change":
        return _one(
            stocking.add_change(
                store,
                actor,
                args.code,
                args.species,
                args.change_action,
                args.quantity,
                notes=args.notes,
            )
        )
    if args.action == "drop-change":
        return _one(
            stocking.remove_change(
                store, actor, args.code, args.species, args.change_action
            )
        )
    if args.action == "evaluate":
        return _one(stocking.evaluate_scenario(store, actor, args.code, on=args.on))
    if args.action == "show":
        return _one(stocking.get_scenario(store, args.code))
    if args.action == "list":
        return _rows(
            stocking.list_scenarios(
                store,
                tank_code=args.tank,
                status=args.status,
                verdict=args.verdict,
            ),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("title", "TITLE"),
                ("status", "STATUS"),
                ("verdict", "VERDICT"),
                ("projected_bioload_kg", "KG"),
                ("change_count", "CHANGES"),
            ],
        )
    if args.action == "decide":
        return _one(
            stocking.decide_scenario(
                store,
                actor,
                args.code,
                args.decision,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "archive":
        return _one(stocking.archive_scenario(store, actor, args.code))
    if args.action == "compare":
        return _one(stocking.compare_scenarios(store, args.code_a, args.code_b))
    if args.action == "report":
        return _one(stocking.stocking_report(store))
    return None
