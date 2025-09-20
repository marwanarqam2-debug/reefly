"""RO/DI water production commands."""

from __future__ import annotations

import argparse

from reefly import rodi
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store

_SERVICE_COMMANDS = (
    ("resin-change", rodi.change_resin, "changed_on"),
    ("membrane-replace", rodi.replace_membranes, "replaced_on"),
    ("prefilter-change", rodi.change_prefilter, "changed_on"),
    ("carbon-change", rodi.change_carbon, "changed_on"),
    ("sanitize", rodi.sanitize, "sanitized_on"),
)


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("rodi", help="RO/DI water production plant")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    create = cmd_sub.add_parser("unit-create")
    create.add_argument("code")
    create.add_argument(
        "--membrane-class",
        choices=("tap-water", "brackish", "seawater"),
        default="tap-water",
    )
    create.add_argument("--membrane-count", type=int, required=True)
    create.add_argument("--membrane-size-inches", type=float, required=True)
    create.add_argument("--rated-flow-lph", type=float, required=True)
    create.add_argument("--rated-recovery-percent", type=float, required=True)
    create.add_argument("--sediment-micron", type=float, default=5.0)
    create.add_argument("--carbon-micron", type=float, default=5.0)
    create.add_argument("--carbon-volume-litres", type=float, required=True)
    create.add_argument("--resin-volume-litres", type=float, required=True)
    create.add_argument("--storage-capacity-litres", type=float, required=True)
    create.add_argument("--storage-level-litres", type=float, default=0.0)
    create.add_argument("--baseline-rejection-percent", type=float)
    create.add_argument("--installed-on")
    create.add_argument("--membrane-installed-on")
    create.add_argument("--resin-installed-on")
    create.add_argument("--prefilter-installed-on")
    create.add_argument("--carbon-installed-on")
    create.add_argument("--sanitized-on")
    create.add_argument("--notes", default="")
    units = cmd_sub.add_parser("units")
    units.add_argument("--status")
    units.add_argument("--membrane-class")
    show = cmd_sub.add_parser("unit-show")
    show.add_argument("code")
    status = cmd_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("unit_code")
    reading.add_argument("--feed-tds-ppm", type=float, required=True)
    reading.add_argument("--product-tds-ppm", type=float, required=True)
    reading.add_argument("--di-tds-ppm", type=float, required=True)
    reading.add_argument("--feed-pressure-bar", type=float, required=True)
    reading.add_argument("--temperature-c", type=float, required=True)
    reading.add_argument("--product-flow-lph", type=float, required=True)
    reading.add_argument("--product-volume-litres", type=float, required=True)
    reading.add_argument("--feed-flow-lph", type=float)
    reading.add_argument("--prefilter-pressure-drop-bar", type=float)
    reading.add_argument("--feed-chlorine-mg-l", type=float)
    reading.add_argument("--run-hours", type=float)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("--unit")
    readings.add_argument("--limit", type=int, default=100)
    draw = cmd_sub.add_parser("draw")
    draw.add_argument("unit_code")
    draw.add_argument(
        "--purpose",
        choices=("salt-mixing", "top-off", "rinse", "other"),
        required=True,
    )
    draw.add_argument("--volume-litres", type=float, required=True)
    draw.add_argument("--drawn-on")
    draw.add_argument("--notes", default="")
    draws = cmd_sub.add_parser("draws")
    draws.add_argument("--unit")
    draws.add_argument("--limit", type=int, default=100)
    for name, _func, date_arg in _SERVICE_COMMANDS:
        service = cmd_sub.add_parser(name)
        service.add_argument("unit_code")
        service.add_argument(f"--{date_arg.replace('_', '-')}")
        service.add_argument("--notes", default="")
    clean = cmd_sub.add_parser("membrane-clean")
    clean.add_argument("unit_code")
    clean.add_argument("--normalized-flow-before-lph", type=float, required=True)
    clean.add_argument("--normalized-flow-after-lph", type=float, required=True)
    clean.add_argument("--cleaned-on")
    clean.add_argument("--notes", default="")
    events = cmd_sub.add_parser("events")
    events.add_argument("--unit")
    events.add_argument("--kind")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--unit")
    incidents.add_argument("--status")
    for name in ("plan", "production-plan"):
        plan = cmd_sub.add_parser(name)
        plan.add_argument("unit_code")
        plan.add_argument("--as-of")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "rodi":
        return None
    if args.action == "unit-create":
        return _one(
            rodi.create_unit(
                store,
                actor,
                code=args.code,
                membrane_class=args.membrane_class,
                membrane_count=args.membrane_count,
                membrane_size_inches=args.membrane_size_inches,
                rated_flow_lph=args.rated_flow_lph,
                rated_recovery_percent=args.rated_recovery_percent,
                sediment_micron=args.sediment_micron,
                carbon_micron=args.carbon_micron,
                carbon_volume_litres=args.carbon_volume_litres,
                resin_volume_litres=args.resin_volume_litres,
                storage_capacity_litres=args.storage_capacity_litres,
                storage_level_litres=args.storage_level_litres,
                baseline_rejection_percent=args.baseline_rejection_percent,
                installed_on=args.installed_on,
                membrane_installed_on=args.membrane_installed_on,
                resin_installed_on=args.resin_installed_on,
                prefilter_installed_on=args.prefilter_installed_on,
                carbon_installed_on=args.carbon_installed_on,
                sanitized_on=args.sanitized_on,
                notes=args.notes,
            )
        )
    if args.action == "units":
        return _rows(
            rodi.list_units(
                store, status=args.status, membrane_class=args.membrane_class
            ),
            [
                ("code", "CODE"),
                ("membrane_class", "CLASS"),
                ("status", "STATUS"),
                ("last_rejection_percent", "REJECTION%"),
                ("resin_remaining_percent", "RESIN%"),
                ("storage_level_litres", "STORAGE_L"),
                ("last_verdict", "VERDICT"),
            ],
        )
    if args.action == "unit-show":
        return _one(rodi.get_unit(store, args.code))
    if args.action == "status":
        return _one(
            rodi.set_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "reading":
        return _one(
            rodi.record_reading(
                store,
                actor,
                args.unit_code,
                feed_tds_ppm=args.feed_tds_ppm,
                product_tds_ppm=args.product_tds_ppm,
                di_tds_ppm=args.di_tds_ppm,
                feed_pressure_bar=args.feed_pressure_bar,
                temperature_c=args.temperature_c,
                product_flow_lph=args.product_flow_lph,
                product_volume_litres=args.product_volume_litres,
                feed_flow_lph=args.feed_flow_lph,
                prefilter_pressure_drop_bar=args.prefilter_pressure_drop_bar,
                feed_chlorine_mg_l=args.feed_chlorine_mg_l,
                run_hours=args.run_hours,
                read_on=args.read_on,
                notes=args.notes,
            )
        )
    if args.action == "readings":
        return _rows(
            rodi.list_readings(store, unit_code=args.unit, limit=args.limit),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("read_on", "ON"),
                ("rejection_percent", "REJECTION%"),
                ("di_tds_ppm", "DI_PPM"),
                ("verdict", "VERDICT"),
            ],
        )
    if args.action == "draw":
        return _one(
            rodi.draw_water(
                store,
                actor,
                args.unit_code,
                purpose=args.purpose,
                volume_litres=args.volume_litres,
                drawn_on=args.drawn_on,
                notes=args.notes,
            )
        )
    if args.action == "draws":
        return _rows(
            rodi.list_draws(store, unit_code=args.unit, limit=args.limit),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("drawn_on", "ON"),
                ("purpose", "PURPOSE"),
                ("volume_litres", "LITRES"),
                ("level_after_litres", "LEVEL_L"),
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
    if args.action == "membrane-clean":
        return _one(
            rodi.clean_membranes(
                store,
                actor,
                args.unit_code,
                normalized_flow_before_lph=args.normalized_flow_before_lph,
                normalized_flow_after_lph=args.normalized_flow_after_lph,
                cleaned_on=args.cleaned_on,
                notes=args.notes,
            )
        )
    if args.action == "events":
        return _rows(
            rodi.list_events(store, unit_code=args.unit, kind=args.kind),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("event_on", "ON"),
                ("flow_recovery_percent", "FLOW_RECOVERY%"),
            ],
        )
    if args.action == "incidents":
        return _rows(
            rodi.list_incidents(store, unit_code=args.unit, status=args.status),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("status", "STATUS"),
                ("cause", "CAUSE"),
            ],
        )
    if args.action in ("plan", "production-plan"):
        return _one(rodi.production_plan(store, args.unit_code, as_of=args.as_of))
    if args.action == "due":
        return _one(rodi.rodi_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(rodi.rodi_report(store, as_of=args.as_of))
    return None
