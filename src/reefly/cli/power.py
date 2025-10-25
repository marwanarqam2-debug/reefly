"""Backup power commands."""

from __future__ import annotations

import argparse

from reefly import power
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store

_SERVICE_COMMANDS = (
    ("service", power.service, "serviced_on"),
    ("fuel-polish", power.polish_fuel, "polished_on"),
    ("battery-replacement", power.replace_battery, "replaced_on"),
    ("load-bank-test", power.load_bank_test, "tested_on"),
)


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("power", help="backup power and generators")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("generator-create")
    create.add_argument("code")
    create.add_argument(
        "--fuel-type",
        choices=("diesel", "natural-gas", "propane"),
        default="diesel",
    )
    create.add_argument("--rated-kw", type=float, required=True)
    create.add_argument("--derating-percent", type=float, default=0.0)
    create.add_argument("--nominal-voltage-v", type=float, default=400.0)
    create.add_argument("--nominal-frequency-hz", type=float, default=50.0)
    create.add_argument("--fuel-capacity-litres", type=float)
    create.add_argument("--fuel-level-litres", type=float)
    create.add_argument("--consumption-litres-per-kwh", type=float)
    create.add_argument("--ups-kwh", type=float, default=0.0)
    create.add_argument("--run-hours", type=float, default=0.0)
    create.add_argument("--installed-on")
    create.add_argument("--exercised-on")
    create.add_argument("--fuel-polished-on")
    create.add_argument("--battery-installed-on")
    create.add_argument("--notes", default="")
    generators = cmd_sub.add_parser("generators")
    generators.add_argument("--status")
    show = cmd_sub.add_parser("generator-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    load = cmd_sub.add_parser("load-add")
    load.add_argument("generator_code")
    load.add_argument("code")
    load.add_argument("--name", required=True)
    load.add_argument("--kw", type=float, required=True)
    load.add_argument(
        "--priority",
        choices=("critical", "essential", "deferrable"),
        default="critical",
    )
    load.add_argument("--tank")
    load.add_argument("--on-ups", action="store_true")
    load.add_argument("--max-outage-minutes", type=float)
    load.add_argument("--notes", default="")
    loads = cmd_sub.add_parser("loads")
    loads.add_argument("--generator")
    loads.add_argument("--priority")
    test = cmd_sub.add_parser("test")
    test.add_argument("generator_code")
    test.add_argument("--duration-minutes", type=float, required=True)
    test.add_argument("--load-kw", type=float, required=True)
    test.add_argument("--start-seconds", type=float, required=True)
    test.add_argument("--voltage-v", type=float, required=True)
    test.add_argument("--frequency-hz", type=float, required=True)
    test.add_argument("--coolant-temp-c", type=float)
    test.add_argument("--oil-pressure-bar", type=float)
    test.add_argument("--fuel-used-litres", type=float)
    test.add_argument("--tested-on")
    test.add_argument("--notes", default="")
    tests = cmd_sub.add_parser("tests")
    tests.add_argument("--generator")
    tests.add_argument("--limit", type=int, default=100)
    outage = cmd_sub.add_parser("outage")
    outage.add_argument("generator_code")
    outage.add_argument("--started-on", required=True)
    outage.add_argument("--duration-minutes", type=float, required=True)
    outage.add_argument(
        "--cause",
        choices=("grid-failure", "planned", "equipment-fault", "storm"),
        default="grid-failure",
    )
    outage.add_argument("--failed-to-start", action="store_true")
    outage.add_argument("--load-served-kw", type=float, default=0.0)
    outage.add_argument("--fuel-used-litres", type=float)
    outage.add_argument("--notes", default="")
    outages = cmd_sub.add_parser("outages")
    outages.add_argument("--generator")
    outages.add_argument("--limit", type=int, default=100)
    delivery = cmd_sub.add_parser("fuel-delivery")
    delivery.add_argument("generator_code")
    delivery.add_argument("--amount-litres", type=float, required=True)
    delivery.add_argument("--delivered-on")
    delivery.add_argument("--notes", default="")
    for name, _func, date_arg in _SERVICE_COMMANDS:
        service = cmd_sub.add_parser(name)
        service.add_argument("generator_code")
        service.add_argument(f"--{date_arg.replace('_', '-')}")
        service.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("--generator")
    events.add_argument("--kind")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--generator")
    incidents.add_argument("--status")
    plan = cmd_sub.add_parser("plan")
    plan.add_argument("generator_code")
    plan.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "power":
        return None
    if args.action == "generator-create":
        return _one(
            power.create_generator(
                store,
                actor,
                code=args.code,
                fuel_type=args.fuel_type,
                rated_kw=args.rated_kw,
                derating_percent=args.derating_percent,
                nominal_voltage_v=args.nominal_voltage_v,
                nominal_frequency_hz=args.nominal_frequency_hz,
                fuel_capacity_litres=args.fuel_capacity_litres,
                fuel_level_litres=args.fuel_level_litres,
                consumption_litres_per_kwh=args.consumption_litres_per_kwh,
                ups_kwh=args.ups_kwh,
                run_hours=args.run_hours,
                installed_on=args.installed_on,
                exercised_on=args.exercised_on,
                fuel_polished_on=args.fuel_polished_on,
                battery_installed_on=args.battery_installed_on,
                notes=args.notes,
            )
        )
    if args.action == "generators":
        return _rows(
            power.list_generators(store, status=args.status),
            [
                ("code", "CODE"),
                ("fuel_type", "FUEL"),
                ("status", "STATUS"),
                ("derated_capacity_kw", "CAPACITY_KW"),
                ("committed_kw", "COMMITTED_KW"),
                ("fuel_percent", "FUEL%"),
                ("autonomy_hours", "AUTONOMY_H"),
                ("last_test_verdict", "TEST"),
            ],
        )
    if args.action == "generator-show":
        return _one(power.get_generator(store, args.code))
    if args.action == "status":
        return _one(
            power.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "load-add":
        return _one(
            power.add_load(
                store,
                actor,
                args.generator_code,
                code=args.code,
                name=args.name,
                kw=args.kw,
                priority=args.priority,
                tank_code=args.tank,
                on_ups=args.on_ups,
                max_outage_minutes=args.max_outage_minutes,
                notes=args.notes,
            )
        )
    if args.action == "loads":
        return _rows(
            power.list_loads(
                store, generator_code=args.generator, priority=args.priority
            ),
            [
                ("code", "CODE"),
                ("generator_code", "GENERATOR"),
                ("tank_code", "TANK"),
                ("name", "NAME"),
                ("kw", "KW"),
                ("priority", "PRIORITY"),
                ("on_ups", "UPS"),
            ],
        )
    if args.action == "test":
        return _one(
            power.record_test(
                store,
                actor,
                args.generator_code,
                duration_minutes=args.duration_minutes,
                load_kw=args.load_kw,
                start_seconds=args.start_seconds,
                voltage_v=args.voltage_v,
                frequency_hz=args.frequency_hz,
                coolant_temp_c=args.coolant_temp_c,
                oil_pressure_bar=args.oil_pressure_bar,
                fuel_used_litres=args.fuel_used_litres,
                tested_on=args.tested_on,
                notes=args.notes,
            )
        )
    if args.action == "tests":
        return _rows(
            power.list_tests(store, generator_code=args.generator, limit=args.limit),
            [
                ("id", "ID"),
                ("generator_code", "GENERATOR"),
                ("tested_on", "ON"),
                ("load_percent", "LOAD%"),
                ("start_seconds", "START_S"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "outage":
        return _one(
            power.record_outage(
                store,
                actor,
                args.generator_code,
                started_on=args.started_on,
                duration_minutes=args.duration_minutes,
                cause=args.cause,
                generator_started=not args.failed_to_start,
                load_served_kw=args.load_served_kw,
                fuel_used_litres=args.fuel_used_litres,
                notes=args.notes,
            )
        )
    if args.action == "outages":
        return _rows(
            power.list_outages(store, generator_code=args.generator, limit=args.limit),
            [
                ("id", "ID"),
                ("generator_code", "GENERATOR"),
                ("started_on", "ON"),
                ("duration_minutes", "MINUTES"),
                ("cause", "CAUSE"),
                ("outcome", "OUTCOME"),
            ],
        )
    if args.action == "fuel-delivery":
        return _one(
            power.deliver_fuel(
                store,
                actor,
                args.generator_code,
                amount_litres=args.amount_litres,
                delivered_on=args.delivered_on,
                notes=args.notes,
            )
        )
    for name, func, date_arg in _SERVICE_COMMANDS:
        if args.action == name:
            return _one(
                func(
                    store,
                    actor,
                    args.generator_code,
                    **{date_arg: getattr(args, date_arg)},
                    notes=args.notes,
                )
            )
    if args.action == "events":
        return _rows(
            power.list_events(store, generator_code=args.generator, kind=args.kind),
            [
                ("id", "ID"),
                ("generator_code", "GENERATOR"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("amount_litres", "LITRES"),
            ],
        )
    if args.action == "incidents":
        return _rows(
            power.list_incidents(
                store, generator_code=args.generator, status=args.status
            ),
            [
                ("id", "ID"),
                ("generator_code", "GENERATOR"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action == "plan":
        return _one(power.power_plan(store, args.generator_code, as_of=args.as_of))
    if args.action == "due":
        return _one(power.power_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(power.power_report(store, as_of=args.as_of))
    return None
