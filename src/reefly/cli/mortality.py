"""Mortality review commands."""

from __future__ import annotations

import argparse

from reefly import mortality
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store

_REVIEW_COLUMNS = [
    ("code", "CODE"),
    ("mortality_id", "DEATH"),
    ("specimen_code", "SPECIMEN"),
    ("species_code", "SPECIES"),
    ("classification", "CLASS"),
    ("status", "STATUS"),
    ("reviewer_code", "REVIEWER"),
    ("due_on", "DUE"),
]


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("mortality", help="mortality review and necropsy cases")
    actions = cmd.add_subparsers(dest="action", required=True)

    open_cmd = actions.add_parser("open")
    open_cmd.add_argument("code")
    open_cmd.add_argument("--mortality-id", type=int, required=True)
    open_cmd.add_argument("--reviewer", required=True)
    open_cmd.add_argument("--classification")
    open_cmd.add_argument("--opened-on")
    open_cmd.add_argument("--notes", default="")

    listing = actions.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--classification")
    listing.add_argument("--species")
    listing.add_argument("--reviewer")

    show = actions.add_parser("show")
    show.add_argument("code")

    triage = actions.add_parser("triage")
    triage.add_argument("code")
    triage.add_argument("--classification")
    triage.add_argument("--notes", default="")

    investigate = actions.add_parser("investigate")
    investigate.add_argument("code")

    escalate = actions.add_parser("escalate")
    escalate.add_argument("code")
    escalate.add_argument("--reason", required=True)
    escalate.add_argument("--escalated-on")

    necropsy = actions.add_parser("necropsy")
    necropsy.add_argument("code")
    necropsy.add_argument("--findings", required=True)
    necropsy.add_argument("--performed-by", required=True)
    necropsy.add_argument("--performed-on")

    conclude = actions.add_parser("conclude")
    conclude.add_argument("code")
    conclude.add_argument("--cause-category", required=True)
    conclude.add_argument("--findings", required=True)
    conclude.add_argument("--concluded-by", required=True)
    conclude.add_argument("--preventive-action", default="")
    conclude.add_argument("--action-owner")
    conclude.add_argument("--action-due-on")
    conclude.add_argument("--concluded-on")

    due = actions.add_parser("due")
    due.add_argument("--as-of")

    unreviewed = actions.add_parser("unreviewed")
    unreviewed.add_argument("--as-of")

    clusters = actions.add_parser("clusters")
    clusters.add_argument("--as-of")
    clusters.add_argument("--window-days", type=int, default=14)
    clusters.add_argument("--threshold", type=int, default=3)

    report = actions.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    if args.command != "mortality":
        return None
    actor = args.actor or ""
    action = args.action
    if action == "open":
        return _one(
            mortality.open_review(
                store,
                actor,
                code=args.code,
                mortality_id=args.mortality_id,
                reviewer_code=args.reviewer,
                classification=args.classification,
                opened_on=args.opened_on,
                notes=args.notes,
            )
        )
    if action == "list":
        return _rows(
            mortality.list_reviews(
                store,
                status=args.status,
                classification=args.classification,
                species_code=args.species,
                reviewer_code=args.reviewer,
            ),
            _REVIEW_COLUMNS,
        )
    if action == "show":
        return _one(mortality.get_review(store, args.code))
    if action == "triage":
        return _one(
            mortality.triage(
                store,
                actor,
                args.code,
                classification=args.classification,
                notes=args.notes,
            )
        )
    if action == "investigate":
        return _one(mortality.investigate(store, actor, args.code))
    if action == "escalate":
        return _one(
            mortality.escalate(
                store,
                actor,
                args.code,
                reason=args.reason,
                escalated_on=args.escalated_on,
            )
        )
    if action == "necropsy":
        return _one(
            mortality.record_necropsy(
                store,
                actor,
                args.code,
                findings=args.findings,
                performed_by=args.performed_by,
                performed_on=args.performed_on,
            )
        )
    if action == "conclude":
        return _one(
            mortality.conclude(
                store,
                actor,
                args.code,
                cause_category=args.cause_category,
                findings=args.findings,
                concluded_by=args.concluded_by,
                preventive_action=args.preventive_action,
                action_owner=args.action_owner,
                action_due_on=args.action_due_on,
                concluded_on=args.concluded_on,
            )
        )
    if action == "due":
        return _rows(
            mortality.due(store, as_of=args.as_of),
            [*_REVIEW_COLUMNS, ("days_overdue", "OVERDUE_DAYS")],
        )
    if action == "unreviewed":
        return _rows(
            mortality.unreviewed(store, as_of=args.as_of),
            [
                ("mortality_id", "DEATH"),
                ("specimen_code", "SPECIMEN"),
                ("species_code", "SPECIES"),
                ("conservation_status", "CONSERVATION"),
                ("quantity", "QTY"),
                ("died_on", "DIED_ON"),
                ("classification_floor", "FLOOR"),
                ("age_days", "AGE_DAYS"),
            ],
        )
    if action == "clusters":
        return _rows(
            mortality.clusters(
                store,
                as_of=args.as_of,
                window_days=args.window_days,
                threshold=args.threshold,
            ),
            [
                ("species_code", "SPECIES"),
                ("conservation_status", "CONSERVATION"),
                ("deaths", "DEATHS"),
                ("records", "RECORDS"),
                ("first_died_on", "FIRST"),
                ("last_died_on", "LAST"),
            ],
        )
    if action == "report":
        return _one(mortality.report(store, as_of=args.as_of))
    return None
