"""Donor, campaign, donation, pledge and sponsorship commands."""

from __future__ import annotations

import argparse

from reefly import (
    giving,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    donor = sub.add_parser("donor", help="donors")
    donor_sub = donor.add_subparsers(dest="action", required=True)
    create = donor_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="individual")
    create.add_argument("--email", default="")
    create.add_argument("--phone", default="")
    create.add_argument("--anonymous", action="store_true")
    create.add_argument("--joined-on")
    create.add_argument("--notes", default="")
    listing = donor_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = donor_sub.add_parser("show")
    show.add_argument("code")
    status = donor_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    campaign = sub.add_parser("campaign", help="fundraising campaigns")
    campaign_sub = campaign.add_subparsers(dest="action", required=True)
    create = campaign_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--goal", required=True)
    create.add_argument("--starts-on")
    create.add_argument("--ends-on")
    create.add_argument("--purpose", default="")
    create.add_argument("--notes", default="")
    listing = campaign_sub.add_parser("list")
    listing.add_argument("--status")
    show = campaign_sub.add_parser("show")
    show.add_argument("code")
    status = campaign_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    donation = sub.add_parser("donation", help="donations and receipts")
    donation_sub = donation.add_subparsers(dest="action", required=True)
    record = donation_sub.add_parser("record")
    record.add_argument("--amount", required=True)
    record.add_argument("--donor")
    record.add_argument("--campaign")
    record.add_argument("--on")
    record.add_argument("--method", default="card")
    record.add_argument("--notes", default="")
    listing = donation_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--campaign")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    show = donation_sub.add_parser("show")
    show.add_argument("donation_id", type=int)
    refund = donation_sub.add_parser("refund")
    refund.add_argument("donation_id", type=int)
    refund.add_argument("--reason", required=True)
    refund.add_argument("--on")
    refund.add_argument("--method", default="card")

    pledge = sub.add_parser("pledge", help="pledges paid in instalments")
    pledge_sub = pledge.add_subparsers(dest="action", required=True)
    create = pledge_sub.add_parser("create")
    create.add_argument("--donor", required=True)
    create.add_argument("--total", required=True)
    create.add_argument("--instalment", required=True)
    create.add_argument("--frequency", default="monthly")
    create.add_argument("--campaign")
    create.add_argument("--starts-on")
    create.add_argument("--notes", default="")
    listing = pledge_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--status")
    show = pledge_sub.add_parser("show")
    show.add_argument("pledge_id", type=int)
    pay = pledge_sub.add_parser("pay")
    pay.add_argument("pledge_id", type=int)
    pay.add_argument("--amount")
    pay.add_argument("--on")
    pay.add_argument("--method", default="card")
    status = pledge_sub.add_parser("status")
    status.add_argument("pledge_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    overdue = pledge_sub.add_parser("overdue")
    overdue.add_argument("--as-of")

    sponsorship = sub.add_parser(
        "sponsorship", help="specimen, tank and exhibit sponsorships"
    )
    sponsorship_sub = sponsorship.add_subparsers(dest="action", required=True)
    create = sponsorship_sub.add_parser("create")
    create.add_argument("--donor", required=True)
    create.add_argument("--monthly", required=True)
    create.add_argument("--specimen")
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--term-months", type=int, default=12)
    create.add_argument("--starts-on")
    create.add_argument("--exclusive", action="store_true")
    create.add_argument("--recognition-name", default="")
    create.add_argument("--notes", default="")
    listing = sponsorship_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--status")
    listing.add_argument("--due-before")
    show = sponsorship_sub.add_parser("show")
    show.add_argument("sponsorship_id", type=int)
    pay = sponsorship_sub.add_parser("pay")
    pay.add_argument("sponsorship_id", type=int)
    pay.add_argument("--months", type=int, default=1)
    pay.add_argument("--on")
    pay.add_argument("--method", default="card")
    renew = sponsorship_sub.add_parser("renew")
    renew.add_argument("sponsorship_id", type=int)
    renew.add_argument("--term-months", type=int, default=12)
    renew.add_argument("--on")
    cancel = sponsorship_sub.add_parser("cancel")
    cancel.add_argument("sponsorship_id", type=int)
    cancel.add_argument("--reason", required=True)
    lapse = sponsorship_sub.add_parser("lapse-overdue")
    lapse.add_argument("--as-of")

    giving_cmd = sub.add_parser("giving", help="giving reports")
    giving_sub = giving_cmd.add_subparsers(dest="action", required=True)
    report = giving_sub.add_parser("report")
    report.add_argument("--since")
    report.add_argument("--until")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "donor":
        if args.action == "create":
            return _one(
                giving.create_donor(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    email=args.email,
                    phone=args.phone,
                    anonymous=args.anonymous,
                    joined_on=args.joined_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_donors(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("recognition_name", "NAME"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("anonymous", "ANON"),
                ],
            )
        if args.action == "show":
            return _one(giving.donor_summary(store, args.code))
        if args.action == "status":
            return _one(
                giving.set_donor_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "campaign":
        if args.action == "create":
            return _one(
                giving.create_campaign(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    goal=args.goal,
                    starts_on=args.starts_on,
                    ends_on=args.ends_on,
                    purpose=args.purpose,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_campaigns(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("status", "STATUS"),
                    ("raised", "RAISED"),
                    ("goal", "GOAL"),
                    ("percent_of_goal", "%_GOAL"),
                    ("ends_on", "ENDS"),
                ],
            )
        if args.action == "show":
            return _one(giving.campaign_summary(store, args.code))
        if args.action == "status":
            return _one(
                giving.set_campaign_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "donation":
        if args.action == "record":
            return _one(
                giving.record_donation(
                    store,
                    actor,
                    amount=args.amount,
                    donor_code=args.donor,
                    campaign_code=args.campaign,
                    donated_on=args.on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_donations(
                    store,
                    donor_code=args.donor,
                    campaign_code=args.campaign,
                    kind=args.kind,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("receipt_number", "RECEIPT"),
                    ("donor_code", "DONOR"),
                    ("campaign_code", "CAMPAIGN"),
                    ("kind", "KIND"),
                    ("amount", "AMOUNT"),
                    ("donated_on", "ON"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(giving.get_donation(store, args.donation_id))
        if args.action == "refund":
            return _one(
                giving.refund_donation(
                    store,
                    actor,
                    args.donation_id,
                    reason=args.reason,
                    on=args.on,
                    method=args.method,
                )
            )
    if command == "pledge":
        if args.action == "create":
            return _one(
                giving.create_pledge(
                    store,
                    actor,
                    donor_code=args.donor,
                    total=args.total,
                    instalment=args.instalment,
                    frequency=args.frequency,
                    campaign_code=args.campaign,
                    starts_on=args.starts_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_pledges(store, donor_code=args.donor, status=args.status),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("total_cents", "TOTAL_C"),
                    ("paid_cents", "PAID_C"),
                    ("percent_paid", "%_PAID"),
                    ("frequency", "FREQUENCY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            pledge_row = giving.get_pledge(store, args.pledge_id)
            pledge_row["schedule"] = giving.pledge_schedule(pledge_row)
            return _one(pledge_row)
        if args.action == "pay":
            return _one(
                giving.pay_pledge_instalment(
                    store,
                    actor,
                    args.pledge_id,
                    amount=args.amount,
                    on=args.on,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                giving.set_pledge_status(
                    store,
                    actor,
                    args.pledge_id,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "overdue":
            return _rows(
                giving.overdue_pledges(store, args.as_of),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("expected_cents", "EXPECTED_C"),
                    ("paid_cents", "PAID_C"),
                    ("shortfall", "SHORTFALL"),
                ],
            )
    if command == "sponsorship":
        if args.action == "create":
            return _one(
                giving.create_sponsorship(
                    store,
                    actor,
                    donor_code=args.donor,
                    monthly=args.monthly,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    term_months=args.term_months,
                    starts_on=args.starts_on,
                    exclusive=args.exclusive,
                    recognition_name_override=args.recognition_name,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_sponsorships(
                    store,
                    donor_code=args.donor,
                    status=args.status,
                    due_before=args.due_before,
                ),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("target", "TARGET"),
                    ("monthly", "MONTHLY"),
                    ("next_due_on", "NEXT_DUE"),
                    ("ends_on", "ENDS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(giving.get_sponsorship(store, args.sponsorship_id))
        if args.action == "pay":
            return _one(
                giving.pay_sponsorship(
                    store,
                    actor,
                    args.sponsorship_id,
                    months=args.months,
                    on=args.on,
                    method=args.method,
                )
            )
        if args.action == "renew":
            return _one(
                giving.renew_sponsorship(
                    store,
                    actor,
                    args.sponsorship_id,
                    term_months=args.term_months,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                giving.cancel_sponsorship(
                    store, actor, args.sponsorship_id, reason=args.reason
                )
            )
        if args.action == "lapse-overdue":
            return _one(
                giving.lapse_overdue_sponsorships(store, actor, as_of=args.as_of)
            )
    if command == "giving":
        if args.action == "report":
            return _one(giving.giving_report(store, since=args.since, until=args.until))
    return None
