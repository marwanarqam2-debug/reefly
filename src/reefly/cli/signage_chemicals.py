"""Signage and chemical-store commands."""

from __future__ import annotations

import argparse

from reefly import (
    chemicals,
    signage,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    sign_cmd = sub.add_parser(
        "sign", help="signage: panels, accuracy review, condition issues"
    )
    sign_sub = sign_cmd.add_subparsers(dest="action", required=True)
    create = sign_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--author", required=True)
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--species")
    create.add_argument("--material", default="")
    create.add_argument("--review-interval-days", type=int, default=365)
    create.add_argument("--claimed-conservation-status")
    create.add_argument("--claimed-diet")
    create.add_argument("--claimed-adult-size-cm", type=float)
    create.add_argument("--qr-url", default="")
    create.add_argument("--replacement-cost-cents", type=int)
    create.add_argument("--notes", default="")
    listing = sign_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--tank")
    listing.add_argument("--species")
    listing.add_argument("--as-of")
    show = sign_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    claims = sign_sub.add_parser("claims")
    claims.add_argument("code")
    claims.add_argument("--claimed-conservation-status")
    claims.add_argument("--claimed-diet")
    claims.add_argument("--claimed-adult-size-cm", type=float)
    language_add = sign_sub.add_parser("language-add")
    language_add.add_argument("code")
    language_add.add_argument("--language", required=True)
    language_add.add_argument("--translator", default="")
    language_add.add_argument("--reviewed-on")
    language_remove = sign_sub.add_parser("language-remove")
    language_remove.add_argument("code")
    language_remove.add_argument("--language", required=True)
    status = sign_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--keeper")
    status.add_argument("--on")
    status.add_argument("--reason", default="")
    review = sign_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--outcome", required=True)
    review.add_argument("--on")
    review.add_argument("--findings", default="")
    reviews = sign_sub.add_parser("reviews")
    reviews.add_argument("--sign")
    reviews.add_argument("--limit", type=int, default=50)
    issue = sign_sub.add_parser("issue")
    issue.add_argument("code")
    issue.add_argument("--kind", required=True)
    issue.add_argument("--reporter", required=True)
    issue.add_argument("--on")
    issue.add_argument("--severity", default="medium")
    issue.add_argument("--description", default="")
    issues = sign_sub.add_parser("issues")
    issues.add_argument("--sign")
    issues.add_argument("--status")
    issues.add_argument("--kind")
    issues.add_argument("--severity")
    issues.add_argument("--as-of")
    issue_start = sign_sub.add_parser("issue-start")
    issue_start.add_argument("issue_id", type=int)
    issue_resolve = sign_sub.add_parser("issue-resolve")
    issue_resolve.add_argument("issue_id", type=int)
    issue_resolve.add_argument("--keeper", required=True)
    issue_resolve.add_argument("--resolution", required=True)
    issue_resolve.add_argument("--on")
    issue_resolve.add_argument("--cost-cents", type=int)
    qr_check = sign_sub.add_parser("qr-check")
    qr_check.add_argument("code")
    qr_check.add_argument("--keeper", required=True)
    qr_check.add_argument("--result", required=True, choices=["ok", "broken"])
    qr_check.add_argument("--on")
    due = sign_sub.add_parser("due")
    due.add_argument("--as-of")
    report = sign_sub.add_parser("report")
    report.add_argument("--as-of")

    chemical_cmd = sub.add_parser(
        "chemical", help="chemicals: hazmat inventory, segregation, spills"
    )
    chemical_sub = chemical_cmd.add_subparsers(dest="action", required=True)
    create = chemical_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--hazard-class", required=True)
    create.add_argument("--unit", required=True)
    create.add_argument("--signal-word", default="warning")
    create.add_argument("--ppe", default="")
    create.add_argument("--sds-reference", default="")
    create.add_argument("--sds-reviewed-on")
    create.add_argument("--sds-review-interval-days", type=int, default=365)
    create.add_argument("--max-storage-temp-c", type=float)
    create.add_argument("--reorder-level", type=float, default=0)
    create.add_argument("--notes", default="")
    listing = chemical_sub.add_parser("list")
    listing.add_argument("--hazard-class")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = chemical_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    sds = chemical_sub.add_parser("sds-review")
    sds.add_argument("code")
    sds.add_argument("--keeper", required=True)
    sds.add_argument("--on")
    sds.add_argument("--sds-reference", default="")
    retire = chemical_sub.add_parser("retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    area_create = chemical_sub.add_parser("area-create")
    area_create.add_argument("code")
    area_create.add_argument("--name", required=True)
    area_create.add_argument("--location", default="")
    area_create.add_argument("--ventilated", action="store_true")
    area_create.add_argument("--bunded", action="store_true")
    area_create.add_argument("--max-temp-c", type=float)
    area_create.add_argument("--notes", default="")
    areas = chemical_sub.add_parser("areas")
    areas.add_argument("--status")
    area_close = chemical_sub.add_parser("area-close")
    area_close.add_argument("code")
    area_close.add_argument("--reason", required=True)
    receive = chemical_sub.add_parser("receive")
    receive.add_argument("--chemical", required=True)
    receive.add_argument("--area", required=True)
    receive.add_argument("--quantity", type=float, required=True)
    receive.add_argument("--on")
    receive.add_argument("--expires-on")
    receive.add_argument("--label", default="")
    receive.add_argument("--supplier", default="")
    receive.add_argument("--cost-cents", type=int)
    receive.add_argument("--notes", default="")
    containers = chemical_sub.add_parser("containers")
    containers.add_argument("--chemical")
    containers.add_argument("--area")
    containers.add_argument("--status")
    containers.add_argument("--as-of")
    container_show = chemical_sub.add_parser("container-show")
    container_show.add_argument("container_id", type=int)
    container_show.add_argument("--as-of")
    dispense = chemical_sub.add_parser("dispense")
    dispense.add_argument("container_id", type=int)
    dispense.add_argument("--keeper", required=True)
    dispense.add_argument("--quantity", type=float, required=True)
    dispense.add_argument("--on")
    dispense.add_argument("--tank")
    dispense.add_argument("--equipment")
    dispense.add_argument("--notes", default="")
    give_back = chemical_sub.add_parser("return")
    give_back.add_argument("container_id", type=int)
    give_back.add_argument("--keeper", required=True)
    give_back.add_argument("--quantity", type=float, required=True)
    give_back.add_argument("--on")
    give_back.add_argument("--notes", default="")
    transfer = chemical_sub.add_parser("transfer")
    transfer.add_argument("container_id", type=int)
    transfer.add_argument("--keeper", required=True)
    transfer.add_argument("--to-area", required=True)
    transfer.add_argument("--on")
    transfer.add_argument("--notes", default="")
    dispose = chemical_sub.add_parser("dispose")
    dispose.add_argument("container_id", type=int)
    dispose.add_argument("--keeper", required=True)
    dispose.add_argument("--method", required=True)
    dispose.add_argument("--on")
    dispose.add_argument("--reason", default="")
    spill = chemical_sub.add_parser("spill")
    spill.add_argument("container_id", type=int)
    spill.add_argument("--keeper", required=True)
    spill.add_argument("--quantity", type=float, required=True)
    spill.add_argument("--on")
    spill.add_argument("--description", default="")
    clear = chemical_sub.add_parser("clear-quarantine")
    clear.add_argument("container_id", type=int)
    clear.add_argument("--keeper", required=True)
    clear.add_argument("--reason", required=True)
    count = chemical_sub.add_parser("count")
    count.add_argument("container_id", type=int)
    count.add_argument("--keeper", required=True)
    count.add_argument("--counted", type=float, required=True)
    count.add_argument("--on")
    count.add_argument("--reason", default="")
    movements = chemical_sub.add_parser("movements")
    movements.add_argument("--container", type=int)
    movements.add_argument("--chemical")
    movements.add_argument("--kind")
    movements.add_argument("--limit", type=int, default=50)
    due = chemical_sub.add_parser("due")
    due.add_argument("--as-of")
    report = chemical_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "sign":
        if args.action == "create":
            return _one(
                signage.create_sign(
                    store,
                    actor,
                    code=args.code,
                    title=args.title,
                    kind=args.kind,
                    author_code=args.author,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    species_code=args.species,
                    material=args.material,
                    review_interval_days=args.review_interval_days,
                    claimed_conservation_status=(args.claimed_conservation_status),
                    claimed_diet=args.claimed_diet,
                    claimed_adult_size_cm=args.claimed_adult_size_cm,
                    qr_url=args.qr_url,
                    replacement_cost_cents=args.replacement_cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                signage.list_signs(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    species_code=args.species,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("exhibit_code", "EXHIBIT"),
                    ("tank_code", "TANK"),
                    ("species_code", "SPECIES"),
                    ("next_review_due_on", "REVIEW_DUE"),
                    ("review_overdue", "OVERDUE"),
                    ("open_issues", "ISSUES"),
                ],
            )
        if args.action == "show":
            return _one(signage.get_sign(store, args.code, as_of=args.as_of))
        if args.action == "claims":
            return _one(
                signage.update_claims(
                    store,
                    actor,
                    args.code,
                    claimed_conservation_status=(args.claimed_conservation_status),
                    claimed_diet=args.claimed_diet,
                    claimed_adult_size_cm=args.claimed_adult_size_cm,
                )
            )
        if args.action == "language-add":
            return _one(
                signage.add_language(
                    store,
                    actor,
                    args.code,
                    language=args.language,
                    translator=args.translator,
                    reviewed_on=args.reviewed_on,
                )
            )
        if args.action == "language-remove":
            return _one(
                signage.remove_language(store, actor, args.code, language=args.language)
            )
        if args.action == "status":
            return _one(
                signage.set_sign_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    keeper_code=args.keeper,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "review":
            return _one(
                signage.review_sign(
                    store,
                    actor,
                    args.code,
                    reviewer_code=args.reviewer,
                    outcome=args.outcome,
                    reviewed_on=args.on,
                    findings=args.findings,
                )
            )
        if args.action == "reviews":
            return _rows(
                signage.list_reviews(store, sign_code=args.sign, limit=args.limit),
                [
                    ("id", "ID"),
                    ("sign_code", "SIGN"),
                    ("reviewed_on", "ON"),
                    ("outcome", "OUTCOME"),
                    ("reviewer_code", "REVIEWER"),
                ],
            )
        if args.action == "issue":
            return _one(
                signage.report_issue(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    reporter_code=args.reporter,
                    reported_on=args.on,
                    severity=args.severity,
                    description=args.description,
                )
            )
        if args.action == "issues":
            return _rows(
                signage.list_issues(
                    store,
                    sign_code=args.sign,
                    status=args.status,
                    kind=args.kind,
                    severity=args.severity,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("sign_code", "SIGN"),
                    ("kind", "KIND"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("reported_on", "REPORTED"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "issue-start":
            return _one(signage.start_issue(store, actor, args.issue_id))
        if args.action == "issue-resolve":
            return _one(
                signage.resolve_issue(
                    store,
                    actor,
                    args.issue_id,
                    keeper_code=args.keeper,
                    resolution=args.resolution,
                    resolved_on=args.on,
                    cost_cents=args.cost_cents,
                )
            )
        if args.action == "qr-check":
            return _one(
                signage.check_qr(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    ok=args.result == "ok",
                    checked_on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                signage.due_signs(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("exhibit_code", "EXHIBIT"),
                    ("next_review_due_on", "REVIEW_DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(signage.signage_report(store, as_of=args.as_of))
    if command == "chemical":
        if args.action == "create":
            return _one(
                chemicals.create_chemical(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    hazard_class=args.hazard_class,
                    unit=args.unit,
                    signal_word=args.signal_word,
                    ppe=args.ppe,
                    sds_reference=args.sds_reference,
                    sds_reviewed_on=args.sds_reviewed_on,
                    sds_review_interval_days=args.sds_review_interval_days,
                    max_storage_temp_c=args.max_storage_temp_c,
                    reorder_level=args.reorder_level,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                chemicals.list_chemicals(
                    store,
                    hazard_class=args.hazard_class,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("hazard_class", "HAZARD"),
                    ("unit", "UNIT"),
                    ("on_hand", "ON_HAND"),
                    ("containers_on_site", "CONTAINERS"),
                    ("below_reorder", "BELOW_REORDER"),
                    ("sds_overdue", "SDS_OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(chemicals.get_chemical(store, args.code, as_of=args.as_of))
        if args.action == "sds-review":
            return _one(
                chemicals.record_sds_review(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reviewed_on=args.on,
                    sds_reference=args.sds_reference,
                )
            )
        if args.action == "retire":
            return _one(
                chemicals.retire_chemical(store, actor, args.code, reason=args.reason)
            )
        if args.action == "area-create":
            return _one(
                chemicals.create_area(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    location=args.location,
                    ventilated=args.ventilated,
                    bunded=args.bunded,
                    max_temp_c=args.max_temp_c,
                    notes=args.notes,
                )
            )
        if args.action == "areas":
            return _rows(
                chemicals.list_areas(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("status", "STATUS"),
                    ("ventilated", "VENTILATED"),
                    ("bunded", "BUNDED"),
                    ("containers", "CONTAINERS"),
                ],
            )
        if args.action == "area-close":
            return _one(
                chemicals.close_area(store, actor, args.code, reason=args.reason)
            )
        if args.action == "receive":
            return _one(
                chemicals.receive_container(
                    store,
                    actor,
                    chemical_code=args.chemical,
                    area_code=args.area,
                    quantity=args.quantity,
                    received_on=args.on,
                    expires_on=args.expires_on,
                    label=args.label,
                    supplier=args.supplier,
                    cost_cents=args.cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "containers":
            return _rows(
                chemicals.list_containers(
                    store,
                    chemical_code=args.chemical,
                    area_code=args.area,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("chemical_code", "CHEMICAL"),
                    ("area_code", "AREA"),
                    ("quantity", "QTY"),
                    ("unit", "UNIT"),
                    ("status", "STATUS"),
                    ("expires_on", "EXPIRES"),
                    ("expired", "EXPIRED"),
                ],
            )
        if args.action == "container-show":
            return _one(
                chemicals.get_container(store, args.container_id, as_of=args.as_of)
            )
        if args.action == "dispense":
            return _one(
                chemicals.dispense(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    tank_code=args.tank,
                    equipment_code=args.equipment,
                    notes=args.notes,
                )
            )
        if args.action == "return":
            return _one(
                chemicals.return_to_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "transfer":
            return _one(
                chemicals.transfer_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    to_area_code=args.to_area,
                    moved_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "dispose":
            return _one(
                chemicals.dispose_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    method=args.method,
                    moved_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "spill":
            return _one(
                chemicals.record_spill(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    description=args.description,
                )
            )
        if args.action == "clear-quarantine":
            return _one(
                chemicals.clear_quarantine(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    reason=args.reason,
                )
            )
        if args.action == "count":
            return _one(
                chemicals.count_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    counted_quantity=args.counted,
                    moved_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "movements":
            return _rows(
                chemicals.list_movements(
                    store,
                    container_id=args.container,
                    chemical_code=args.chemical,
                    kind=args.kind,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("container_id", "CONTAINER"),
                    ("chemical_code", "CHEMICAL"),
                    ("kind", "KIND"),
                    ("quantity", "QTY"),
                    ("keeper_code", "KEEPER"),
                    ("moved_on", "ON"),
                ],
            )
        if args.action == "due":
            return _rows(
                chemicals.due_chemicals(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("hazard_class", "HAZARD"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                chemicals.chemical_report(store, as_of=args.as_of, days=args.days)
            )
    return None
