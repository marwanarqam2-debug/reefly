"""Accessibility equipment, quiet session and assistance commands."""

from __future__ import annotations

import argparse

from reefly import accessibility
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    access = sub.add_parser("access", help="guest accessibility services")
    access_sub = access.add_subparsers(dest="action", required=True)
    equipment = access_sub.add_parser("equipment")
    equipment.add_argument("code")
    equipment.add_argument("--kind", required=True)
    equipment.add_argument("--name", required=True)
    equipment.add_argument("--deposit", default="0")
    equipment.add_argument("--exhibit")
    equipment.add_argument("--maintenance-interval-days", type=int, default=90)
    equipment.add_argument("--last-maintenance-on")
    equipment.add_argument("--notes", default="")
    equipment.add_argument("--on")
    equipment_list = access_sub.add_parser("equipment-list")
    equipment_list.add_argument("--kind")
    equipment_list.add_argument("--status")
    equipment_list.add_argument("--as-of")
    equipment_show = access_sub.add_parser("equipment-show")
    equipment_show.add_argument("code")
    equipment_show.add_argument("--as-of")
    equipment_status = access_sub.add_parser("equipment-status")
    equipment_status.add_argument("code")
    equipment_status.add_argument("--status", required=True)
    equipment_status.add_argument("--reason", default="")
    equipment_status.add_argument("--on")
    loan = access_sub.add_parser("loan")
    loan.add_argument("code")
    loan.add_argument("--loan", required=True)
    loan.add_argument("--guest-name", required=True)
    loan.add_argument("--deposit-collected")
    loan.add_argument("--deposit-waived-by")
    loan.add_argument("--on")
    loans = access_sub.add_parser("loans")
    loans.add_argument("--status")
    loans.add_argument("--overdue-as-of")
    loan_show = access_sub.add_parser("loan-show")
    loan_show.add_argument("code")
    loan_show.add_argument("--as-of")
    return_loan = access_sub.add_parser("return")
    return_loan.add_argument("code")
    return_loan.add_argument("--condition", default="good")
    return_loan.add_argument("--damage", default="0")
    return_loan.add_argument("--on")
    quiet = access_sub.add_parser("quiet")
    quiet.add_argument("code")
    quiet.add_argument("--title", required=True)
    quiet.add_argument("--date", required=True)
    quiet.add_argument("--start-time", required=True)
    quiet.add_argument("--duration-minutes", type=int, default=60)
    quiet.add_argument("--capacity", type=int, default=50)
    quiet.add_argument("--exhibit")
    quiet.add_argument("--notes", default="")
    quiet.add_argument("--on")
    quiet_list = access_sub.add_parser("quiet-list")
    quiet_list.add_argument("--status")
    quiet_list.add_argument("--on-or-after")
    quiet_show = access_sub.add_parser("quiet-show")
    quiet_show.add_argument("code")
    quiet_status = access_sub.add_parser("quiet-status")
    quiet_status.add_argument("code")
    quiet_status.add_argument("--status", required=True)
    quiet_status.add_argument("--reason", default="")
    quiet_status.add_argument("--on")
    assistance = access_sub.add_parser("assistance")
    assistance.add_argument("code")
    assistance.add_argument("--guest-name", required=True)
    assistance.add_argument("--kind", required=True)
    assistance.add_argument("--needed-on", required=True)
    assistance.add_argument("--description", required=True)
    assistance.add_argument("--exhibit")
    assistance.add_argument("--start-time")
    assistance.add_argument("--on")
    assistance_list = access_sub.add_parser("assistance-list")
    assistance_list.add_argument("--status")
    assistance_list.add_argument("--keeper")
    assistance_show = access_sub.add_parser("assistance-show")
    assistance_show.add_argument("code")
    assign = access_sub.add_parser("assign")
    assign.add_argument("code")
    assign.add_argument("--keeper", required=True)
    assistance_status = access_sub.add_parser("assistance-status")
    assistance_status.add_argument("code")
    assistance_status.add_argument("--status", required=True)
    assistance_status.add_argument("--outcome", default="")
    assistance_status.add_argument("--reason", default="")
    assistance_status.add_argument("--on")
    due = access_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--within-days", type=int, default=7)
    report = access_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "access":
        return None
    if args.action == "equipment":
        return _one(
            accessibility.create_equipment(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                name=args.name,
                deposit=args.deposit,
                exhibit_code=args.exhibit,
                maintenance_interval_days=args.maintenance_interval_days,
                last_maintenance_on=args.last_maintenance_on,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "equipment-list":
        return _rows(
            accessibility.list_equipment(
                store, kind=args.kind, status=args.status, as_of=args.as_of
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("name", "NAME"),
                ("status", "STATUS"),
                ("deposit_cents", "DEPOSIT_C"),
                ("loans", "LOANS"),
                ("maintenance_due_on", "MAINT_DUE"),
            ],
        )
    if args.action == "equipment-show":
        return _one(accessibility.get_equipment(store, args.code, as_of=args.as_of))
    if args.action == "equipment-status":
        return _one(
            accessibility.set_equipment_status(
                store,
                actor,
                args.code,
                status=args.status,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "loan":
        return _one(
            accessibility.loan_equipment(
                store,
                actor,
                args.code,
                code=args.loan,
                guest_name=args.guest_name,
                deposit_collected=args.deposit_collected,
                deposit_waived_by=args.deposit_waived_by,
                on=args.on,
            )
        )
    if args.action == "loans":
        return _rows(
            accessibility.list_loans(
                store, status=args.status, overdue_as_of=args.overdue_as_of
            ),
            [
                ("code", "CODE"),
                ("equipment_code", "EQUIPMENT"),
                ("guest_name", "GUEST"),
                ("loaned_on", "LOANED"),
                ("due_on", "DUE"),
                ("status", "STATUS"),
                ("charge_cents", "CHARGE_C"),
            ],
        )
    if args.action == "loan-show":
        return _one(accessibility.get_loan(store, args.code, as_of=args.as_of))
    if args.action == "return":
        return _one(
            accessibility.return_loan(
                store,
                actor,
                args.code,
                condition=args.condition,
                damage=args.damage,
                on=args.on,
            )
        )
    if args.action == "quiet":
        return _one(
            accessibility.schedule_quiet_session(
                store,
                actor,
                code=args.code,
                title=args.title,
                session_date=args.date,
                start_time=args.start_time,
                duration_minutes=args.duration_minutes,
                capacity=args.capacity,
                exhibit_code=args.exhibit,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "quiet-list":
        return _rows(
            accessibility.list_quiet_sessions(
                store, status=args.status, on_or_after=args.on_or_after
            ),
            [
                ("code", "CODE"),
                ("title", "TITLE"),
                ("exhibit_code", "EXHIBIT"),
                ("session_date", "DATE"),
                ("start_time", "START"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "quiet-show":
        return _one(accessibility.get_quiet_session(store, args.code))
    if args.action == "quiet-status":
        return _one(
            accessibility.set_quiet_status(
                store,
                actor,
                args.code,
                status=args.status,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "assistance":
        return _one(
            accessibility.create_assistance(
                store,
                actor,
                code=args.code,
                guest_name=args.guest_name,
                kind=args.kind,
                needed_on=args.needed_on,
                description=args.description,
                exhibit_code=args.exhibit,
                start_time=args.start_time,
                on=args.on,
            )
        )
    if args.action == "assistance-list":
        return _rows(
            accessibility.list_assistance(
                store, status=args.status, keeper_code=args.keeper
            ),
            [
                ("code", "CODE"),
                ("guest_name", "GUEST"),
                ("kind", "KIND"),
                ("needed_on", "NEEDED"),
                ("status", "STATUS"),
                ("keeper_code", "KEEPER"),
            ],
        )
    if args.action == "assistance-show":
        return _one(accessibility.get_assistance(store, args.code))
    if args.action == "assign":
        return _one(
            accessibility.assign_assistance(store, actor, args.code, args.keeper)
        )
    if args.action == "assistance-status":
        return _one(
            accessibility.set_assistance_status(
                store,
                actor,
                args.code,
                status=args.status,
                outcome=args.outcome,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "due":
        return _rows(
            accessibility.due_accessibility(
                store, as_of=args.as_of, within_days=args.within_days
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("detail", "DETAIL"),
            ],
        )
    if args.action == "report":
        payload = accessibility.accessibility_report(store, as_of=args.as_of)
        head = key_values(
            [
                (k, v)
                for k, v in payload.items()
                if k not in ("by_kind", "assistance_by_status")
            ]
        )
        body = table(
            payload["by_kind"],
            [
                ("kind", "KIND"),
                ("units", "UNITS"),
                ("available", "AVAILABLE"),
                ("on_loan", "ON_LOAN"),
                ("loans", "LOANS"),
                ("overdue", "OVERDUE"),
                ("charges_cents", "CHARGES_C"),
                ("utilisation_percent", "UTIL_%"),
            ],
        )
        return payload, f"{head}\n{body}"
    return None
