"""Ozone and ORP control commands."""

from __future__ import annotations

import argparse

from reefly import ozone
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("ozone", help="ozone and ORP control")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("system-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--capacity-g-h", type=float, required=True)
    create.add_argument("--contactor-litres", type=float, required=True)
    create.add_argument("--orp-min-mv", type=float, default=300.0)
    create.add_argument("--orp-max-mv", type=float, default=400.0)
    create.add_argument("--no-carbon-polishing", action="store_true")
    create.add_argument("--installed-on")
    create.add_argument("--notes", default="")
    systems = cmd_sub.add_parser("systems")
    systems.add_argument("--tank")
    systems.add_argument("--status")
    show = cmd_sub.add_parser("system-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("system_code")
    reading.add_argument("--orp-mv", type=float, required=True)
    reading.add_argument("--residual-mg-l", type=float, required=True)
    reading.add_argument("--dose-g-h", type=float, default=0.0)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("--system")
    readings.add_argument("--limit", type=int, default=100)
    test = cmd_sub.add_parser("interlock-test")
    test.add_argument("system_code")
    test.add_argument("--flow-switch", choices=("pass", "fail"), required=True)
    test.add_argument("--residual-sensor", choices=("pass", "fail"), required=True)
    test.add_argument("--carbon-bed", choices=("pass", "fail"), required=True)
    test.add_argument("--vent-destruct", choices=("pass", "fail"), required=True)
    test.add_argument("--tested-on")
    test.add_argument("--notes", default="")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--system")
    incidents.add_argument("--status")
    restart = cmd_sub.add_parser("restart")
    restart.add_argument("system_code")
    restart.add_argument("--cause", required=True)
    restart.add_argument("--approver", required=True)
    restart.add_argument("--restarted-on")
    plan = cmd_sub.add_parser("dose-plan")
    plan.add_argument("system_code")
    plan.add_argument("--current-orp-mv", type=float)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "ozone":
        return None
    if args.action == "system-create":
        return _one(
            ozone.create_system(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                capacity_g_h=args.capacity_g_h,
                contactor_litres=args.contactor_litres,
                orp_min_mv=args.orp_min_mv,
                orp_max_mv=args.orp_max_mv,
                carbon_polishing=not args.no_carbon_polishing,
                installed_on=args.installed_on,
                notes=args.notes,
            )
        )
    if args.action == "systems":
        return _rows(
            ozone.list_systems(store, tank_code=args.tank, status=args.status),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("status", "STATUS"),
                ("capacity_g_h", "CAP_G_H"),
                ("last_orp_mv", "ORP_MV"),
                ("last_verdict", "VERDICT"),
            ],
        )
    if args.action == "system-show":
        return _one(ozone.get_system(store, args.code))
    if args.action == "status":
        return _one(
            ozone.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "reading":
        return _one(
            ozone.record_reading(
                store,
                actor,
                args.system_code,
                orp_mv=args.orp_mv,
                residual_mg_l=args.residual_mg_l,
                dose_g_h=args.dose_g_h,
                read_on=args.read_on,
                notes=args.notes,
            )
        )
    if args.action == "readings":
        return _rows(
            ozone.list_readings(store, system_code=args.system, limit=args.limit),
            [
                ("id", "ID"),
                ("system_code", "SYSTEM"),
                ("read_on", "ON"),
                ("orp_mv", "ORP_MV"),
                ("residual_mg_l", "RESIDUAL"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "interlock-test":
        return _one(
            ozone.record_interlock_test(
                store,
                actor,
                args.system_code,
                flow_switch=args.flow_switch == "pass",
                residual_sensor=args.residual_sensor == "pass",
                carbon_bed=args.carbon_bed == "pass",
                vent_destruct=args.vent_destruct == "pass",
                tested_on=args.tested_on,
                notes=args.notes,
            )
        )
    if args.action == "incidents":
        return _rows(
            ozone.list_incidents(store, system_code=args.system, status=args.status),
            [
                ("id", "ID"),
                ("system_code", "SYSTEM"),
                ("tripped_on", "TRIPPED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action == "restart":
        return _one(
            ozone.restart_system(
                store,
                actor,
                args.system_code,
                cause=args.cause,
                approver=args.approver,
                restarted_on=args.restarted_on,
            )
        )
    if args.action == "dose-plan":
        return _one(
            ozone.dose_plan(
                store,
                args.system_code,
                current_orp_mv=args.current_orp_mv,
            )
        )
    if args.action == "due":
        return _one(ozone.ozone_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(ozone.ozone_report(store, as_of=args.as_of))
    return None
