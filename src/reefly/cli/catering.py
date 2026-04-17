"""Catering and food-safety (HACCP) commands."""

from __future__ import annotations

import argparse

from reefly import catering
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def _csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "catering", help="cafe food safety: holding temperatures, allergens, batches"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    unit = cmd_sub.add_parser("unit-create")
    unit.add_argument("code")
    unit.add_argument("--kind", choices=catering.UNIT_KINDS, required=True)
    unit.add_argument("--location", required=True)
    unit.add_argument("--check-interval-days", type=int, default=1)
    unit.add_argument("--installed-on")
    unit.add_argument("--notes", default="")
    units = cmd_sub.add_parser("units")
    units.add_argument("--status")
    units.add_argument("--as-of")
    show = cmd_sub.add_parser("unit-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    status = cmd_sub.add_parser("unit-status")
    status.add_argument("code")
    status.add_argument("new_status", choices=catering.UNIT_STATUSES)
    status.add_argument("--reason", default="")
    temp = cmd_sub.add_parser("temp-log")
    temp.add_argument("unit_code")
    temp.add_argument("--logged-by", required=True)
    temp.add_argument("--temp-c", type=float, required=True)
    temp.add_argument("--logged-on")
    temp.add_argument("--notes", default="")
    actions = cmd_sub.add_parser("actions")
    actions.add_argument("--unit")
    actions.add_argument("--status")
    actions.add_argument("--as-of")
    complete = cmd_sub.add_parser("action-complete")
    complete.add_argument("action_id", type=int)
    complete.add_argument("--completed-by", required=True)
    complete.add_argument("--evidence", required=True)
    complete.add_argument("--completed-on")
    complete.add_argument("--cost")
    cancel = cmd_sub.add_parser("action-cancel")
    cancel.add_argument("action_id", type=int)
    cancel.add_argument("--reason", required=True)
    menu = cmd_sub.add_parser("menu-create")
    menu.add_argument("code")
    menu.add_argument("--name", required=True)
    menu.add_argument("--category", choices=catering.MENU_CATEGORIES, required=True)
    menu.add_argument("--price", required=True)
    menu.add_argument("--allergens", default="")
    menu.add_argument("--free-from", default="")
    menu.add_argument("--notes", default="")
    menus = cmd_sub.add_parser("menu")
    menus.add_argument("--status")
    menus.add_argument("--free-from")
    menu_show = cmd_sub.add_parser("menu-show")
    menu_show.add_argument("code")
    ingredient = cmd_sub.add_parser("ingredient-add")
    ingredient.add_argument("menu_code")
    ingredient.add_argument("--ingredient", required=True)
    ingredient.add_argument("--allergens", default="")
    matrix = cmd_sub.add_parser("menu-matrix")
    matrix.add_argument("menu_code")
    matrix.add_argument("--allergens", default="")
    matrix.add_argument("--free-from", default="")
    menu_status = cmd_sub.add_parser("menu-status")
    menu_status.add_argument("code")
    menu_status.add_argument("new_status", choices=catering.MENU_STATUSES)
    batch = cmd_sub.add_parser("batch-create")
    batch.add_argument("code")
    batch.add_argument("--product", required=True)
    batch.add_argument("--portions", type=int, required=True)
    batch.add_argument("--use-by-on", required=True)
    batch.add_argument("--menu")
    batch.add_argument("--unit")
    batch.add_argument("--prepared-on")
    batch.add_argument("--unit-cost")
    batch.add_argument("--notes", default="")
    batches = cmd_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--as-of")
    batch_show = cmd_sub.add_parser("batch-show")
    batch_show.add_argument("code")
    batch_show.add_argument("--as-of")
    serve = cmd_sub.add_parser("batch-serve")
    serve.add_argument("batch_code")
    serve.add_argument("--portions", type=int, required=True)
    serve.add_argument("--served-by", required=True)
    serve.add_argument("--served-on")
    waste = cmd_sub.add_parser("batch-waste")
    waste.add_argument("batch_code")
    waste.add_argument("--portions", type=int, required=True)
    waste.add_argument("--wasted-by", required=True)
    waste.add_argument("--reason", choices=catering.WASTE_REASONS, required=True)
    waste.add_argument("--wasted-on")
    discard = cmd_sub.add_parser("batch-discard")
    discard.add_argument("batch_code")
    discard.add_argument("--discarded-by", required=True)
    discard.add_argument("--reason", choices=catering.WASTE_REASONS, required=True)
    discard.add_argument("--discarded-on")
    schedule = cmd_sub.add_parser("cleaning-create")
    schedule.add_argument("code")
    schedule.add_argument("--area", required=True)
    schedule.add_argument("--task", required=True)
    schedule.add_argument("--frequency-days", type=int, required=True)
    schedule.add_argument("--responsible", default="")
    schedule.add_argument("--starts-on")
    schedule.add_argument("--notes", default="")
    schedules = cmd_sub.add_parser("cleaning")
    schedules.add_argument("--status")
    schedules.add_argument("--as-of")
    signoff = cmd_sub.add_parser("cleaning-sign-off")
    signoff.add_argument("schedule_code")
    signoff.add_argument("--done-by", required=True)
    signoff.add_argument("--done-on")
    signoff.add_argument("--verified-by", default="")
    signoff.add_argument("--notes", default="")
    cleaning_status = cmd_sub.add_parser("cleaning-status")
    cleaning_status.add_argument("code")
    cleaning_status.add_argument("new_status", choices=catering.SCHEDULE_STATUSES)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "catering":
        return None
    if args.action == "unit-create":
        return _one(
            catering.create_unit(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                location=args.location,
                check_interval_days=args.check_interval_days,
                installed_on=args.installed_on,
                notes=args.notes,
            )
        )
    if args.action == "units":
        return _rows(
            catering.list_units(store, status=args.status, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("location", "LOCATION"),
                ("status", "STATUS"),
                ("check_due_on", "CHECK_DUE"),
                ("open_actions", "OPEN"),
            ],
        )
    if args.action == "unit-show":
        return _one(catering.get_unit(store, args.code, as_of=args.as_of))
    if args.action == "unit-status":
        return _one(
            catering.set_unit_status(
                store, actor, args.code, status=args.new_status, reason=args.reason
            )
        )
    if args.action == "temp-log":
        return _one(
            catering.record_temp_log(
                store,
                actor,
                args.unit_code,
                logged_by=args.logged_by,
                temp_c=args.temp_c,
                logged_on=args.logged_on,
                notes=args.notes,
            )
        )
    if args.action == "actions":
        return _rows(
            catering.list_actions(
                store, unit_code=args.unit, status=args.status, as_of=args.as_of
            ),
            [
                ("id", "ID"),
                ("unit_code", "UNIT"),
                ("kind", "KIND"),
                ("severity", "SEVERITY"),
                ("due_on", "DUE"),
                ("days_overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "action-complete":
        return _one(
            catering.complete_action(
                store,
                actor,
                args.action_id,
                completed_by=args.completed_by,
                evidence=args.evidence,
                completed_on=args.completed_on,
                cost=args.cost,
            )
        )
    if args.action == "action-cancel":
        return _one(
            catering.cancel_action(store, actor, args.action_id, reason=args.reason)
        )
    if args.action == "menu-create":
        return _one(
            catering.create_menu_item(
                store,
                actor,
                code=args.code,
                name=args.name,
                category=args.category,
                price=args.price,
                allergens=_csv(args.allergens),
                free_from=_csv(args.free_from),
                notes=args.notes,
            )
        )
    if args.action == "menu":
        return _rows(
            catering.list_menu_items(
                store, status=args.status, free_from=args.free_from
            ),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("category", "CATEGORY"),
                ("price_cents", "PRICE_CENTS"),
                ("status", "STATUS"),
                ("matrix_complete", "MATRIX_COMPLETE"),
            ],
        )
    if args.action == "menu-show":
        return _one(catering.get_menu_item(store, args.code))
    if args.action == "ingredient-add":
        return _one(
            catering.add_ingredient(
                store,
                actor,
                args.menu_code,
                ingredient=args.ingredient,
                allergens=_csv(args.allergens),
            )
        )
    if args.action == "menu-matrix":
        return _one(
            catering.update_allergen_matrix(
                store,
                actor,
                args.menu_code,
                allergens=_csv(args.allergens),
                free_from=_csv(args.free_from),
            )
        )
    if args.action == "menu-status":
        return _one(
            catering.set_menu_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "batch-create":
        return _one(
            catering.create_batch(
                store,
                actor,
                code=args.code,
                product=args.product,
                portions=args.portions,
                use_by_on=args.use_by_on,
                menu_code=args.menu,
                unit_code=args.unit,
                prepared_on=args.prepared_on,
                unit_cost=args.unit_cost,
                notes=args.notes,
            )
        )
    if args.action == "batches":
        return _rows(
            catering.list_batches(store, status=args.status, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("product", "PRODUCT"),
                ("use_by_on", "USE_BY"),
                ("remaining_portions", "REMAINING"),
                ("status", "STATUS"),
                ("expired", "EXPIRED"),
            ],
        )
    if args.action == "batch-show":
        return _one(catering.get_batch(store, args.code, as_of=args.as_of))
    if args.action == "batch-serve":
        return _one(
            catering.serve_batch(
                store,
                actor,
                args.batch_code,
                portions=args.portions,
                served_by=args.served_by,
                served_on=args.served_on,
            )
        )
    if args.action == "batch-waste":
        return _one(
            catering.record_waste(
                store,
                actor,
                args.batch_code,
                portions=args.portions,
                wasted_by=args.wasted_by,
                reason=args.reason,
                wasted_on=args.wasted_on,
            )
        )
    if args.action == "batch-discard":
        return _one(
            catering.discard_batch(
                store,
                actor,
                args.batch_code,
                discarded_by=args.discarded_by,
                reason=args.reason,
                discarded_on=args.discarded_on,
            )
        )
    if args.action == "cleaning-create":
        return _one(
            catering.create_cleaning_schedule(
                store,
                actor,
                code=args.code,
                area=args.area,
                task=args.task,
                frequency_days=args.frequency_days,
                responsible=args.responsible,
                starts_on=args.starts_on,
                notes=args.notes,
            )
        )
    if args.action == "cleaning":
        return _rows(
            catering.list_cleaning_schedules(
                store, status=args.status, as_of=args.as_of
            ),
            [
                ("code", "CODE"),
                ("area", "AREA"),
                ("task", "TASK"),
                ("due_on", "DUE"),
                ("days_overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "cleaning-sign-off":
        return _one(
            catering.sign_off_cleaning(
                store,
                actor,
                args.schedule_code,
                done_by=args.done_by,
                done_on=args.done_on,
                verified_by=args.verified_by,
                notes=args.notes,
            )
        )
    if args.action == "cleaning-status":
        return _one(
            catering.set_cleaning_status(
                store, actor, args.code, status=args.new_status
            )
        )
    if args.action == "due":
        return _one(catering.catering_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(catering.catering_report(store, as_of=args.as_of))
    return None
