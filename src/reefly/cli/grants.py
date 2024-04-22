"""Grant application, award, tranche and expense commands."""

from __future__ import annotations

import argparse

from reefly import grants
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    grant = sub.add_parser("grant", help="research and conservation grants")
    grant_sub = grant.add_subparsers(dest="action", required=True)
    create = grant_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--funder", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--requested", required=True)
    create.add_argument("--lead")
    create.add_argument("--reference", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = grant_sub.add_parser("list")
    listing.add_argument("--purpose")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = grant_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    award = grant_sub.add_parser("award")
    award.add_argument("code")
    award.add_argument("--awarded", required=True)
    award.add_argument("--starts-on", required=True)
    award.add_argument("--ends-on", required=True)
    award.add_argument("--tranches", type=int, default=1)
    award.add_argument("--tranche-interval-months", type=int, default=6)
    award.add_argument("--match-percent", type=int, default=0)
    award.add_argument("--report-interval-months", type=int, default=6)
    award.add_argument("--lead")
    award.add_argument("--on")
    decline = grant_sub.add_parser("decline")
    decline.add_argument("code")
    decline.add_argument("--reason", required=True)
    decline.add_argument("--on")
    withdraw = grant_sub.add_parser("withdraw")
    withdraw.add_argument("code")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    activate = grant_sub.add_parser("activate")
    activate.add_argument("code")
    activate.add_argument("--on")
    milestone = grant_sub.add_parser("milestone")
    milestone.add_argument("code")
    milestone.add_argument("--milestone", required=True)
    milestone.add_argument("--title", required=True)
    milestone.add_argument("--due-on", required=True)
    milestone.add_argument("--on")
    complete = grant_sub.add_parser("milestone-complete")
    complete.add_argument("code")
    complete.add_argument("--milestone", required=True)
    complete.add_argument("--evidence", required=True)
    complete.add_argument("--on")
    waive = grant_sub.add_parser("milestone-waive")
    waive.add_argument("code")
    waive.add_argument("--milestone", required=True)
    waive.add_argument("--reason", required=True)
    waive.add_argument("--waived-by", required=True)
    waive.add_argument("--on")
    gate = grant_sub.add_parser("gate")
    gate.add_argument("code")
    gate.add_argument("--seq", type=int, required=True)
    gate.add_argument("--milestone", required=True)
    gate.add_argument("--on")
    receive = grant_sub.add_parser("receive")
    receive.add_argument("code")
    receive.add_argument("--seq", type=int, required=True)
    receive.add_argument("--amount", required=True)
    receive.add_argument("--on")
    expense = grant_sub.add_parser("expense")
    expense.add_argument("code")
    expense.add_argument("--category", required=True)
    expense.add_argument("--amount", required=True)
    expense.add_argument("--description", required=True)
    expense.add_argument("--match-amount", default="0")
    expense.add_argument("--on")
    expenses = grant_sub.add_parser("expenses")
    expenses.add_argument("code")
    expenses.add_argument("--category")
    report_submit = grant_sub.add_parser("report-submit")
    report_submit.add_argument("code")
    report_submit.add_argument("--seq", type=int, required=True)
    report_submit.add_argument("--on")
    close = grant_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--returned", default="0")
    close.add_argument("--return-waived-by")
    close.add_argument("--on")
    due = grant_sub.add_parser("due")
    due.add_argument("--as-of")
    report = grant_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "grant":
        return None
    if args.action == "create":
        return _one(
            grants.create_grant(
                store,
                actor,
                code=args.code,
                funder=args.funder,
                title=args.title,
                purpose=args.purpose,
                requested=args.requested,
                lead_code=args.lead,
                reference=args.reference,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "list":
        return _rows(
            grants.list_grants(
                store,
                purpose=args.purpose,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("funder", "FUNDER"),
                ("purpose", "PURPOSE"),
                ("status", "STATUS"),
                ("awarded_cents", "AWARDED_C"),
                ("received_cents", "RECEIVED_C"),
                ("spent_cents", "SPENT_C"),
                ("match_remaining_cents", "MATCH_LEFT_C"),
            ],
        )
    if args.action == "show":
        return _one(grants.get_grant(store, args.code, as_of=args.as_of))
    if args.action == "award":
        return _one(
            grants.award_grant(
                store,
                actor,
                args.code,
                awarded=args.awarded,
                starts_on=args.starts_on,
                ends_on=args.ends_on,
                tranches=args.tranches,
                tranche_interval_months=args.tranche_interval_months,
                match_percent=args.match_percent,
                report_interval_months=args.report_interval_months,
                lead_code=args.lead,
                on=args.on,
            )
        )
    if args.action == "decline":
        return _one(
            grants.decline_grant(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "withdraw":
        return _one(
            grants.withdraw_grant(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "activate":
        return _one(grants.activate_grant(store, actor, args.code, on=args.on))
    if args.action == "milestone":
        return _one(
            grants.add_milestone(
                store,
                actor,
                args.code,
                milestone_code=args.milestone,
                title=args.title,
                due_on=args.due_on,
                on=args.on,
            )
        )
    if args.action == "milestone-complete":
        return _one(
            grants.complete_milestone(
                store,
                actor,
                args.code,
                args.milestone,
                evidence=args.evidence,
                on=args.on,
            )
        )
    if args.action == "milestone-waive":
        return _one(
            grants.waive_milestone(
                store,
                actor,
                args.code,
                args.milestone,
                reason=args.reason,
                waived_by=args.waived_by,
                on=args.on,
            )
        )
    if args.action == "gate":
        return _one(
            grants.gate_tranche(
                store,
                actor,
                args.code,
                seq=args.seq,
                milestone_code=args.milestone,
                on=args.on,
            )
        )
    if args.action == "receive":
        return _one(
            grants.receive_tranche(
                store, actor, args.code, seq=args.seq, amount=args.amount, on=args.on
            )
        )
    if args.action == "expense":
        return _one(
            grants.record_expense(
                store,
                actor,
                args.code,
                category=args.category,
                amount=args.amount,
                description=args.description,
                match_amount=args.match_amount,
                on=args.on,
            )
        )
    if args.action == "expenses":
        return _rows(
            grants.list_expenses(store, args.code, category=args.category),
            [
                ("id", "ID"),
                ("spent_on", "SPENT_ON"),
                ("category", "CATEGORY"),
                ("amount_cents", "AMOUNT_C"),
                ("match_cents", "MATCH_C"),
                ("description", "DESCRIPTION"),
            ],
        )
    if args.action == "report-submit":
        return _one(
            grants.submit_report(store, actor, args.code, seq=args.seq, on=args.on)
        )
    if args.action == "close":
        return _one(
            grants.close_grant(
                store,
                actor,
                args.code,
                returned=args.returned,
                return_waived_by=args.return_waived_by,
                on=args.on,
            )
        )
    if args.action == "due":
        return _rows(
            grants.due_grants(store, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("detail", "DETAIL"),
            ],
        )
    if args.action == "report":
        payload = grants.grant_report(store, as_of=args.as_of)
        head = key_values([(k, v) for k, v in payload.items() if k != "by_purpose"])
        body = table(
            payload["by_purpose"],
            [
                ("purpose", "PURPOSE"),
                ("grants", "GRANTS"),
                ("active", "ACTIVE"),
                ("awarded_cents", "AWARDED_C"),
                ("received_cents", "RECEIVED_C"),
                ("spent_cents", "SPENT_C"),
                ("spent_percent", "SPENT_%"),
            ],
        )
        return payload, f"{head}\n{body}"
    return None
