"""Water-change, dosing, salt and watercare commands."""

from __future__ import annotations

import argparse

from reefly import (
    watercare,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store
from reefly.values import today_iso


def register(sub: SubParsers) -> None:
    water_change = sub.add_parser("water-change", help="water changes")
    wc_sub = water_change.add_subparsers(dest="action", required=True)
    schedule = wc_sub.add_parser("schedule")
    schedule.add_argument("--tank", required=True)
    schedule.add_argument("--percent", type=float, required=True)
    schedule.add_argument("--interval-days", type=int, required=True)
    schedule.add_argument("--first-due-on")
    schedule.add_argument("--source-salinity", type=float)
    schedule.add_argument("--source-temp", type=float)
    schedule.add_argument("--notes", default="")
    schedules = wc_sub.add_parser("schedules")
    schedules.add_argument("--tank")
    schedules.add_argument("--due-as-of")
    schedules.add_argument("--active", action="store_true", dest="active_only")
    wc_sub.add_parser("due").add_argument("--as-of")
    for verb in ("activate", "deactivate"):
        cmd = wc_sub.add_parser(verb)
        cmd.add_argument("schedule_id", type=int)
        cmd.add_argument("--reason", default="")
    calculate = wc_sub.add_parser("calculate")
    calculate.add_argument("--tank", required=True)
    calculate.add_argument("--percent", type=float, required=True)
    calculate.add_argument("--source-salinity", type=float)
    calculate.add_argument("--source-temp", type=float)
    calculate.add_argument("--nitrate", type=float)
    calculate.add_argument("--salinity", type=float)
    calculate.add_argument("--temperature", type=float)
    record = wc_sub.add_parser("record")
    record.add_argument("--tank", required=True)
    record.add_argument("--percent", type=float)
    record.add_argument("--volume-litres", type=float)
    record.add_argument("--kind", default="routine")
    record.add_argument("--schedule", type=int)
    record.add_argument("--on")
    record.add_argument("--source-salinity", type=float)
    record.add_argument("--source-temp", type=float)
    record.add_argument("--salinity-before", type=float)
    record.add_argument("--salinity-after", type=float)
    record.add_argument("--temperature-before", type=float)
    record.add_argument("--temperature-after", type=float)
    record.add_argument("--nitrate-before", type=float)
    record.add_argument("--reason", default="")
    record.add_argument("--no-salt-stock", action="store_true")
    record.add_argument("--notes", default="")
    history = wc_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--kind")
    history.add_argument("--from", dest="date_from")
    history.add_argument("--to", dest="date_to")
    history.add_argument("--limit", type=int, default=100)

    dosing = sub.add_parser("dosing", help="chemical dosing")
    dosing_sub = dosing.add_subparsers(dest="action", required=True)
    create = dosing_sub.add_parser("product-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--parameter", required=True)
    create.add_argument("--potency", type=float, required=True)
    create.add_argument("--unit", default="ml")
    create.add_argument("--stock", type=float, default=0.0)
    create.add_argument("--reorder-level", type=float, default=0.0)
    create.add_argument("--expires-on")
    create.add_argument("--notes", default="")
    products = dosing_sub.add_parser("products")
    products.add_argument("--parameter")
    products.add_argument("--low-stock", action="store_true")
    show = dosing_sub.add_parser("product")
    show.add_argument("code")
    restock = dosing_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--amount", type=float, required=True)
    restock.add_argument("--expires-on")
    for verb in ("activate", "deactivate"):
        cmd = dosing_sub.add_parser(verb)
        cmd.add_argument("code")
        cmd.add_argument("--reason", default="")
    calculate = dosing_sub.add_parser("calculate")
    calculate.add_argument("--tank", required=True)
    calculate.add_argument("--product", required=True)
    calculate.add_argument("--current", type=float, required=True)
    calculate.add_argument("--target", type=float, required=True)
    plan = dosing_sub.add_parser("plan-create")
    plan.add_argument("--tank", required=True)
    plan.add_argument("--product", required=True)
    plan.add_argument("--target", type=float, required=True)
    plan.add_argument("--dose-amount", type=float, required=True)
    plan.add_argument("--interval-days", type=int, default=1)
    plan.add_argument("--first-due-on")
    plan.add_argument("--notes", default="")
    plans = dosing_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--due-as-of")
    plans.add_argument("--active", action="store_true", dest="active_only")
    dosing_sub.add_parser("due").add_argument("--as-of")
    for verb in ("plan-activate", "plan-deactivate"):
        cmd = dosing_sub.add_parser(verb)
        cmd.add_argument("plan_id", type=int)
        cmd.add_argument("--reason", default="")
    record = dosing_sub.add_parser("record")
    record.add_argument("--tank")
    record.add_argument("--product")
    record.add_argument("--amount", type=float)
    record.add_argument("--plan", type=int)
    record.add_argument("--on")
    record.add_argument("--value-before", type=float)
    record.add_argument("--measured-after", type=float)
    record.add_argument("--notes", default="")
    history = dosing_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--product")
    history.add_argument("--from", dest="date_from")
    history.add_argument("--to", dest="date_to")
    history.add_argument("--limit", type=int, default=100)

    salt = sub.add_parser("salt", help="salt mix stock")
    salt_sub = salt.add_subparsers(dest="action", required=True)
    salt_sub.add_parser("show")
    restock = salt_sub.add_parser("restock")
    restock.add_argument("--kg", type=float, required=True)
    restock.add_argument("--reorder-kg", type=float)

    watercare_cmd = sub.add_parser("watercare", help="water care reports")
    watercare_sub = watercare_cmd.add_subparsers(dest="action", required=True)
    report = watercare_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "water-change":
        if args.action == "schedule":
            return _one(
                watercare.create_schedule(
                    store,
                    actor,
                    tank_code=args.tank,
                    percent_change=args.percent,
                    interval_days=args.interval_days,
                    first_due_on=args.first_due_on,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    notes=args.notes,
                )
            )
        if args.action in ("schedules", "due"):
            due = (
                args.due_as_of
                if args.action == "schedules"
                else (args.as_of or today_iso())
            )
            return _rows(
                watercare.list_schedules(
                    store,
                    tank_code=getattr(args, "tank", None),
                    due_as_of=due,
                    active_only=getattr(args, "active_only", False),
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("percent", "PERCENT"),
                    ("interval_days", "EVERY_D"),
                    ("next_due_on", "NEXT_DUE"),
                    ("last_done_on", "LAST_DONE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("active", "ACTIVE"),
                ],
            )
        if args.action in ("activate", "deactivate"):
            return _one(
                watercare.set_schedule_active(
                    store,
                    actor,
                    args.schedule_id,
                    active=args.action == "activate",
                    reason=args.reason,
                )
            )
        if args.action == "calculate":
            return _one(
                watercare.calculate_water_change(
                    store,
                    args.tank,
                    percent_change=args.percent,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    nitrate_mg_l=args.nitrate,
                    salinity_ppt=args.salinity,
                    temperature_c=args.temperature,
                )
            )
        if args.action == "record":
            return _one(
                watercare.record_water_change(
                    store,
                    actor,
                    tank_code=args.tank,
                    percent_change=args.percent,
                    volume_litres=args.volume_litres,
                    kind=args.kind,
                    schedule_id=args.schedule,
                    on=args.on,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    salinity_before_ppt=args.salinity_before,
                    salinity_after_ppt=args.salinity_after,
                    temperature_before_c=args.temperature_before,
                    temperature_after_c=args.temperature_after,
                    nitrate_before_mg_l=args.nitrate_before,
                    reason=args.reason,
                    use_salt_stock=not args.no_salt_stock,
                    notes=args.notes,
                )
            )
        if args.action == "history":
            return _rows(
                watercare.list_water_changes(
                    store,
                    tank_code=args.tank,
                    kind=args.kind,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("performed_on", "ON"),
                    ("kind", "KIND"),
                    ("percent", "PERCENT"),
                    ("volume_litres", "LITRES"),
                    ("salt_kg", "SALT_KG"),
                    ("predicted_nitrate_mg_l", "PRED_NITRATE"),
                ],
            )
    if command == "dosing":
        if args.action == "product-create":
            return _one(
                watercare.create_product(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    parameter=args.parameter,
                    potency=args.potency,
                    unit=args.unit,
                    stock_amount=args.stock,
                    reorder_level=args.reorder_level,
                    expires_on=args.expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "products":
            return _rows(
                watercare.list_products(
                    store, parameter=args.parameter, low_stock_only=args.low_stock
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("parameter", "PARAMETER"),
                    ("potency", "POTENCY"),
                    ("stock_amount", "STOCK"),
                    ("unit", "UNIT"),
                    ("low_stock", "LOW"),
                    ("expires_on", "EXPIRES"),
                ],
            )
        if args.action == "product":
            return _one(watercare.get_product(store, args.code))
        if args.action == "restock":
            return _one(
                watercare.restock_product(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    expires_on=args.expires_on,
                )
            )
        if args.action in ("activate", "deactivate"):
            return _one(
                watercare.set_product_active(
                    store,
                    actor,
                    args.code,
                    active=args.action == "activate",
                    reason=args.reason,
                )
            )
        if args.action == "calculate":
            return _one(
                watercare.calculate_dose(
                    store,
                    args.tank,
                    args.product,
                    current=args.current,
                    target=args.target,
                )
            )
        if args.action == "plan-create":
            return _one(
                watercare.create_plan(
                    store,
                    actor,
                    tank_code=args.tank,
                    product_code=args.product,
                    target_value=args.target,
                    dose_amount=args.dose_amount,
                    interval_days=args.interval_days,
                    first_due_on=args.first_due_on,
                    notes=args.notes,
                )
            )
        if args.action in ("plans", "due"):
            due = (
                args.due_as_of
                if args.action == "plans"
                else (args.as_of or today_iso())
            )
            return _rows(
                watercare.list_plans(
                    store,
                    tank_code=getattr(args, "tank", None),
                    due_as_of=due,
                    active_only=getattr(args, "active_only", False),
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("product_code", "PRODUCT"),
                    ("parameter", "PARAMETER"),
                    ("dose_amount", "DOSE"),
                    ("unit", "UNIT"),
                    ("next_due_on", "NEXT_DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action in ("plan-activate", "plan-deactivate"):
            return _one(
                watercare.set_plan_active(
                    store,
                    actor,
                    args.plan_id,
                    active=args.action == "plan-activate",
                    reason=args.reason,
                )
            )
        if args.action == "record":
            return _one(
                watercare.record_dose(
                    store,
                    actor,
                    tank_code=args.tank,
                    product_code=args.product,
                    amount=args.amount,
                    plan_id=args.plan,
                    on=args.on,
                    value_before=args.value_before,
                    measured_after=args.measured_after,
                    notes=args.notes,
                )
            )
        if args.action == "history":
            return _rows(
                watercare.list_doses(
                    store,
                    tank_code=args.tank,
                    product_code=args.product,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("product_code", "PRODUCT"),
                    ("dosed_on", "ON"),
                    ("amount", "AMOUNT"),
                    ("expected_change", "EXPECTED_RISE"),
                    ("predicted_value", "PREDICTED"),
                    ("measured_after", "MEASURED"),
                ],
            )
    if command == "salt":
        if args.action == "show":
            return _one(watercare.salt_stock(store))
        if args.action == "restock":
            return _one(
                watercare.restock_salt(
                    store, actor, kg=args.kg, reorder_kg=args.reorder_kg
                )
            )
    if command == "watercare":
        if args.action == "report":
            return _one(
                watercare.watercare_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
    return None
