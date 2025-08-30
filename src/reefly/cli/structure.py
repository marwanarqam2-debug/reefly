"""Structural panel integrity commands."""

from __future__ import annotations

import argparse

from reefly import structure
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("structure", help="viewing-panel integrity")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("panel-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--material", required=True)
    create.add_argument("--position", required=True)
    create.add_argument("--width-m", type=float, required=True)
    create.add_argument("--height-m", type=float, required=True)
    create.add_argument("--thickness-mm", type=float, required=True)
    create.add_argument("--water-depth-m", type=float, required=True)
    create.add_argument("--installed-on")
    create.add_argument("--manufacturer", default="")
    create.add_argument("--notes", default="")
    panels = cmd_sub.add_parser("panels")
    panels.add_argument("--tank")
    panels.add_argument("--material")
    panels.add_argument("--status")
    show = cmd_sub.add_parser("panel-show")
    show.add_argument("code")
    remove = cmd_sub.add_parser("panel-remove")
    remove.add_argument("code")
    remove.add_argument("--reason", required=True)
    remove.add_argument("--on")
    inspect = cmd_sub.add_parser("inspect")
    inspect.add_argument("panel_code")
    inspect.add_argument("--crazing", type=int, default=0)
    inspect.add_argument("--scratching", type=int, default=0)
    inspect.add_argument("--seam", type=int, default=0)
    inspect.add_argument("--deflection-mm", type=float, default=0.0)
    inspect.add_argument("--leak-signs", action="store_true")
    inspect.add_argument("--inspected-on")
    inspect.add_argument("--notes", default="")
    inspections = cmd_sub.add_parser("inspections")
    inspections.add_argument("--panel")
    inspections.add_argument("--grade")
    plan = cmd_sub.add_parser("action-plan")
    plan.add_argument("panel_code")
    plan.add_argument("--kind", required=True)
    plan.add_argument("--due-on")
    plan.add_argument("--reason", default="")
    actions = cmd_sub.add_parser("actions")
    actions.add_argument("--panel")
    actions.add_argument("--status")
    note = cmd_sub.add_parser("action-note")
    note.add_argument("action_id", type=int)
    note.add_argument("--note", required=True)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "structure":
        return None
    if args.action == "panel-create":
        return _one(
            structure.create_panel(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                material=args.material,
                position=args.position,
                width_m=args.width_m,
                height_m=args.height_m,
                thickness_mm=args.thickness_mm,
                water_depth_m=args.water_depth_m,
                installed_on=args.installed_on,
                manufacturer=args.manufacturer,
                notes=args.notes,
            )
        )
    if args.action == "panels":
        return _rows(
            structure.list_panels(
                store,
                tank_code=args.tank,
                material=args.material,
                status=args.status,
            ),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("material", "MATERIAL"),
                ("position", "POSITION"),
                ("thickness_mm", "THICK_MM"),
                ("safety_factor", "SAFETY"),
                ("last_grade", "GRADE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "panel-show":
        return _one(structure.get_panel(store, args.code))
    if args.action == "panel-remove":
        return _one(
            structure.remove_panel(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "inspect":
        return _one(
            structure.record_inspection(
                store,
                actor,
                args.panel_code,
                crazing=args.crazing,
                scratching=args.scratching,
                seam=args.seam,
                deflection_mm=args.deflection_mm,
                leak_signs=args.leak_signs,
                inspected_on=args.inspected_on,
                notes=args.notes,
            )
        )
    if args.action == "inspections":
        return _rows(
            structure.list_inspections(store, panel_code=args.panel, grade=args.grade),
            [
                ("id", "ID"),
                ("panel_code", "PANEL"),
                ("inspected_on", "ON"),
                ("condition_score", "SCORE"),
                ("grade", "GRADE"),
                ("leak_signs", "LEAK"),
            ],
        )
    if args.action == "action-plan":
        return _one(
            structure.plan_action(
                store,
                actor,
                args.panel_code,
                kind=args.kind,
                due_on=args.due_on,
                reason=args.reason,
            )
        )
    if args.action == "actions":
        return _rows(
            structure.list_actions(store, panel_code=args.panel, status=args.status),
            [
                ("id", "ID"),
                ("panel_code", "PANEL"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("due_on", "DUE"),
                ("reason", "REASON"),
            ],
        )
    if args.action == "action-note":
        return _one(structure.note_action(store, actor, args.action_id, note=args.note))
    if args.action == "due":
        return _one(structure.structure_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(structure.structure_report(store, as_of=args.as_of))
    return None
