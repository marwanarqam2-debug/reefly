"""Rescue case, assessment, release and sighting commands."""

from __future__ import annotations

import argparse

from reefly import rescue
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, table
from reefly.store import Store


def register(sub: SubParsers) -> None:
    case = sub.add_parser("rescue", help="marine animal rescue and rehab")
    case_sub = case.add_subparsers(dest="action", required=True)
    report = case_sub.add_parser("report-case")
    report.add_argument("code")
    report.add_argument("--kind", required=True)
    report.add_argument("--found-on", required=True)
    report.add_argument("--location", required=True)
    report.add_argument("--condition", required=True)
    report.add_argument("--cause", default="unknown")
    report.add_argument("--species")
    report.add_argument("--description", default="")
    report.add_argument("--weight-kg", type=float)
    report.add_argument("--length-cm", type=float)
    report.add_argument("--reported-by", default="")
    report.add_argument("--notes", default="")
    report.add_argument("--on")
    listing = case_sub.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = case_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    admit = case_sub.add_parser("admit")
    admit.add_argument("code")
    admit.add_argument("--tank", required=True)
    admit.add_argument("--lead", required=True)
    admit.add_argument("--permit-reference", default="")
    admit.add_argument("--on")
    assess = case_sub.add_parser("assess")
    assess.add_argument("code")
    assess.add_argument("--assessor", required=True)
    assess.add_argument("--body-condition", type=int, required=True)
    assess.add_argument("--mobility", type=int, required=True)
    assess.add_argument("--feeding", type=int, required=True)
    assess.add_argument("--behaviour", type=int, required=True)
    assess.add_argument("--weight-kg", type=float)
    assess.add_argument("--notes", default="")
    assess.add_argument("--on")
    ready = case_sub.add_parser("release-ready")
    ready.add_argument("code")
    ready.add_argument("--approved-by", required=True)
    ready.add_argument("--on")
    release = case_sub.add_parser("release")
    release.add_argument("code")
    release.add_argument("--site", required=True)
    release.add_argument("--tag", default="")
    release.add_argument("--satellite-tag", default="")
    release.add_argument("--permit-reference", default="")
    release.add_argument("--on")
    sighting = case_sub.add_parser("sighting")
    sighting.add_argument("code")
    sighting.add_argument("--sighted-on", required=True)
    sighting.add_argument("--location", required=True)
    sighting.add_argument("--condition", default="good")
    sighting.add_argument("--notes", default="")
    sighting.add_argument("--on")
    transfer = case_sub.add_parser("transfer")
    transfer.add_argument("code")
    transfer.add_argument("--destination", required=True)
    transfer.add_argument("--reason", required=True)
    transfer.add_argument("--on")
    non_releasable = case_sub.add_parser("non-releasable")
    non_releasable.add_argument("code")
    non_releasable.add_argument("--reason", required=True)
    non_releasable.add_argument("--decided-by", required=True)
    non_releasable.add_argument("--on")
    death = case_sub.add_parser("death")
    death.add_argument("code")
    death.add_argument("--cause", required=True)
    death.add_argument("--necropsy", action="store_true")
    death.add_argument("--on")
    euthanise = case_sub.add_parser("euthanise")
    euthanise.add_argument("code")
    euthanise.add_argument("--reason", required=True)
    euthanise.add_argument("--approved-by", required=True)
    euthanise.add_argument("--on")
    due = case_sub.add_parser("due")
    due.add_argument("--as-of")
    report_cmd = case_sub.add_parser("report")
    report_cmd.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "rescue":
        return None
    if args.action == "report-case":
        return _one(
            rescue.report_case(
                store,
                actor,
                code=args.code,
                kind=args.kind,
                found_on=args.found_on,
                location=args.location,
                condition=args.condition,
                cause=args.cause,
                species_code=args.species,
                description=args.description,
                weight_kg=args.weight_kg,
                length_cm=args.length_cm,
                reported_by=args.reported_by,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "list":
        return _rows(
            rescue.list_cases(
                store,
                kind=args.kind,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("condition", "CONDITION"),
                ("tank_code", "TANK"),
                ("days_in_care", "DAYS"),
                ("next_assessment_due_on", "ASSESS_DUE"),
            ],
        )
    if args.action == "show":
        return _one(rescue.get_case(store, args.code, as_of=args.as_of))
    if args.action == "admit":
        return _one(
            rescue.admit_case(
                store,
                actor,
                args.code,
                tank_code=args.tank,
                lead_code=args.lead,
                permit_reference=args.permit_reference,
                on=args.on,
            )
        )
    if args.action == "assess":
        return _one(
            rescue.assess_case(
                store,
                actor,
                args.code,
                assessor_code=args.assessor,
                body_condition=args.body_condition,
                mobility=args.mobility,
                feeding=args.feeding,
                behaviour=args.behaviour,
                weight_kg=args.weight_kg,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "release-ready":
        return _one(
            rescue.mark_release_ready(
                store,
                actor,
                args.code,
                approved_by=args.approved_by,
                on=args.on,
            )
        )
    if args.action == "release":
        return _one(
            rescue.release_case(
                store,
                actor,
                args.code,
                site=args.site,
                tag_reference=args.tag,
                satellite_tag=args.satellite_tag,
                permit_reference=args.permit_reference,
                on=args.on,
            )
        )
    if args.action == "sighting":
        return _one(
            rescue.record_sighting(
                store,
                actor,
                args.code,
                sighted_on=args.sighted_on,
                location=args.location,
                condition=args.condition,
                notes=args.notes,
                on=args.on,
            )
        )
    if args.action == "transfer":
        return _one(
            rescue.transfer_case(
                store,
                actor,
                args.code,
                destination=args.destination,
                reason=args.reason,
                on=args.on,
            )
        )
    if args.action == "non-releasable":
        return _one(
            rescue.mark_non_releasable(
                store,
                actor,
                args.code,
                reason=args.reason,
                decided_by=args.decided_by,
                on=args.on,
            )
        )
    if args.action == "death":
        return _one(
            rescue.record_death(
                store,
                actor,
                args.code,
                cause=args.cause,
                necropsy_done=args.necropsy,
                on=args.on,
            )
        )
    if args.action == "euthanise":
        return _one(
            rescue.euthanise_case(
                store,
                actor,
                args.code,
                reason=args.reason,
                approved_by=args.approved_by,
                on=args.on,
            )
        )
    if args.action == "due":
        return _rows(
            rescue.due_rescue(store, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("kind", "KIND"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("detail", "DETAIL"),
            ],
        )
    if args.action == "report":
        payload = rescue.rescue_report(store, as_of=args.as_of)
        head = key_values([(k, v) for k, v in payload.items() if k != "by_kind"])
        body = table(
            payload["by_kind"],
            [
                ("kind", "KIND"),
                ("cases", "CASES"),
                ("in_care", "IN_CARE"),
                ("released", "RELEASED"),
                ("release_rate_percent", "RELEASE_%"),
                ("median_days_in_care", "MEDIAN_DAYS"),
                ("sightings", "SIGHTINGS"),
            ],
        )
        return payload, f"{head}\n{body}"
    return None
