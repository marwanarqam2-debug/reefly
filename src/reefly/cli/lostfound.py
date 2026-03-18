"""Lost-property commands."""

from __future__ import annotations

import argparse

from reefly import lostfound
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("lost-property", help="found items, lost reports and claims")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    found = cmd_sub.add_parser("found")
    found.add_argument("code")
    found.add_argument("--category", choices=lostfound.CATEGORIES, required=True)
    found.add_argument("--description", required=True)
    found.add_argument("--detail", default="", help="withheld distinguishing detail")
    found.add_argument("--found-on")
    found.add_argument("--found-location", default="")
    found.add_argument("--exhibit")
    found.add_argument("--found-by", default="")
    found.add_argument("--storage", default="lost-property store")
    found.add_argument("--value")
    found.add_argument("--notes", default="")
    items = cmd_sub.add_parser("items")
    items.add_argument("--category")
    items.add_argument("--status")
    items.add_argument("--exhibit")
    items.add_argument("--as-of")
    show = cmd_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    lost = cmd_sub.add_parser("lost")
    lost.add_argument("code")
    lost.add_argument("--category", choices=lostfound.CATEGORIES, required=True)
    lost.add_argument("--description", required=True)
    lost.add_argument("--reporter", required=True)
    lost.add_argument("--lost-on")
    lost.add_argument("--last-seen", default="")
    lost.add_argument("--exhibit")
    lost.add_argument("--contact", default="")
    lost.add_argument("--notes", default="")
    reports = cmd_sub.add_parser("reports")
    reports.add_argument("--status")
    report_show = cmd_sub.add_parser("report-show")
    report_show.add_argument("code")
    matches = cmd_sub.add_parser("matches")
    matches.add_argument("report_code")
    link = cmd_sub.add_parser("link")
    link.add_argument("report_code")
    link.add_argument("--item", required=True)
    close = cmd_sub.add_parser("close-report")
    close.add_argument("report_code")
    close.add_argument("--reason", required=True)
    close.add_argument("--expired", action="store_true")
    claim = cmd_sub.add_parser("claim")
    claim.add_argument("item_code")
    claim.add_argument("--claimant", required=True)
    claim.add_argument("--detail", default="")
    claim.add_argument("--amount")
    claim.add_argument("--id-shown", action="store_true")
    claim.add_argument("--claimed-on")
    claim.add_argument("--approved-by")
    claim.add_argument("--notes", default="")
    claims = cmd_sub.add_parser("claims")
    claims.add_argument("--item")
    dispose = cmd_sub.add_parser("dispose")
    dispose.add_argument("item_code")
    dispose.add_argument("--disposition", choices=lostfound.DISPOSITIONS, required=True)
    dispose.add_argument("--disposed-on")
    dispose.add_argument("--witness", default="")
    dispose.add_argument("--notes", default="")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "lost-property":
        return None
    if args.action == "found":
        return _one(
            lostfound.log_found(
                store,
                actor,
                code=args.code,
                category=args.category,
                description=args.description,
                distinguishing_detail=args.detail,
                found_on=args.found_on,
                found_location=args.found_location,
                exhibit_code=args.exhibit,
                found_by=args.found_by,
                storage_location=args.storage,
                estimated_value=args.value,
                notes=args.notes,
            )
        )
    if args.action == "items":
        return _rows(
            lostfound.list_items(
                store,
                category=args.category,
                status=args.status,
                exhibit_code=args.exhibit,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("category", "CATEGORY"),
                ("description", "DESCRIPTION"),
                ("status", "STATUS"),
                ("retention_until", "RETAINED_UNTIL"),
                ("storage_location", "STORAGE"),
            ],
        )
    if args.action == "show":
        return _one(lostfound.get_item(store, args.code, as_of=args.as_of))
    if args.action == "lost":
        return _one(
            lostfound.report_lost(
                store,
                actor,
                code=args.code,
                category=args.category,
                description=args.description,
                reporter_name=args.reporter,
                lost_on=args.lost_on,
                last_seen_location=args.last_seen,
                exhibit_code=args.exhibit,
                contact=args.contact,
                notes=args.notes,
            )
        )
    if args.action == "reports":
        return _rows(
            lostfound.list_reports(store, status=args.status),
            [
                ("code", "CODE"),
                ("category", "CATEGORY"),
                ("reporter_name", "REPORTER"),
                ("lost_on", "LOST_ON"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "report-show":
        return _one(lostfound.get_report(store, args.code))
    if args.action == "matches":
        return _rows(
            lostfound.suggest_matches(store, args.report_code),
            [
                ("item_code", "ITEM"),
                ("score", "SCORE"),
                ("description", "DESCRIPTION"),
                ("found_on", "FOUND_ON"),
            ],
        )
    if args.action == "link":
        return _one(
            lostfound.link_match(store, actor, args.report_code, item_code=args.item)
        )
    if args.action == "close-report":
        return _one(
            lostfound.close_report(
                store,
                actor,
                args.report_code,
                reason=args.reason,
                expired=args.expired,
            )
        )
    if args.action == "claim":
        return _one(
            lostfound.claim_item(
                store,
                actor,
                args.item_code,
                claimant_name=args.claimant,
                stated_detail=args.detail,
                stated_amount=args.amount,
                id_shown=args.id_shown,
                claimed_on=args.claimed_on,
                approved_by=args.approved_by,
                notes=args.notes,
            )
        )
    if args.action == "claims":
        return _rows(
            lostfound.list_claims(store, item_code=args.item),
            [
                ("id", "ID"),
                ("item_code", "ITEM"),
                ("claimant_name", "CLAIMANT"),
                ("proof_kind", "PROOF"),
                ("outcome", "OUTCOME"),
            ],
        )
    if args.action == "dispose":
        return _one(
            lostfound.dispose_item(
                store,
                actor,
                args.item_code,
                disposition=args.disposition,
                disposed_on=args.disposed_on,
                witness=args.witness,
                notes=args.notes,
            )
        )
    if args.action == "due":
        return _one(lostfound.lostfound_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(lostfound.lostfound_report(store, as_of=args.as_of))
    return None
