"""Grounds commands: trees, nesting checks, beds, seasonal tasks."""

from __future__ import annotations

import argparse

from reefly import grounds
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("grounds", help="grounds: trees, planting, irrigation, tasks")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    tree = cmd_sub.add_parser("tree-create")
    tree.add_argument("code")
    tree.add_argument("--species", required=True)
    tree.add_argument("--location", required=True)
    tree.add_argument("--target", choices=grounds.TREE_TARGETS, default="medium")
    tree.add_argument("--height-m", type=float, default=0.0)
    tree.add_argument("--canopy-spread-m", type=float, default=0.0)
    tree.add_argument("--condition", choices=grounds.TREE_CONDITIONS, default="good")
    tree.add_argument("--planted-on")
    tree.add_argument("--protected", action="store_true")
    tree.add_argument("--notes", default="")
    trees = cmd_sub.add_parser("trees")
    trees.add_argument("--status")
    trees.add_argument("--target")
    one_tree = cmd_sub.add_parser("tree")
    one_tree.add_argument("code")
    inspect = cmd_sub.add_parser("tree-inspect")
    inspect.add_argument("tree_code")
    inspect.add_argument("--condition", choices=grounds.TREE_CONDITIONS, required=True)
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--inspected-on")
    inspect.add_argument("--defects", default="")
    inspect.add_argument("--work-kind", choices=grounds.WORK_KINDS)
    inspect.add_argument(
        "--work-severity", choices=grounds.WORK_SEVERITIES, default="routine"
    )
    nesting = cmd_sub.add_parser("nesting-check")
    nesting.add_argument("tree_code")
    nesting.add_argument("--checker", required=True)
    nesting.add_argument("--checked-on")
    nesting.add_argument("--active-nests", type=int, default=0)
    nesting.add_argument("--notes", default="")
    work = cmd_sub.add_parser("work")
    work.add_argument("--open", action="store_true")
    complete_work = cmd_sub.add_parser("work-complete")
    complete_work.add_argument("work_id", type=int)
    complete_work.add_argument("--completed-on")
    complete_work.add_argument("--contractor", default="")
    complete_work.add_argument("--cost", default="0")
    complete_work.add_argument("--consent-reference", default="")
    storm = cmd_sub.add_parser("storm-damage")
    storm.add_argument("tree_code")
    storm.add_argument("--description", required=True)
    storm.add_argument("--reported-on")
    bed = cmd_sub.add_parser("bed-create")
    bed.add_argument("code")
    bed.add_argument("--name", required=True)
    bed.add_argument("--kind", choices=grounds.BED_KINDS, required=True)
    bed.add_argument("--area-m2", type=float, required=True)
    bed.add_argument("--irrigation-zone", default="")
    bed.add_argument("--planted-on")
    bed.add_argument("--notes", default="")
    beds = cmd_sub.add_parser("beds")
    beds.add_argument("--kind")
    watering = cmd_sub.add_parser("watering")
    watering.add_argument("bed_code")
    watering.add_argument("--litres", type=float, required=True)
    watering.add_argument("--watered-on")
    watering.add_argument(
        "--source",
        choices=("mains", "rainwater", "borehole", "recycled"),
        default="mains",
    )
    watering.add_argument("--notes", default="")
    task = cmd_sub.add_parser("task-create")
    task.add_argument("--kind", choices=grounds.TASK_KINDS, required=True)
    task.add_argument("--title", required=True)
    task.add_argument("--due-on", required=True)
    task.add_argument("--location", default="")
    task.add_argument("--notes", default="")
    tasks = cmd_sub.add_parser("tasks")
    tasks.add_argument("--open", action="store_true")
    complete_task = cmd_sub.add_parser("task-complete")
    complete_task.add_argument("task_id", type=int)
    complete_task.add_argument("--completed-by", required=True)
    complete_task.add_argument("--completed-on")
    complete_task.add_argument("--cost", default="0")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "grounds":
        return None
    if args.action == "tree-create":
        return _one(
            grounds.create_tree(
                store,
                actor,
                code=args.code,
                species=args.species,
                location=args.location,
                target=args.target,
                height_m=args.height_m,
                canopy_spread_m=args.canopy_spread_m,
                condition=args.condition,
                planted_on=args.planted_on,
                protected=args.protected,
                notes=args.notes,
            )
        )
    if args.action == "trees":
        return _rows(
            grounds.list_trees(store, status=args.status, target=args.target),
            [
                ("code", "CODE"),
                ("species", "SPECIES"),
                ("target", "TARGET"),
                ("condition", "CONDITION"),
                ("status", "STATUS"),
                ("inspection_due_on", "INSPECT_DUE"),
                ("open_work", "OPEN_WORK"),
            ],
        )
    if args.action == "tree":
        return _one(grounds.get_tree(store, args.code))
    if args.action == "tree-inspect":
        return _one(
            grounds.inspect_tree(
                store,
                actor,
                args.tree_code,
                condition=args.condition,
                inspector=args.inspector,
                inspected_on=args.inspected_on,
                defects=args.defects,
                work_kind=args.work_kind,
                work_severity=args.work_severity,
            )
        )
    if args.action == "nesting-check":
        return _one(
            grounds.record_nesting_check(
                store,
                actor,
                args.tree_code,
                checked_on=args.checked_on,
                checker=args.checker,
                active_nests=args.active_nests,
                notes=args.notes,
            )
        )
    if args.action == "work":
        return _rows(
            grounds.list_work(store, open_only=args.open),
            [
                ("id", "ID"),
                ("tree_code", "TREE"),
                ("kind", "KIND"),
                ("severity", "SEVERITY"),
                ("deadline_on", "DEADLINE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "work-complete":
        return _one(
            grounds.complete_work(
                store,
                actor,
                args.work_id,
                completed_on=args.completed_on,
                contractor=args.contractor,
                cost=args.cost,
                consent_reference=args.consent_reference,
            )
        )
    if args.action == "storm-damage":
        return _one(
            grounds.report_storm_damage(
                store,
                actor,
                args.tree_code,
                reported_on=args.reported_on,
                description=args.description,
            )
        )
    if args.action == "bed-create":
        return _one(
            grounds.create_bed(
                store,
                actor,
                code=args.code,
                name=args.name,
                kind=args.kind,
                area_m2=args.area_m2,
                irrigation_zone=args.irrigation_zone,
                planted_on=args.planted_on,
                notes=args.notes,
            )
        )
    if args.action == "beds":
        return _rows(
            grounds.list_beds(store, kind=args.kind),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("area_m2", "AREA_M2"),
                ("weekly_budget_litres", "BUDGET_L"),
                ("watered_last_7_days_litres", "USED_7D_L"),
                ("over_budget", "OVER"),
            ],
        )
    if args.action == "watering":
        return _one(
            grounds.record_watering(
                store,
                actor,
                args.bed_code,
                litres=args.litres,
                watered_on=args.watered_on,
                source=args.source,
                notes=args.notes,
            )
        )
    if args.action == "task-create":
        return _one(
            grounds.create_task(
                store,
                actor,
                kind=args.kind,
                title=args.title,
                due_on=args.due_on,
                location=args.location,
                notes=args.notes,
            )
        )
    if args.action == "tasks":
        return _rows(
            grounds.list_tasks(store, open_only=args.open),
            [
                ("id", "ID"),
                ("kind", "KIND"),
                ("title", "TITLE"),
                ("due_on", "DUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "task-complete":
        return _one(
            grounds.complete_task(
                store,
                actor,
                args.task_id,
                completed_on=args.completed_on,
                completed_by=args.completed_by,
                cost=args.cost,
            )
        )
    if args.action == "due":
        return _one(grounds.grounds_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(grounds.grounds_report(store, as_of=args.as_of))
    return None
