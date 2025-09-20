"""UV sterilization dose-control commands."""

from __future__ import annotations

import argparse

from reefly import uv
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("uv", help="UV sterilization dose control")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("unit-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--lamp-count", type=int, required=True)
    create.add_argument("--lamp-watts", type=float, required=True)
    create.add_argument("--chamber-litres", type=float, required=True)
    create.add_argument("--min-flow-lph", type=float, required=True)
    create.add_argument(
        "--target-class",
        choices=("clarifying", "disinfection", "protozoa"),
        default="disinfection",
    )
    create.add_argument("--pre-filtration", action="store_true")
    create.add_argument("--no-quartz-sleeve", action="store_true")
    create.add_argument(
        "--ballast-type",
        choices=("electronic", "magnetic"),
        default="electronic",
    )
    create.add_argument("--rated-lamp-life-hours", type=int, default=9000)
    create.add_argument("--rated-flow-lph", type=float)
    create.add_argument("--design-uvt-percent", type=float, default=90.0)
    create.add_argument("--installed-on")
    create.add_argument("--lamp-installed-on")
    create.add_argument("--sleeve-cleaned-on")
    create.add_argument("--initial-lamp-hours", type=float, default=0.0)
    create.add_argument("--notes", default="")
    units = cmd_sub.add_parser("units")
    units.add_argument("--tank")
    units.add_argument("--status")
    show = cmd_sub.add_parser("unit-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("unit_code")
    reading.add_argument("--flow-lph", type=float, required=True)
    reading.add_argument("--uvt-percent", type=float, required=True)
    reading.add_argument("--lamp-hours", type=float, required=True)
    reading.add_argument("--lamps-off", action="store_true")
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("--unit")
    readings.add_argument("--limit", type=int, default=100)
    clean = cmd_sub.add_parser("clean-sleeve")
    clean.add_argument("unit_code")
    clean.add_argument("--cleaned-on")
    clean.add_argument("--notes", default="")
    replace = cmd_sub.add_parser("replace-lamp")
    replace.add_argument("unit_code")
    replace.add_argument("--disposal-ref", required=True)
    replace.add_argument("--replaced-on")
    replace.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("--unit")
    events.add_argument("--kind")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--unit")
    incidents.add_argument("--status")
    restart = cmd_sub.add_parser("restart")
    restart.add_argument("unit_code")
    restart.add_argument("--cause", required=True)
    restart.add_argument("--approver", required=True)
    restart.add_argument("--restarted-on")
    for name in ("dose-plan", "flow-plan"):
        plan = cmd_sub.add_parser(name)
        plan.add_argument("unit_code")
        plan.add_argument("--flow-lph", type=float)
        plan.add_argument("--uvt-percent", type=float)
        plan.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "uv":
        return None
    if args.action == "unit-create":
        return _one(
            uv.create_unit(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                lamp_count=args.lamp_count,
                lamp_watts_each=args.lamp_watts,
                chamber_litres=args.chamber_litres,
                min_flow_lph=args.min_flow_lph,
                target_class=args.target_class,
                pre_filtration=args.pre_filtration,
                quartz_sleeve=not args.no_quartz_sleeve,
                ballast_type=args.ballast_type,
                rated_lamp_life_hours=args.rated_lamp_life_hours,
                rated_flow_lph=args.rated_flow_lph,
                design_uvt_percent=args.design_uvt_percent,
                installed_on=args.installed_on,
                lamp_installed_on=args.lamp_installed_on,
                sleeve_cleaned_on=args.sleeve_cleaned_on,
                initial_lamp_hours=args.initial_lamp_hours,
                notes=args.notes,
            )
        )
    if args.action == "units":
        return _rows(
            uv.list_units(store, tank_code=args.tank, status=args.status),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("status", "STATUS"),
                ("target_class", "CLASS"),
                ("target_dose_mj_cm2", "TARGET"),
                ("last_delivered_dose_mj_cm2", "DOSE"),
                ("last_verdict", "VERDICT"),
            ],
        )
    if args.action == "unit-show":
        return _one(uv.get_unit(store, args.code))
    if args.action == "status":
        return _one(
            uv.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "reading":
        return _one(
            uv.record_reading(
                store,
                actor,
                args.unit_code,
                flow_lph=args.flow_lph,
                uvt_percent=args.uvt_percent,
                lamp_hours=args.lamp_hours,
                lamps_on=not args.lamps_off,
                read_on=args.read_on,
                notes=args.notes,
            )
        )
    if args.action == "readings":
        return _rows(
            uv.list_readings(store, unit_code=args.unit, limit=args.limit),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("read_on", "ON"),
                ("flow_lph", "FLOW_LPH"),
                ("delivered_dose_mj_cm2", "DOSE"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "clean-sleeve":
        return _one(
            uv.clean_sleeve(
                store,
                actor,
                args.unit_code,
                cleaned_on=args.cleaned_on,
                notes=args.notes,
            )
        )
    if args.action == "replace-lamp":
        return _one(
            uv.replace_lamp(
                store,
                actor,
                args.unit_code,
                disposal_ref=args.disposal_ref,
                replaced_on=args.replaced_on,
                notes=args.notes,
            )
        )
    if args.action == "events":
        return _rows(
            uv.list_events(store, unit_code=args.unit, kind=args.kind),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("disposal_ref", "DISPOSAL"),
            ],
        )
    if args.action == "incidents":
        return _rows(
            uv.list_incidents(store, unit_code=args.unit, status=args.status),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action == "restart":
        return _one(
            uv.restart_unit(
                store,
                actor,
                args.unit_code,
                cause=args.cause,
                approver=args.approver,
                restarted_on=args.restarted_on,
            )
        )
    if args.action in ("dose-plan", "flow-plan"):
        return _one(
            uv.dose_plan(
                store,
                args.unit_code,
                flow_lph=args.flow_lph,
                uvt_percent=args.uvt_percent,
                as_of=args.as_of,
            )
        )
    if args.action == "due":
        return _one(uv.uv_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(uv.uv_report(store, as_of=args.as_of))
    return None
