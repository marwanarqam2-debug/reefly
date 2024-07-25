"""Exhibits, tanks, species, specimens and quarantine commands."""

from __future__ import annotations

import argparse

from reefly import (
    exhibits,
    quarantine,
    species,
    specimens,
    tanks,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    exhibit = sub.add_parser("exhibit", help="exhibits/galleries")
    exhibit_sub = exhibit.add_subparsers(dest="action", required=True)
    create = exhibit_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--theme", default="")
    create.add_argument("--visitor-capacity", type=int, default=0)
    create.add_argument("--opened-on")
    create.add_argument("--notes", default="")
    listing = exhibit_sub.add_parser("list")
    listing.add_argument("--status")
    show = exhibit_sub.add_parser("show")
    show.add_argument("code")
    status = exhibit_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    tank = sub.add_parser("tank", help="tanks and systems")
    tank_sub = tank.add_subparsers(dest="action", required=True)
    create = tank_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--exhibit", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--volume-litres", type=float, required=True)
    create.add_argument("--salinity-class", required=True)
    create.add_argument("--temp-min-c", type=float, required=True)
    create.add_argument("--temp-max-c", type=float, required=True)
    create.add_argument("--bioload-capacity-kg", type=float, required=True)
    create.add_argument("--status", default="active")
    create.add_argument("--commissioned-on")
    create.add_argument("--notes", default="")
    listing = tank_sub.add_parser("list")
    listing.add_argument("--exhibit")
    listing.add_argument("--status")
    listing.add_argument("--salinity-class")
    show = tank_sub.add_parser("show")
    show.add_argument("code")
    status = tank_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    sp = sub.add_parser("species", help="species profiles")
    sp_sub = sp.add_subparsers(dest="action", required=True)
    create = sp_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--common-name", required=True)
    create.add_argument("--scientific-name", required=True)
    create.add_argument("--salinity-class", required=True)
    create.add_argument("--temp-min-c", type=float, required=True)
    create.add_argument("--temp-max-c", type=float, required=True)
    create.add_argument("--ph-min", type=float, required=True)
    create.add_argument("--ph-max", type=float, required=True)
    create.add_argument("--salinity-min-ppt", type=float, required=True)
    create.add_argument("--salinity-max-ppt", type=float, required=True)
    create.add_argument("--diet", required=True)
    create.add_argument("--temperament", required=True)
    create.add_argument("--adult-size-cm", type=float, required=True)
    create.add_argument("--conservation-status", default="least-concern")
    create.add_argument("--min-group-size", type=int, default=1)
    create.add_argument("--bioload-kg", type=float, default=0.1)
    create.add_argument("--notes", default="")
    listing = sp_sub.add_parser("list")
    listing.add_argument("--salinity-class")
    listing.add_argument("--conservation-status")
    show = sp_sub.add_parser("show")
    show.add_argument("code")
    incompatible = sp_sub.add_parser("incompatible")
    incompatible.add_argument("species_a")
    incompatible.add_argument("species_b")
    incompatible.add_argument("--reason", default="")
    compatible = sp_sub.add_parser("compatible")
    compatible.add_argument("species_a")
    compatible.add_argument("species_b")

    specimen = sub.add_parser("specimen", help="individual animals and groups")
    specimen_sub = specimen.add_subparsers(dest="action", required=True)
    create = specimen_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--species", required=True)
    create.add_argument("--tank", required=True)
    create.add_argument("--quantity", type=int, default=1)
    create.add_argument("--name", default="")
    create.add_argument("--sex", default="unknown")
    create.add_argument("--life-stage", default="adult")
    create.add_argument("--acquired-on")
    create.add_argument("--source", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--quarantine-days", type=int)
    listing = specimen_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--species")
    listing.add_argument("--status")
    show = specimen_sub.add_parser("show")
    show.add_argument("code")
    transfer = specimen_sub.add_parser("transfer")
    transfer.add_argument("code")
    transfer.add_argument("--to", required=True)
    transfer.add_argument("--reason", default="")
    death = specimen_sub.add_parser("death")
    death.add_argument("code")
    death.add_argument("--quantity", type=int, default=1)
    death.add_argument("--died-on")
    death.add_argument("--cause", default="")
    death.add_argument("--necropsy", default="")

    qt = sub.add_parser("quarantine", help="quarantine intake and release")
    qt_sub = qt.add_subparsers(dest="action", required=True)
    listing = qt_sub.add_parser("list")
    listing.add_argument("--status")
    symptoms = qt_sub.add_parser("symptoms")
    symptoms.add_argument("specimen")
    symptoms.add_argument("--symptoms", required=True)
    clear = qt_sub.add_parser("clear")
    clear.add_argument("specimen")
    clear.add_argument("--cleared-on")
    clear.add_argument("--notes", default="")
    release = qt_sub.add_parser("release")
    release.add_argument("specimen")
    release.add_argument("--to", required=True)
    release.add_argument("--released-on")
    reject = qt_sub.add_parser("reject")
    reject.add_argument("specimen")
    reject.add_argument("--reason", default="")
    screen = qt_sub.add_parser("screen")
    screen.add_argument("specimen")
    screen.add_argument("--kind", required=True)
    screen.add_argument("--result", required=True)
    screen.add_argument("--keeper", required=True)
    screen.add_argument("--performed-on")
    screen.add_argument("--lab-ref", default="")
    screen.add_argument("--notes", default="")
    screenings = qt_sub.add_parser("screenings")
    screenings.add_argument("specimen")
    extend = qt_sub.add_parser("extend")
    extend.add_argument("specimen")
    extend.add_argument("--keeper", required=True)
    extend.add_argument("--days", type=int, required=True)
    extend.add_argument("--reason", required=True)
    due = qt_sub.add_parser("due")
    due.add_argument("--as-of")
    report = qt_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "exhibit":
        if args.action == "create":
            return _one(
                exhibits.create_exhibit(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    theme=args.theme,
                    visitor_capacity=args.visitor_capacity,
                    opened_on=args.opened_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                exhibits.list_exhibits(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("status", "STATUS"),
                    ("tank_count", "TANKS"),
                    ("total_volume_litres", "VOLUME_L"),
                ],
            )
        if args.action == "show":
            return _one(exhibits.exhibit_summary(store, args.code))
        if args.action == "status":
            return _one(
                exhibits.set_exhibit_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "tank":
        if args.action == "create":
            return _one(
                tanks.create_tank(
                    store,
                    actor,
                    code=args.code,
                    exhibit_code=args.exhibit,
                    name=args.name,
                    volume_litres=args.volume_litres,
                    salinity_class=args.salinity_class,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    bioload_capacity_kg=args.bioload_capacity_kg,
                    status=args.status,
                    commissioned_on=args.commissioned_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                tanks.list_tanks(
                    store,
                    exhibit_code=args.exhibit,
                    status=args.status,
                    salinity_class=args.salinity_class,
                ),
                [
                    ("code", "CODE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("name", "NAME"),
                    ("salinity_class", "CLASS"),
                    ("volume_litres", "VOLUME_L"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(tanks.tank_summary(store, args.code))
        if args.action == "status":
            return _one(
                tanks.set_tank_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "species":
        if args.action == "create":
            return _one(
                species.create_species(
                    store,
                    actor,
                    code=args.code,
                    common_name=args.common_name,
                    scientific_name=args.scientific_name,
                    salinity_class=args.salinity_class,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    ph_min=args.ph_min,
                    ph_max=args.ph_max,
                    salinity_min_ppt=args.salinity_min_ppt,
                    salinity_max_ppt=args.salinity_max_ppt,
                    diet=args.diet,
                    temperament=args.temperament,
                    adult_size_cm=args.adult_size_cm,
                    conservation_status=args.conservation_status,
                    min_group_size=args.min_group_size,
                    bioload_kg=args.bioload_kg,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                species.list_species(
                    store,
                    salinity_class=args.salinity_class,
                    conservation_status=args.conservation_status,
                ),
                [
                    ("code", "CODE"),
                    ("common_name", "COMMON"),
                    ("scientific_name", "SCIENTIFIC"),
                    ("salinity_class", "CLASS"),
                    ("diet", "DIET"),
                    ("conservation_status", "CONSERVATION"),
                ],
            )
        if args.action == "show":
            row = species.get_species(store, args.code)
            row["incompatible_with"] = species.incompatibilities(store, args.code)
            return _one(row)
        if args.action == "incompatible":
            return _one(
                species.add_incompatibility(
                    store, actor, args.species_a, args.species_b, reason=args.reason
                )
            )
        if args.action == "compatible":
            return _one(
                species.remove_incompatibility(
                    store, actor, args.species_a, args.species_b
                )
            )
    if command == "specimen":
        if args.action == "create":
            return _one(
                specimens.create_specimen(
                    store,
                    actor,
                    code=args.code,
                    species_code=args.species,
                    tank_code=args.tank,
                    quantity=args.quantity,
                    name=args.name,
                    sex=args.sex,
                    life_stage=args.life_stage,
                    acquired_on=args.acquired_on,
                    source=args.source,
                    notes=args.notes,
                    quarantine_days=args.quarantine_days,
                )
            )
        if args.action == "list":
            return _rows(
                specimens.list_specimens(
                    store,
                    tank_code=args.tank,
                    species_code=args.species,
                    status=args.status,
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("common_name", "COMMON"),
                    ("tank_code", "TANK"),
                    ("quantity", "QTY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(specimens.specimen_history(store, args.code))
        if args.action == "transfer":
            return _one(
                specimens.transfer_specimen(
                    store, actor, args.code, args.to, reason=args.reason
                )
            )
        if args.action == "death":
            return _one(
                specimens.record_death(
                    store,
                    actor,
                    args.code,
                    quantity=args.quantity,
                    died_on=args.died_on,
                    cause=args.cause,
                    necropsy=args.necropsy,
                )
            )
    if command == "quarantine":
        if args.action == "list":
            return _rows(
                quarantine.list_cases(store, status=args.status),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("intake_on", "INTAKE"),
                    ("status", "STATUS"),
                    ("earliest_clearance_on", "CLEAR_FROM"),
                    ("days_remaining", "DAYS_LEFT"),
                    ("extension_days", "EXT_DAYS"),
                    ("panel_negative", "PANEL_OK"),
                    ("panel_total", "PANEL_OF"),
                    ("ready_to_clear", "READY"),
                ],
            )
        if args.action == "symptoms":
            return _one(
                quarantine.record_symptoms(store, actor, args.specimen, args.symptoms)
            )
        if args.action == "clear":
            return _one(
                quarantine.clear_case(
                    store,
                    actor,
                    args.specimen,
                    cleared_on=args.cleared_on,
                    notes=args.notes,
                )
            )
        if args.action == "release":
            return _one(
                quarantine.release_case(
                    store,
                    actor,
                    args.specimen,
                    args.to,
                    released_on=args.released_on,
                )
            )
        if args.action == "reject":
            return _one(
                quarantine.reject_case(store, actor, args.specimen, reason=args.reason)
            )
        if args.action == "screen":
            return _one(
                quarantine.record_screening(
                    store,
                    actor,
                    args.specimen,
                    test_kind=args.kind,
                    result=args.result,
                    performed_by=args.keeper,
                    performed_on=args.performed_on,
                    lab_ref=args.lab_ref,
                    notes=args.notes,
                )
            )
        if args.action == "screenings":
            return _rows(
                quarantine.list_screenings(store, args.specimen),
                [
                    ("id", "ID"),
                    ("test_kind", "KIND"),
                    ("result", "RESULT"),
                    ("performed_on", "PERFORMED"),
                    ("performed_by", "BY"),
                    ("lab_ref", "LAB_REF"),
                ],
            )
        if args.action == "extend":
            return _one(
                quarantine.extend_observation(
                    store,
                    actor,
                    args.specimen,
                    keeper_code=args.keeper,
                    days=args.days,
                    reason=args.reason,
                )
            )
        if args.action == "due":
            return _rows(
                quarantine.due_cases(store, as_of=args.as_of),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("earliest_clearance_on", "CLEAR_FROM"),
                    ("panel_negative", "PANEL_OK"),
                    ("panel_total", "PANEL_OF"),
                    ("ready_to_clear", "READY"),
                    ("blockers", "BLOCKERS"),
                ],
            )
        if args.action == "report":
            return _one(quarantine.quarantine_report(store, as_of=args.as_of))
    return None
