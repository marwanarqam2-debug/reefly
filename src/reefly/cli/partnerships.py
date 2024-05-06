"""Partnership agreement, obligation and review commands."""

from __future__ import annotations

import argparse

from reefly import partnerships
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    partner = sub.add_parser("partner", help="institutional partnerships")
    partner_sub = partner.add_subparsers(dest="action", required=True)
    create = partner_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--partner-name", required=True)
    create.add_argument("--partner-kind", required=True)
    create.add_argument("--agreement-kind", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--our-contact")
    create.add_argument("--their-contact", default="")
    create.add_argument("--exclusive", action="store_true")
    create.add_argument("--notice-days", type=int, default=90)
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = partner_sub.add_parser("list")
    listing.add_argument("--agreement-kind")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = partner_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    activate = partner_sub.add_parser("activate")
    activate.add_argument("code")
    activate.add_argument("--starts-on", required=True)
    activate.add_argument("--ends-on", required=True)
    activate.add_argument("--signed-by", required=True)
    activate.add_argument("--our-contact")
    activate.add_argument("--their-contact", default="")
    activate.add_argument("--on")
    obligation = partner_sub.add_parser("obligation")
    obligation.add_argument("code")
    obligation.add_argument("--obligation", required=True)
    obligation.add_argument("--title", required=True)
    obligation.add_argument("--owner", required=True)
    obligation.add_argument("--due-on", required=True)
    obligation.add_argument("--on")
    complete = partner_sub.add_parser("obligation-complete")
    complete.add_argument("code")
    complete.add_argument("--obligation", required=True)
    complete.add_argument("--evidence", required=True)
    complete.add_argument("--on")
    waive = partner_sub.add_parser("obligation-waive")
    waive.add_argument("code")
    waive.add_argument("--obligation", required=True)
    waive.add_argument("--reason", required=True)
    waive.add_argument("--waived-by", required=True)
    waive.add_argument("--on")
    contribution = partner_sub.add_parser("contribution")
    contribution.add_argument("code")
    contribution.add_argument("--contribution", required=True)
    contribution.add_argument("--kind", required=True)
    contribution.add_argument("--pledged", required=True)
    contribution.add_argument("--due-on", required=True)
    contribution.add_argument("--description", default="")
    contribution.add_argument("--on")
    receive = partner_sub.add_parser("contribution-receive")
    receive.add_argument("code")
    receive.add_argument("--contribution", required=True)
    receive.add_argument("--amount", required=True)
    receive.add_argument("--on")
    review = partner_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--seq", type=int, required=True)
    review.add_argument("--score", type=int, required=True)
    review.add_argument("--summary", required=True)
    review.add_argument("--action-plan", default="")
    review.add_argument("--on")
    suspend = partner_sub.add_parser("suspend")
    suspend.add_argument("code")
    suspend.add_argument("--reason", required=True)
    suspend.add_argument("--on")
    reinstate = partner_sub.add_parser("reinstate")
    reinstate.add_argument("code")
    reinstate.add_argument("--on")
    terminate = partner_sub.add_parser("terminate")
    terminate.add_argument("code")
    terminate.add_argument("--reason", required=True)
    terminate.add_argument("--notice-given-on")
    terminate.add_argument("--notice-waived-by")
    terminate.add_argument("--on")
    renew = partner_sub.add_parser("renew")
    renew.add_argument("code")
    renew.add_argument("--new-code", required=True)
    renew.add_argument("--ends-on", required=True)
    renew.add_argument("--signed-by", required=True)
    renew.add_argument("--on")
    due = partner_sub.add_parser("due")
    due.add_argument("--as-of")
    report = partner_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "partner":
        return None
    if args.action == "create":
        return _one(
            partnerships.create_partnership(
                store,
                actor,
                code=args.code,
                partner_name=args.partner_name,
                partner_kind=args.partner_kind,
                agreement_kind=args.agreement_kind,
                title=args.title,
                our_contact_code=args.our_contact,
                their_contact=args.their_contact,
                exclusive=args.exclusive,
                notice_days=args.notice_days,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "list":
        return _rows(
            partnerships.list_partnerships(
                store,
                agreement_kind=args.agreement_kind,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("partner_name", "PARTNER"),
                ("agreement_kind", "KIND"),
                ("status", "STATUS"),
                ("ends_on", "ENDS"),
                ("pledged_cents", "PLEDGED_C"),
                ("received_cents", "RECEIVED_C"),
                ("obligations_overdue", "OVERDUE"),
            ],
        )
    if args.action == "show":
        return _one(partnerships.get_partnership(store, args.code, as_of=args.as_of))
    if args.action == "activate":
        return _one(
            partnerships.activate_partnership(
                store,
                actor,
                args.code,
                starts_on=args.starts_on,
                ends_on=args.ends_on,
                signed_by=args.signed_by,
                our_contact_code=args.our_contact,
                their_contact=args.their_contact,
                on=args.on,
            )
        )
    if args.action == "obligation":
        return _one(
            partnerships.add_obligation(
                store,
                actor,
                args.code,
                obligation_code=args.obligation,
                title=args.title,
                owner=args.owner,
                due_on=args.due_on,
                on=args.on,
            )
        )
    if args.action == "obligation-complete":
        return _one(
            partnerships.complete_obligation(
                store,
                actor,
                args.code,
                args.obligation,
                evidence=args.evidence,
                on=args.on,
            )
        )
    if args.action == "obligation-waive":
        return _one(
            partnerships.waive_obligation(
                store,
                actor,
                args.code,
                args.obligation,
                reason=args.reason,
                waived_by=args.waived_by,
                on=args.on,
            )
        )
    if args.action == "contribution":
        return _one(
            partnerships.add_contribution(
                store,
                actor,
                args.code,
                contribution_code=args.contribution,
                kind=args.kind,
                pledged=args.pledged,
                due_on=args.due_on,
                description=args.description,
                on=args.on,
            )
        )
    if args.action == "contribution-receive":
        return _one(
            partnerships.receive_contribution(
                store,
                actor,
                args.code,
                args.contribution,
                amount=args.amount,
                on=args.on,
            )
        )
    if args.action == "review":
        return _one(
            partnerships.complete_review(
                store,
                actor,
                args.code,
                seq=args.seq,
                score=args.score,
                summary=args.summary,
                action_plan=args.action_plan,
                on=args.on,
            )
        )
    if args.action == "suspend":
        return _one(
            partnerships.suspend_partnership(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "reinstate":
        return _one(
            partnerships.reinstate_partnership(store, actor, args.code, on=args.on)
        )
    if args.action == "terminate":
        return _one(
            partnerships.terminate_partnership(
                store,
                actor,
                args.code,
                reason=args.reason,
                notice_given_on=args.notice_given_on,
                notice_waived_by=args.notice_waived_by,
                on=args.on,
            )
        )
    if args.action == "renew":
        return _one(
            partnerships.renew_partnership(
                store,
                actor,
                args.code,
                new_code=args.new_code,
                ends_on=args.ends_on,
                signed_by=args.signed_by,
                on=args.on,
            )
        )
    if args.action == "due":
        return _rows(
            partnerships.due_partnerships(store, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("detail", "DETAIL"),
            ],
        )
    if args.action == "report":
        payload = partnerships.partnership_report(store, as_of=args.as_of)
        head = key_values([(k, v) for k, v in payload.items() if k != "by_kind"])
        body = table(
            payload["by_kind"],
            [
                ("agreement_kind", "KIND"),
                ("partnerships", "PARTNERSHIPS"),
                ("active", "ACTIVE"),
                ("pledged_cents", "PLEDGED_C"),
                ("received_cents", "RECEIVED_C"),
                ("received_percent", "RECEIVED_%"),
                ("average_review_score", "AVG_SCORE"),
            ],
        )
        return payload, f"{head}\n{body}"
    return None
