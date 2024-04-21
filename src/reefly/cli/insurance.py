"""Insurance policy, premium and claim commands."""

from __future__ import annotations

import argparse

from reefly import insurance
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    policy = sub.add_parser("policy", help="insurance policies and premiums")
    policy_sub = policy.add_subparsers(dest="action", required=True)
    create = policy_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--insurer", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--policy-number", required=True)
    create.add_argument("--coverage-limit", required=True)
    create.add_argument("--deductible", default="0")
    create.add_argument("--premium", required=True)
    create.add_argument("--installments", type=int, default=1)
    create.add_argument("--starts-on", required=True)
    create.add_argument("--ends-on", required=True)
    create.add_argument("--broker", default="")
    create.add_argument("--renews")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = policy_sub.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = policy_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    cancel = policy_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    pay = policy_sub.add_parser("pay-premium")
    pay.add_argument("code")
    pay.add_argument("--seq", type=int, required=True)
    pay.add_argument("--amount", required=True)
    pay.add_argument("--on")
    due = policy_sub.add_parser("due")
    due.add_argument("--as-of")
    report = policy_sub.add_parser("report")
    report.add_argument("--as-of")

    claim = sub.add_parser("claim", help="insurance claims")
    claim_sub = claim.add_subparsers(dest="action", required=True)
    create = claim_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--policy", required=True)
    create.add_argument("--loss-kind", required=True)
    create.add_argument("--occurred-on", required=True)
    create.add_argument("--description", required=True)
    create.add_argument("--claimed", required=True)
    create.add_argument("--incident-id", type=int)
    create.add_argument("--handler")
    create.add_argument("--adjuster", default="")
    create.add_argument("--late-report-reason", default="")
    create.add_argument("--late-approved-by")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = claim_sub.add_parser("list")
    listing.add_argument("--policy")
    listing.add_argument("--status")
    listing.add_argument("--loss-kind")
    listing.add_argument("--as-of")
    show = claim_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    review = claim_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--on")
    approve = claim_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--approved-by", required=True)
    approve.add_argument("--on")
    deny = claim_sub.add_parser("deny")
    deny.add_argument("code")
    deny.add_argument("--reason", required=True)
    deny.add_argument("--on")
    withdraw = claim_sub.add_parser("withdraw")
    withdraw.add_argument("code")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    pay = claim_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--on")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "policy":
        if args.action == "create":
            return _one(
                insurance.create_policy(
                    store,
                    actor,
                    code=args.code,
                    insurer=args.insurer,
                    kind=args.kind,
                    policy_number=args.policy_number,
                    coverage_limit=args.coverage_limit,
                    deductible=args.deductible,
                    premium=args.premium,
                    installments=args.installments,
                    starts_on=args.starts_on,
                    ends_on=args.ends_on,
                    broker=args.broker,
                    renews_code=args.renews,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                insurance.list_policies(
                    store, kind=args.kind, status=args.status, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("insurer", "INSURER"),
                    ("status", "STATUS"),
                    ("starts_on", "STARTS"),
                    ("ends_on", "ENDS"),
                    ("coverage_limit_cents", "LIMIT_C"),
                    ("premium_outstanding_cents", "PREMIUM_DUE_C"),
                    ("limit_remaining_cents", "LIMIT_LEFT_C"),
                ],
            )
        if args.action == "show":
            return _one(insurance.get_policy(store, args.code, as_of=args.as_of))
        if args.action == "cancel":
            return _one(
                insurance.cancel_policy(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "pay-premium":
            return _one(
                insurance.record_premium_payment(
                    store,
                    actor,
                    args.code,
                    seq=args.seq,
                    amount=args.amount,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                insurance.due_insurance(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("reason", "REASON"),
                    ("due_on", "DUE"),
                    ("detail", "DETAIL"),
                ],
            )
        if args.action == "report":
            payload = insurance.insurance_report(store, as_of=args.as_of)
            head = key_values([(k, v) for k, v in payload.items() if k != "by_kind"])
            body = table(
                payload["by_kind"],
                [
                    ("kind", "KIND"),
                    ("active_policies", "ACTIVE"),
                    ("coverage_limit_cents", "LIMIT_C"),
                    ("premium_cents", "PREMIUM_C"),
                    ("claims", "CLAIMS"),
                    ("open_claims", "OPEN"),
                    ("paid_cents", "PAID_C"),
                    ("loss_ratio_percent", "LOSS_%"),
                ],
            )
            return payload, f"{head}\n{body}"
    if command == "claim":
        if args.action == "create":
            return _one(
                insurance.create_claim(
                    store,
                    actor,
                    code=args.code,
                    policy_code=args.policy,
                    loss_kind=args.loss_kind,
                    occurred_on=args.occurred_on,
                    description=args.description,
                    claimed=args.claimed,
                    incident_id=args.incident_id,
                    handler_code=args.handler,
                    adjuster=args.adjuster,
                    late_report_reason=args.late_report_reason,
                    late_approved_by=args.late_approved_by,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                insurance.list_claims(
                    store,
                    policy_code=args.policy,
                    status=args.status,
                    loss_kind=args.loss_kind,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("policy_code", "POLICY"),
                    ("loss_kind", "LOSS"),
                    ("status", "STATUS"),
                    ("occurred_on", "OCCURRED"),
                    ("claimed_cents", "CLAIMED_C"),
                    ("approved_cents", "APPROVED_C"),
                    ("paid_cents", "PAID_C"),
                ],
            )
        if args.action == "show":
            return _one(insurance.get_claim(store, args.code, as_of=args.as_of))
        if args.action == "review":
            return _one(
                insurance.start_claim_review(store, actor, args.code, on=args.on)
            )
        if args.action == "approve":
            return _one(
                insurance.approve_claim(
                    store,
                    actor,
                    args.code,
                    approved_by=args.approved_by,
                    on=args.on,
                )
            )
        if args.action == "deny":
            return _one(
                insurance.deny_claim(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "withdraw":
            return _one(
                insurance.withdraw_claim(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "pay":
            return _one(
                insurance.record_claim_payment(
                    store, actor, args.code, amount=args.amount, on=args.on
                )
            )
    return None
