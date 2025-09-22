"""Protein skimmer commands."""

from __future__ import annotations

import argparse

from reefly import skimmer
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store

_SERVICE_COMMANDS = (
    ("cup-empty", skimmer.empty_cup, "emptied_on"),
    ("neck-clean", skimmer.clean_neck, "cleaned_on"),
    ("airline-clean", skimmer.clean_airline, "cleaned_on"),
    ("pump-service", skimmer.service_pump, "serviced_on"),
)


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("skimmer", help="protein skimming (foam fractionation)")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("unit-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument(
        "--kind",
        choices=("needle-wheel", "venturi", "beckett", "air-stone"),
        default="needle-wheel",
    )
    create.add_argument("--rated-tank-volume-litres", type=float, required=True)
    create.add_argument("--neck-diameter-cm", type=float, required=True)
    create.add_argument("--body-diameter-cm", type=float, required=True)
    create.add_argument("--pump-flow-lph", type=float, required=True)
    create.add_argument("--rated-air-lph", type=float, required=True)
    create.add_argument("--cup-capacity-litres", type=float, required=True)
    create.add_argument("--cup-level-litres", type=float, default=0.0)
    create.add_argument("--target-foam-height-cm", type=float, default=10.0)
    create.add_argument("--installed-on")
    create.add_argument("--neck-cleaned-on")
    create.add_argument("--airline-cleaned-on")
    create.add_argument("--pump-serviced-on")
    create.add_argument("--notes", default="")
    units = cmd_sub.add_parser("units")
    units.add_argument("--status")
    units.add_argument("--tank")
    show = cmd_sub.add_parser("unit-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("unit_code")
    reading.add_argument("--air-lph", type=float, required=True)
    reading.add_argument("--water-flow-lph", type=float, required=True)
    reading.add_argument("--skimmate-litres", type=float, required=True)
    reading.add_argument("--salinity-ppt", type=float, required=True)
    reading.add_argument("--foam-height-cm", type=float, required=True)
    reading.add_argument("--period-days", type=float)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("--unit")
    readings.add_argument("--limit", type=int, default=100)
    for name, _func, date_arg in _SERVICE_COMMANDS:
        service = cmd_sub.add_parser(name)
        service.add_argument("unit_code")
        service.add_argument(f"--{date_arg.replace('_', '-')}")
        service.add_argument("--notes", default="")
    adjust = cmd_sub.add_parser("adjust")
    adjust.add_argument("unit_code")
    adjust.add_argument("--foam-height-cm", type=float, required=True)
    adjust.add_argument("--adjusted-on")
    adjust.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("--unit")
    events.add_argument("--kind")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--unit")
    incidents.add_argument("--status")
    plan = cmd_sub.add_parser("plan")
    plan.add_argument("unit_code")
    plan.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "skimmer":
        return None
    if args.action == "unit-create":
        return _one(
            skimmer.create_unit(
                store,
                actor,
                code=args.code,
                tank_code=args.tank,
                kind=args.kind,
                rated_tank_volume_litres=args.rated_tank_volume_litres,
                neck_diameter_cm=args.neck_diameter_cm,
                body_diameter_cm=args.body_diameter_cm,
                pump_flow_lph=args.pump_flow_lph,
                rated_air_lph=args.rated_air_lph,
                cup_capacity_litres=args.cup_capacity_litres,
                cup_level_litres=args.cup_level_litres,
                target_foam_height_cm=args.target_foam_height_cm,
                installed_on=args.installed_on,
                neck_cleaned_on=args.neck_cleaned_on,
                airline_cleaned_on=args.airline_cleaned_on,
                pump_serviced_on=args.pump_serviced_on,
                notes=args.notes,
            )
        )
    if args.action == "units":
        return _rows(
            skimmer.list_units(store, status=args.status, tank_code=args.tank),
            [
                ("code", "CODE"),
                ("tank_code", "TANK"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("cup_percent", "CUP%"),
                ("last_air_health_percent", "AIR%"),
                ("last_verdict", "VERDICT"),
            ],
        )
    if args.action == "unit-show":
        return _one(skimmer.get_unit(store, args.code))
    if args.action == "status":
        return _one(
            skimmer.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "reading":
        return _one(
            skimmer.record_reading(
                store,
                actor,
                args.unit_code,
                air_lph=args.air_lph,
                water_flow_lph=args.water_flow_lph,
                skimmate_litres=args.skimmate_litres,
                salinity_ppt=args.salinity_ppt,
                foam_height_cm=args.foam_height_cm,
                period_days=args.period_days,
                read_on=args.read_on,
                notes=args.notes,
            )
        )
    if args.action == "readings":
        return _rows(
            skimmer.list_readings(store, unit_code=args.unit, limit=args.limit),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("read_on", "ON"),
                ("air_health_percent", "AIR%"),
                ("skimmate_rate_litres_day", "SKIMMATE_L_DAY"),
                ("salt_loss_kg", "SALT_KG"),
                ("verdict", "VERDICT"),
            ],
        )
    for name, func, date_arg in _SERVICE_COMMANDS:
        if args.action == name:
            return _one(
                func(
                    store,
                    actor,
                    args.unit_code,
                    **{date_arg: getattr(args, date_arg)},
                    notes=args.notes,
                )
            )
    if args.action == "adjust":
        return _one(
            skimmer.adjust_foam(
                store,
                actor,
                args.unit_code,
                foam_height_cm=args.foam_height_cm,
                adjusted_on=args.adjusted_on,
                notes=args.notes,
            )
        )
    if args.action == "events":
        return _rows(
            skimmer.list_events(store, unit_code=args.unit, kind=args.kind),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("cup_level_before", "CUP_BEFORE_L"),
            ],
        )
    if args.action == "incidents":
        return _rows(
            skimmer.list_incidents(store, unit_code=args.unit, status=args.status),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action == "plan":
        return _one(skimmer.skimmer_plan(store, args.unit_code, as_of=args.as_of))
    if args.action == "due":
        return _one(skimmer.skimmer_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(skimmer.skimmer_report(store, as_of=args.as_of))
    return None
