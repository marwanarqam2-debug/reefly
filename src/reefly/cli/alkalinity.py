"""Alkalinity/calcium dosing commands."""

from __future__ import annotations

import argparse

from reefly import alkalinity
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store

_SERVICE_COMMANDS = (
    ("co2-change", alkalinity.change_co2, "changed_on"),
    ("probe-calibration", alkalinity.calibrate_probe, "calibrated_on"),
    ("pump-calibration", alkalinity.calibrate_pump, "calibrated_on"),
)


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("alkalinity", help="alkalinity and calcium dosing")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("system-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument(
        "--method",
        choices=("calcium-reactor", "kalkwasser", "two-part"),
        required=True,
    )
    create.add_argument("--target-alk-dkh", type=float, default=8.0)
    create.add_argument("--target-calcium-ppm", type=float, default=420.0)
    create.add_argument("--demand-dkh-day", type=float, required=True)
    create.add_argument("--consumable-capacity", type=float, required=True)
    create.add_argument("--consumable-level", type=float)
    create.add_argument("--chamber-volume-litres", type=float)
    create.add_argument("--co2-cylinder-kg", type=float)
    create.add_argument("--evaporation-litres-day", type=float)
    create.add_argument("--solution-meq-per-litre", type=float)
    create.add_argument("--installed-on")
    create.add_argument("--probe-calibrated-on")
    create.add_argument("--pump-calibrated-on")
    create.add_argument("--notes", default="")
    systems = cmd_sub.add_parser("systems")
    systems.add_argument("--status")
    systems.add_argument("--tank")
    show = cmd_sub.add_parser("system-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("system_code")
    reading.add_argument("--alk-dkh", type=float, required=True)
    reading.add_argument("--calcium-ppm", type=float, required=True)
    reading.add_argument("--ph", type=float, required=True)
    reading.add_argument("--magnesium-ppm", type=float)
    reading.add_argument("--effluent-alk-dkh", type=float)
    reading.add_argument("--effluent-flow-lph", type=float)
    reading.add_argument("--chamber-ph", type=float)
    reading.add_argument("--co2-bubbles-per-min", type=float)
    reading.add_argument("--dose-litres-day", type=float)
    reading.add_argument("--period-days", type=float)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("--system")
    readings.add_argument("--limit", type=int, default=100)
    refill = cmd_sub.add_parser("refill")
    refill.add_argument("system_code")
    refill.add_argument("--amount", type=float, required=True)
    refill.add_argument("--refilled-on")
    refill.add_argument("--notes", default="")
    for name, _func, date_arg in _SERVICE_COMMANDS:
        service = cmd_sub.add_parser(name)
        service.add_argument("system_code")
        service.add_argument(f"--{date_arg.replace('_', '-')}")
        service.add_argument("--notes", default="")
    adjust = cmd_sub.add_parser("adjust")
    adjust.add_argument("system_code")
    adjust.add_argument("--demand-dkh-day", type=float, required=True)
    adjust.add_argument("--adjusted-on")
    adjust.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("--system")
    events.add_argument("--kind")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--system")
    incidents.add_argument("--status")
    plan = cmd_sub.add_parser("plan")
    plan.add_argument("system_code")
    plan.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "alkalinity":
        return None
    if args.action == "system-create":
        return _one(
            alkalinity.create_system(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                method=args.method,
                target_alk_dkh=args.target_alk_dkh,
                target_calcium_ppm=args.target_calcium_ppm,
                demand_dkh_day=args.demand_dkh_day,
                consumable_capacity=args.consumable_capacity,
                consumable_level=args.consumable_level,
                chamber_volume_litres=args.chamber_volume_litres,
                co2_cylinder_kg=args.co2_cylinder_kg,
                evaporation_litres_day=args.evaporation_litres_day,
                solution_meq_per_litre=args.solution_meq_per_litre,
                installed_on=args.installed_on,
                probe_calibrated_on=args.probe_calibrated_on,
                pump_calibrated_on=args.pump_calibrated_on,
                notes=args.notes,
            )
        )
    if args.action == "systems":
        return _rows(
            alkalinity.list_systems(store, status=args.status, tank_code=args.tank),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("method", "METHOD"),
                ("status", "STATUS"),
                ("last_alk_dkh", "ALK_DKH"),
                ("last_balance_dkh_day", "BALANCE"),
                ("consumable_percent", "CONSUMABLE%"),
                ("last_verdict", "VERDICT"),
            ],
        )
    if args.action == "system-show":
        return _one(alkalinity.get_system(store, args.code))
    if args.action == "status":
        return _one(
            alkalinity.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "reading":
        return _one(
            alkalinity.record_reading(
                store,
                actor,
                args.system_code,
                alk_dkh=args.alk_dkh,
                calcium_ppm=args.calcium_ppm,
                ph=args.ph,
                magnesium_ppm=args.magnesium_ppm,
                effluent_alk_dkh=args.effluent_alk_dkh,
                effluent_flow_lph=args.effluent_flow_lph,
                chamber_ph=args.chamber_ph,
                co2_bubbles_per_min=args.co2_bubbles_per_min,
                dose_litres_day=args.dose_litres_day,
                period_days=args.period_days,
                read_on=args.read_on,
                notes=args.notes,
            )
        )
    if args.action == "readings":
        return _rows(
            alkalinity.list_readings(store, system_code=args.system, limit=args.limit),
            [
                ("id", "ID"),
                ("system_code", "SYSTEM"),
                ("read_on", "ON"),
                ("alk_dkh", "ALK_DKH"),
                ("delivery_dkh_day", "DELIVERY"),
                ("balance_dkh_day", "BALANCE"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "refill":
        return _one(
            alkalinity.refill(
                store,
                actor,
                args.system_code,
                amount=args.amount,
                refilled_on=args.refilled_on,
                notes=args.notes,
            )
        )
    for name, func, date_arg in _SERVICE_COMMANDS:
        if args.action == name:
            return _one(
                func(
                    store,
                    actor,
                    args.system_code,
                    **{date_arg: getattr(args, date_arg)},
                    notes=args.notes,
                )
            )
    if args.action == "adjust":
        return _one(
            alkalinity.adjust_demand(
                store,
                actor,
                args.system_code,
                demand_dkh_day=args.demand_dkh_day,
                adjusted_on=args.adjusted_on,
                notes=args.notes,
            )
        )
    if args.action == "events":
        return _rows(
            alkalinity.list_events(store, system_code=args.system, kind=args.kind),
            [
                ("id", "ID"),
                ("system_code", "SYSTEM"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("amount", "AMOUNT"),
            ],
        )
    if args.action == "incidents":
        return _rows(
            alkalinity.list_incidents(
                store, system_code=args.system, status=args.status
            ),
            [
                ("id", "ID"),
                ("system_code", "SYSTEM"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action == "plan":
        return _one(
            alkalinity.alkalinity_plan(store, args.system_code, as_of=args.as_of)
        )
    if args.action == "due":
        return _one(alkalinity.alkalinity_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(alkalinity.alkalinity_report(store, as_of=args.as_of))
    return None
