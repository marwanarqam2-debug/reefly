"""Gift card commands: issue, redeem, freeze, expiry, breakage."""

from __future__ import annotations

import argparse

from reefly import giftcards
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("gift-card", help="gift cards: stored value, ledger, expiry")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    issue = cmd_sub.add_parser("issue")
    issue.add_argument("code")
    issue.add_argument("--kind", choices=giftcards.CARD_KINDS, default="gift")
    issue.add_argument("--amount", required=True)
    issue.add_argument("--issued-on")
    issue.add_argument("--validity-months", type=int)
    issue.add_argument("--purchaser-email", default="")
    issue.add_argument("--recipient", default="")
    issue.add_argument("--reference", default="")
    issue.add_argument("--notes", default="")
    cards = cmd_sub.add_parser("cards")
    cards.add_argument("--status")
    cards.add_argument("--kind")
    card = cmd_sub.add_parser("card")
    card.add_argument("code")
    txns = cmd_sub.add_parser("transactions")
    txns.add_argument("code")
    reload_cmd = cmd_sub.add_parser("reload")
    reload_cmd.add_argument("code")
    reload_cmd.add_argument("--amount", required=True)
    reload_cmd.add_argument("--on")
    redeem = cmd_sub.add_parser("redeem")
    redeem.add_argument("code")
    redeem.add_argument("--amount", required=True)
    redeem.add_argument("--context", choices=giftcards.REDEEM_CONTEXTS, default="other")
    redeem.add_argument("--reference", default="")
    redeem.add_argument("--on")
    redeem_sleepover = cmd_sub.add_parser("redeem-sleepover")
    redeem_sleepover.add_argument("code")
    redeem_sleepover.add_argument("--booking", type=int, required=True)
    redeem_sleepover.add_argument("--amount")
    redeem_sleepover.add_argument("--on")
    credit = cmd_sub.add_parser("return-credit")
    credit.add_argument("code")
    credit.add_argument("--amount", required=True)
    credit.add_argument("--reference", default="")
    credit.add_argument("--on")
    refund = cmd_sub.add_parser("refund")
    refund.add_argument("code")
    refund.add_argument("--on")
    freeze = cmd_sub.add_parser("freeze")
    freeze.add_argument("code")
    freeze.add_argument("--reason", required=True)
    freeze.add_argument("--on")
    unfreeze = cmd_sub.add_parser("unfreeze")
    unfreeze.add_argument("code")
    replace = cmd_sub.add_parser("replace")
    replace.add_argument("code")
    replace.add_argument("--new-code", required=True)
    replace.add_argument("--on")
    expire = cmd_sub.add_parser("expire")
    expire.add_argument("--as-of")
    reactivate = cmd_sub.add_parser("reactivate")
    reactivate.add_argument("code")
    reactivate.add_argument("--on")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "gift-card":
        return None
    if args.action == "issue":
        return _one(
            giftcards.issue_card(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                amount=args.amount,
                issued_on=args.issued_on,
                validity_months=args.validity_months,
                purchaser_email=args.purchaser_email,
                recipient_name=args.recipient,
                reference=args.reference,
                notes=args.notes,
            )
        )
    if args.action == "cards":
        return _rows(
            giftcards.list_cards(store, status=args.status, kind=args.kind),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("balance_cents", "BALANCE_CENTS"),
                ("expires_on", "EXPIRES"),
                ("redeemed_cents", "REDEEMED_CENTS"),
            ],
        )
    if args.action == "card":
        return _one(giftcards.get_card(store, args.code))
    if args.action == "transactions":
        return _rows(
            giftcards.list_transactions(store, args.code),
            [
                ("id", "ID"),
                ("kind", "KIND"),
                ("delta_cents", "DELTA_CENTS"),
                ("balance_after_cents", "BALANCE_AFTER"),
                ("context", "CONTEXT"),
                ("on_date", "ON"),
            ],
        )
    if args.action == "reload":
        return _one(
            giftcards.reload_card(
                store, actor, args.code, amount=args.amount, on=args.on
            )
        )
    if args.action == "redeem":
        return _one(
            giftcards.redeem_card(
                store,
                actor,
                args.code,
                amount=args.amount,
                context=args.context,
                reference=args.reference,
                on=args.on,
            )
        )
    if args.action == "redeem-sleepover":
        return _one(
            giftcards.redeem_for_sleepover(
                store,
                actor,
                args.code,
                booking_id=args.booking,
                amount=args.amount,
                on=args.on,
            )
        )
    if args.action == "return-credit":
        return _one(
            giftcards.return_credit(
                store,
                actor,
                args.code,
                amount=args.amount,
                reference=args.reference,
                on=args.on,
            )
        )
    if args.action == "refund":
        return _one(giftcards.refund_to_purchaser(store, actor, args.code, on=args.on))
    if args.action == "freeze":
        return _one(
            giftcards.freeze_card(
                store, actor, args.code, reason=args.reason, on=args.on
            )
        )
    if args.action == "unfreeze":
        return _one(giftcards.unfreeze_card(store, actor, args.code))
    if args.action == "replace":
        return _one(
            giftcards.replace_card(
                store, actor, args.code, new_code=args.new_code, on=args.on
            )
        )
    if args.action == "expire":
        return _one(giftcards.expire_cards(store, actor, as_of=args.as_of))
    if args.action == "reactivate":
        return _one(giftcards.reactivate_card(store, actor, args.code, on=args.on))
    if args.action == "due":
        return _one(giftcards.gift_card_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(giftcards.gift_card_report(store, as_of=args.as_of))
    return None
