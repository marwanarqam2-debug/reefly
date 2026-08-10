"""Solar commands: arrays, readings, faults, cleaning, payback."""

from __future__ import annotations

import argparse

from reefly import solar
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "solar", help="solar generation: arrays, yield, faults, payback"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    array = cmd_sub.add_parser("array-create")
    array.add_argument("code")
    array.add_argument("--name", required=True)
    array.add_argument("--location", choices=solar.ARRAY_LOCATIONS, default="roof")
    array.add_argument("--panels", type=int, required=True)
    array.add_argument("--panel-watt-peak", type=float, default=400.0)
    array.add_argument("--inverter-kw", type=float, required=True)
    array.add_argument("--tilt", type=float, default=35.0)
    array.add_argument("--azimuth", type=float, default=180.0)
    array.add_argument("--installed-on")
    array.add_argument("--install-cost", default="0")
    array.add_argument("--degradation-percent", type=float, default=0.5)
    array.add_argument("--export-tariff-cents", type=float, default=0.0)
    array.add_argument("--meter")
    array.add_argument("--notes", default="")
    arrays = cmd_sub.add_parser("arrays")
    arrays.add_argument("--status")
    one_array = cmd_sub.add_parser("array")
    one_array.add_argument("code")
    status = cmd_sub.add_parser("array-status")
    status.add_argument("code")
    status.add_argument("status", choices=solar.ARRAY_STATUSES)
    reading = cmd_sub.add_parser("reading")
    reading.add_argument("array_code")
    reading.add_argument("--cumulative-kwh", type=float, required=True)
    reading.add_argument("--cumulative-exported-kwh", type=float)
    reading.add_argument("--read-on")
    readings = cmd_sub.add_parser("readings")
    readings.add_argument("array_code")
    fault = cmd_sub.add_parser("fault-open")
    fault.add_argument("array_code")
    fault.add_argument("--kind", choices=solar.FAULT_KINDS, required=True)
    fault.add_argument("--opened-on")
    fault.add_argument("--notes", default="")
    resolve = cmd_sub.add_parser("fault-resolve")
    resolve.add_argument("fault_id", type=int)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--resolved-on")
    resolve.add_argument("--cost", default="0")
    faults = cmd_sub.add_parser("faults")
    faults.add_argument("--open", action="store_true")
    cleaning = cmd_sub.add_parser("cleaning")
    cleaning.add_argument("array_code")
    cleaning.add_argument(
        "--method", choices=solar.CLEANING_METHODS, default="manual-wash"
    )
    cleaning.add_argument("--cleaned-on")
    cleaning.add_argument("--cost", default="0")
    cleaning.add_argument("--notes", default="")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "solar":
        return None
    if args.action == "array-create":
        return _one(
            solar.create_array(
                store,
                actor,
                code=args.code,
                name=args.name,
                location=args.location,
                panel_count=args.panels,
                panel_watt_peak=args.panel_watt_peak,
                inverter_kw=args.inverter_kw,
                tilt_deg=args.tilt,
                azimuth_deg=args.azimuth,
                installed_on=args.installed_on,
                install_cost=args.install_cost,
                degradation_percent_per_year=args.degradation_percent,
                export_tariff_cents_per_kwh=args.export_tariff_cents,
                meter_code=args.meter,
                notes=args.notes,
            )
        )
    if args.action == "arrays":
        return _rows(
            solar.list_arrays(store, status=args.status),
            [
                ("code", "CODE"),
                ("location", "LOCATION"),
                ("status", "STATUS"),
                ("capacity_kwp", "KWP"),
                ("total_generation_kwh", "GENERATED_KWH"),
                ("total_savings_cents", "SAVED_CENTS"),
                ("open_faults", "OPEN_FAULTS"),
            ],
        )
    if args.action == "array":
        return _one(solar.get_array(store, args.code))
    if args.action == "array-status":
        return _one(solar.set_array_status(store, actor, args.code, args.status))
    if args.action == "reading":
        return _one(
            solar.record_reading(
                store,
                actor,
                args.array_code,
                read_on=args.read_on,
                cumulative_kwh=args.cumulative_kwh,
                cumulative_exported_kwh=args.cumulative_exported_kwh,
            )
        )
    if args.action == "readings":
        return _rows(
            solar.list_readings(store, args.array_code),
            [
                ("id", "ID"),
                ("read_on", "READ_ON"),
                ("generation_kwh", "GENERATED"),
                ("expected_kwh", "EXPECTED"),
                ("performance_ratio", "RATIO"),
                ("verdict", "VERDICT"),
                ("savings_cents", "SAVED_CENTS"),
            ],
        )
    if args.action == "fault-open":
        return _one(
            solar.open_fault(
                store,
                actor,
                args.array_code,
                kind=args.kind,
                opened_on=args.opened_on,
                notes=args.notes,
            )
        )
    if args.action == "fault-resolve":
        return _one(
            solar.resolve_fault(
                store,
                actor,
                args.fault_id,
                resolution=args.resolution,
                resolved_on=args.resolved_on,
                cost=args.cost,
            )
        )
    if args.action == "faults":
        return _rows(
            solar.list_faults(store, open_only=args.open),
            [
                ("id", "ID"),
                ("array_code", "ARRAY"),
                ("kind", "KIND"),
                ("opened_on", "OPENED"),
                ("resolved_on", "RESOLVED"),
                ("cost_cents", "COST_CENTS"),
            ],
        )
    if args.action == "cleaning":
        return _one(
            solar.record_cleaning(
                store,
                actor,
                args.array_code,
                cleaned_on=args.cleaned_on,
                method=args.method,
                cost=args.cost,
                notes=args.notes,
            )
        )
    if args.action == "due":
        return _one(solar.solar_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(solar.solar_report(store, as_of=args.as_of))
    return None
