"""Institution, acquisition, deaccession and collection commands."""

from __future__ import annotations

import argparse

from reefly import (
    collection,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    institution = sub.add_parser("institution", help="partner institutions")
    institution_sub = institution.add_subparsers(dest="action", required=True)
    create = institution_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="aquarium")
    create.add_argument("--country", default="")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--accreditation-expires-on")
    create.add_argument("--notes", default="")
    listing = institution_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = institution_sub.add_parser("show")
    show.add_argument("code")
    status = institution_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    acquisition = sub.add_parser("acquisition", help="animal acquisitions")
    acquisition_sub = acquisition.add_subparsers(dest="action", required=True)
    propose = acquisition_sub.add_parser("propose")
    propose.add_argument("--species", required=True)
    propose.add_argument("--quantity", type=int, default=1)
    propose.add_argument("--source-kind", default="purchase")
    propose.add_argument("--institution")
    propose.add_argument("--unit-cost")
    propose.add_argument("--transport-cost")
    propose.add_argument("--destination-tank")
    propose.add_argument("--quarantine-tank")
    propose.add_argument("--expected-on")
    propose.add_argument("--permit-reference", default="")
    propose.add_argument("--rationale", default="")
    propose.add_argument("--return-due-on")
    propose.add_argument("--on")
    propose.add_argument("--notes", default="")
    listing = acquisition_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--species")
    listing.add_argument("--institution")
    listing.add_argument("--overdue-as-of")
    show = acquisition_sub.add_parser("show")
    show.add_argument("acquisition_id", type=int)
    for verb in ("approve", "reject", "cancel"):
        cmd = acquisition_sub.add_parser(verb)
        cmd.add_argument("acquisition_id", type=int)
        cmd.add_argument("--reason", default="")
        cmd.add_argument("--on")
    for verb in ("order", "complete"):
        cmd = acquisition_sub.add_parser(verb)
        cmd.add_argument("acquisition_id", type=int)
        cmd.add_argument("--on")
    ship = acquisition_sub.add_parser("ship")
    ship.add_argument("acquisition_id", type=int)
    ship.add_argument("--on")
    ship.add_argument("--expected-on")
    receive = acquisition_sub.add_parser("receive")
    receive.add_argument("acquisition_id", type=int)
    receive.add_argument("--specimen", required=True)
    receive.add_argument("--quarantine-tank")
    receive.add_argument("--quarantine-days", type=int)
    receive.add_argument("--sex", default="unknown")
    receive.add_argument("--life-stage", default="adult")
    receive.add_argument("--name", default="")
    receive.add_argument("--on")

    deaccession = sub.add_parser("deaccession", help="animals leaving")
    deaccession_sub = deaccession.add_subparsers(dest="action", required=True)
    propose = deaccession_sub.add_parser("propose")
    propose.add_argument("--specimen", required=True)
    propose.add_argument("--kind", default="transfer-out")
    propose.add_argument("--quantity", type=int)
    propose.add_argument("--institution")
    propose.add_argument("--reason", required=True)
    propose.add_argument("--permit-reference", default="")
    propose.add_argument("--transport-cost")
    propose.add_argument("--scheduled-on")
    propose.add_argument("--return-due-on")
    propose.add_argument("--on")
    propose.add_argument("--notes", default="")
    listing = deaccession_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--specimen")
    listing.add_argument("--institution")
    show = deaccession_sub.add_parser("show")
    show.add_argument("deaccession_id", type=int)
    for verb in ("approve", "reject", "cancel"):
        cmd = deaccession_sub.add_parser(verb)
        cmd.add_argument("deaccession_id", type=int)
        cmd.add_argument("--reason", default="")
        cmd.add_argument("--on")
    schedule = deaccession_sub.add_parser("schedule")
    schedule.add_argument("deaccession_id", type=int)
    schedule.add_argument("--scheduled-on", required=True)
    schedule.add_argument("--on")
    depart = deaccession_sub.add_parser("depart")
    depart.add_argument("deaccession_id", type=int)
    depart.add_argument("--on")
    return_cmd = deaccession_sub.add_parser("return")
    return_cmd.add_argument("deaccession_id", type=int)
    return_cmd.add_argument("--quarantine-tank", required=True)
    return_cmd.add_argument("--quarantine-days", type=int)
    return_cmd.add_argument("--on")

    collection_cmd = sub.add_parser("collection", help="collection reports")
    collection_sub = collection_cmd.add_subparsers(dest="action", required=True)
    report = collection_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")
    loans = collection_sub.add_parser("overdue-loans")
    loans.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "institution":
        if args.action == "create":
            return _one(
                collection.create_institution(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    country=args.country,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    accreditation_expires_on=args.accreditation_expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_institutions(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("accreditation_expires_on", "ACCREDITED_TO"),
                    ("open_acquisitions", "OPEN_ACQ"),
                    ("open_deaccessions", "OPEN_DEA"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_institution(store, args.code))
        if args.action == "status":
            return _one(
                collection.set_institution_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "acquisition":
        if args.action == "propose":
            return _one(
                collection.propose_acquisition(
                    store,
                    actor,
                    species_code=args.species,
                    quantity=args.quantity,
                    source_kind=args.source_kind,
                    institution_code=args.institution,
                    unit_cost=args.unit_cost,
                    transport_cost=args.transport_cost,
                    destination_tank_code=args.destination_tank,
                    quarantine_tank_code=args.quarantine_tank,
                    expected_on=args.expected_on,
                    permit_reference=args.permit_reference,
                    rationale=args.rationale,
                    return_due_on=args.return_due_on,
                    proposed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_acquisitions(
                    store,
                    status=args.status,
                    species_code=args.species,
                    institution_code=args.institution,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("quantity", "QTY"),
                    ("source_kind", "SOURCE"),
                    ("institution_code", "FROM"),
                    ("status", "STATUS"),
                    ("expected_on", "EXPECTED"),
                    ("total_cost", "TOTAL"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_acquisition(store, args.acquisition_id))
        if args.action in ("approve", "reject"):
            return _one(
                collection.decide_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    approve=args.action == "approve",
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "order":
            return _one(
                collection.order_acquisition(
                    store, actor, args.acquisition_id, on=args.on
                )
            )
        if args.action == "ship":
            return _one(
                collection.ship_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    on=args.on,
                    expected_on=args.expected_on,
                )
            )
        if args.action == "receive":
            return _one(
                collection.receive_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    specimen_code=args.specimen,
                    quarantine_tank_code=args.quarantine_tank,
                    quarantine_days=args.quarantine_days,
                    sex=args.sex,
                    life_stage=args.life_stage,
                    name=args.name,
                    on=args.on,
                )
            )
        if args.action == "complete":
            return _one(
                collection.complete_acquisition(
                    store, actor, args.acquisition_id, on=args.on
                )
            )
        if args.action == "cancel":
            return _one(
                collection.cancel_acquisition(
                    store, actor, args.acquisition_id, reason=args.reason, on=args.on
                )
            )
    if command == "deaccession":
        if args.action == "propose":
            return _one(
                collection.propose_deaccession(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    kind=args.kind,
                    quantity=args.quantity,
                    institution_code=args.institution,
                    reason=args.reason,
                    permit_reference=args.permit_reference,
                    transport_cost=args.transport_cost,
                    scheduled_on=args.scheduled_on,
                    return_due_on=args.return_due_on,
                    proposed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_deaccessions(
                    store,
                    status=args.status,
                    specimen_code=args.specimen,
                    institution_code=args.institution,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("quantity", "QTY"),
                    ("kind", "KIND"),
                    ("institution_code", "TO"),
                    ("status", "STATUS"),
                    ("scheduled_on", "SCHEDULED"),
                    ("return_due_on", "RETURN_DUE"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_deaccession(store, args.deaccession_id))
        if args.action in ("approve", "reject"):
            return _one(
                collection.decide_deaccession(
                    store,
                    actor,
                    args.deaccession_id,
                    approve=args.action == "approve",
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "schedule":
            return _one(
                collection.schedule_deaccession(
                    store,
                    actor,
                    args.deaccession_id,
                    scheduled_on=args.scheduled_on,
                    on=args.on,
                )
            )
        if args.action == "depart":
            return _one(
                collection.depart_deaccession(
                    store, actor, args.deaccession_id, on=args.on
                )
            )
        if args.action == "return":
            return _one(
                collection.return_loan(
                    store,
                    actor,
                    args.deaccession_id,
                    quarantine_tank_code=args.quarantine_tank,
                    quarantine_days=args.quarantine_days,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                collection.cancel_deaccession(
                    store, actor, args.deaccession_id, reason=args.reason, on=args.on
                )
            )
    if command == "collection":
        if args.action == "report":
            return _one(
                collection.collection_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
        if args.action == "overdue-loans":
            return _one(collection.overdue_loans(store, as_of=args.as_of))
    return None
