"""Lockers and cloakroom commands."""

from __future__ import annotations

import argparse

from reefly import lockers
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "lockers", help="locker rentals, deposits, forced openings, cloakroom"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    bank = cmd_sub.add_parser("bank-create")
    bank.add_argument("code")
    bank.add_argument("--location", required=True)
    bank.add_argument("--deposit", required=True)
    bank.add_argument("--overdue-fee-per-hour")
    bank.add_argument("--notes", default="")
    cmd_sub.add_parser("banks")
    locker = cmd_sub.add_parser("locker-create")
    locker.add_argument("code")
    locker.add_argument("--bank", required=True)
    locker.add_argument("--size", choices=lockers.LOCKER_SIZES, default="medium")
    locker.add_argument("--accessible", action="store_true")
    locker.add_argument("--notes", default="")
    locker_list = cmd_sub.add_parser("list")
    locker_list.add_argument("--bank")
    locker_list.add_argument("--available", action="store_true")
    locker_status = cmd_sub.add_parser("locker-status")
    locker_status.add_argument("code")
    locker_status.add_argument("new_status", choices=lockers.LOCKER_STATUSES)
    rent = cmd_sub.add_parser("rent")
    rent.add_argument("locker_code")
    rent.add_argument("--renter", required=True)
    rent.add_argument("--rented-on")
    rent.add_argument("--rented-at", default="10:00")
    rent.add_argument("--deposit")
    rent.add_argument("--notes", default="")
    rentals = cmd_sub.add_parser("rentals")
    rentals.add_argument("--status")
    rentals.add_argument("--as-of")
    rentals.add_argument("--at")
    give_back = cmd_sub.add_parser("return")
    give_back.add_argument("rental_id", type=int)
    give_back.add_argument("--returned-on")
    give_back.add_argument("--returned-at", default="16:00")
    give_back.add_argument("--key-lost", action="store_true")
    force = cmd_sub.add_parser("force-open")
    force.add_argument("rental_id", type=int)
    force.add_argument("--first-staff", required=True)
    force.add_argument("--second-staff", required=True)
    force.add_argument("--reason", required=True)
    force.add_argument("--contents", required=True)
    force.add_argument("--valuable", action="store_true")
    force.add_argument("--opened-on")
    force.add_argument("--opened-at", default="18:00")
    contents = cmd_sub.add_parser("contents")
    contents.add_argument("--status")
    contents.add_argument("--as-of")
    claim = cmd_sub.add_parser("contents-claim")
    claim.add_argument("contents_id", type=int)
    claim.add_argument("--claimed-by", required=True)
    claim.add_argument("--description", required=True)
    claim.add_argument("--claimed-on")
    dispose = cmd_sub.add_parser("contents-dispose")
    dispose.add_argument("contents_id", type=int)
    dispose.add_argument("--disposed-by", required=True)
    dispose.add_argument("--disposed-on")
    check_in = cmd_sub.add_parser("cloakroom-in")
    check_in.add_argument("ticket")
    check_in.add_argument("--kind", choices=lockers.CLOAKROOM_KINDS, required=True)
    check_in.add_argument("--description", required=True)
    check_in.add_argument("--owner", default="")
    check_in.add_argument("--checked-on")
    check_in.add_argument("--checked-at", default="10:00")
    check_in.add_argument("--notes", default="")
    cloakroom = cmd_sub.add_parser("cloakroom")
    cloakroom.add_argument("--status")
    cloakroom.add_argument("--as-of")
    collect = cmd_sub.add_parser("cloakroom-collect")
    collect.add_argument("ticket")
    collect.add_argument("--released-by", required=True)
    collect.add_argument("--collected-on")
    collect.add_argument("--collected-at", default="16:00")
    collect.add_argument("--lost-ticket", action="store_true")
    collect.add_argument("--description", default="")
    collect.add_argument("--second-staff", default="")
    cloak_dispose = cmd_sub.add_parser("cloakroom-dispose")
    cloak_dispose.add_argument("ticket")
    cloak_dispose.add_argument("--disposed-by", required=True)
    cloak_dispose.add_argument("--disposed-on")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--at")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "lockers":
        return None
    if args.action == "bank-create":
        return _one(
            lockers.create_bank(
                store,
                actor,
                code=args.code,
                location=args.location,
                deposit=args.deposit,
                overdue_fee_per_hour=args.overdue_fee_per_hour,
                notes=args.notes,
            )
        )
    if args.action == "banks":
        return _rows(
            lockers.list_banks(store),
            [
                ("code", "CODE"),
                ("location", "LOCATION"),
                ("deposit_cents", "DEPOSIT_CENTS"),
                ("lockers_rented", "RENTED"),
                ("lockers_total", "LOCKERS"),
                ("occupancy_percent", "OCCUPANCY_%"),
            ],
        )
    if args.action == "locker-create":
        return _one(
            lockers.create_locker(
                store,
                actor,
                code=args.code,
                bank_code=args.bank,
                size=args.size,
                accessible=args.accessible,
                notes=args.notes,
            )
        )
    if args.action == "list":
        return _rows(
            lockers.list_lockers(store, bank_code=args.bank, available=args.available),
            [
                ("code", "CODE"),
                ("bank_code", "BANK"),
                ("size", "SIZE"),
                ("accessible", "ACCESSIBLE"),
                ("status", "STATUS"),
                ("available", "AVAILABLE"),
            ],
        )
    if args.action == "locker-status":
        return _one(
            lockers.set_locker_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "rent":
        return _one(
            lockers.rent_locker(
                store,
                actor,
                locker_code=args.locker_code,
                renter_name=args.renter,
                rented_on=args.rented_on,
                rented_at=args.rented_at,
                deposit=args.deposit,
                notes=args.notes,
            )
        )
    if args.action == "rentals":
        return _rows(
            lockers.list_rentals(
                store, status=args.status, as_of=args.as_of, at=args.at
            ),
            [
                ("id", "ID"),
                ("locker_code", "LOCKER"),
                ("renter_name", "RENTER"),
                ("deposit_cents", "DEPOSIT"),
                ("fee_cents_now", "FEE_NOW"),
                ("overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "return":
        return _one(
            lockers.return_locker(
                store,
                actor,
                args.rental_id,
                returned_on=args.returned_on,
                returned_at=args.returned_at,
                key_lost=args.key_lost,
            )
        )
    if args.action == "force-open":
        return _one(
            lockers.force_open(
                store,
                actor,
                args.rental_id,
                first_staff=args.first_staff,
                second_staff=args.second_staff,
                reason=args.reason,
                contents=args.contents,
                valuable=args.valuable,
                opened_on=args.opened_on,
                opened_at=args.opened_at,
            )
        )
    if args.action == "contents":
        return _rows(
            lockers.list_contents(store, status=args.status, as_of=args.as_of),
            [
                ("id", "ID"),
                ("locker_code", "LOCKER"),
                ("description", "CONTENTS"),
                ("retention_until", "KEEP_UNTIL"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "contents-claim":
        return _one(
            lockers.claim_contents(
                store,
                actor,
                args.contents_id,
                claimed_by=args.claimed_by,
                description_match=args.description,
                claimed_on=args.claimed_on,
            )
        )
    if args.action == "contents-dispose":
        return _one(
            lockers.dispose_contents(
                store,
                actor,
                args.contents_id,
                disposed_by=args.disposed_by,
                disposed_on=args.disposed_on,
            )
        )
    if args.action == "cloakroom-in":
        return _one(
            lockers.check_in_cloakroom(
                store,
                actor,
                ticket=args.ticket,
                kind=args.kind,
                description=args.description,
                owner_name=args.owner,
                checked_on=args.checked_on,
                checked_at=args.checked_at,
                notes=args.notes,
            )
        )
    if args.action == "cloakroom":
        return _rows(
            lockers.list_cloakroom(store, status=args.status, as_of=args.as_of),
            [
                ("ticket", "TICKET"),
                ("kind", "KIND"),
                ("description", "DESCRIPTION"),
                ("days_held", "DAYS_HELD"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "cloakroom-collect":
        return _one(
            lockers.collect_cloakroom(
                store,
                actor,
                args.ticket,
                released_by=args.released_by,
                collected_on=args.collected_on,
                collected_at=args.collected_at,
                lost_ticket=args.lost_ticket,
                description_match=args.description,
                second_staff=args.second_staff,
            )
        )
    if args.action == "cloakroom-dispose":
        return _one(
            lockers.dispose_cloakroom(
                store,
                actor,
                args.ticket,
                disposed_by=args.disposed_by,
                disposed_on=args.disposed_on,
            )
        )
    if args.action == "due":
        return _one(lockers.lockers_due(store, as_of=args.as_of, at=args.at))
    if args.action == "report":
        return _one(lockers.lockers_report(store, as_of=args.as_of))
    return None
