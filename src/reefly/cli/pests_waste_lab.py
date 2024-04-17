"""Pest-control, waste and laboratory commands."""

from __future__ import annotations

import argparse

from reefly import (
    lab,
    pests,
    waste,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    pest_cmd = sub.add_parser(
        "pest", help="pest management: monitors, sightings, treatments"
    )
    pest_sub = pest_cmd.add_subparsers(dest="action", required=True)
    create = pest_sub.add_parser("profile-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--risk", default="medium")
    create.add_argument("--notes", default="")
    listing = pest_sub.add_parser("profiles")
    listing.add_argument("--category")
    listing.add_argument("--risk")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = pest_sub.add_parser("profile-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    retire = pest_sub.add_parser("profile-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    zone_create = pest_sub.add_parser("zone-create")
    zone_create.add_argument("code")
    zone_create.add_argument("--name", required=True)
    zone_create.add_argument("--sensitivity", required=True)
    zone_create.add_argument("--exhibit")
    zone_create.add_argument("--location", default="")
    zone_create.add_argument("--notes", default="")
    zones = pest_sub.add_parser("zones")
    zones.add_argument("--sensitivity")
    zones.add_argument("--status")
    zones.add_argument("--exhibit")
    zone_close = pest_sub.add_parser("zone-close")
    zone_close.add_argument("code")
    zone_close.add_argument("--reason", required=True)
    monitor_create = pest_sub.add_parser("monitor-create")
    monitor_create.add_argument("code")
    monitor_create.add_argument("--zone", required=True)
    monitor_create.add_argument("--kind", required=True)
    monitor_create.add_argument("--installed-on")
    monitor_create.add_argument("--check-interval-days", type=int, default=14)
    monitor_create.add_argument("--notes", default="")
    monitors = pest_sub.add_parser("monitors")
    monitors.add_argument("--zone")
    monitors.add_argument("--kind")
    monitors.add_argument("--status")
    monitors.add_argument("--as-of")
    monitor_show = pest_sub.add_parser("monitor-show")
    monitor_show.add_argument("code")
    monitor_show.add_argument("--as-of")
    monitor_remove = pest_sub.add_parser("monitor-remove")
    monitor_remove.add_argument("code")
    monitor_remove.add_argument("--reason", required=True)
    monitor_remove.add_argument("--on")
    inspect = pest_sub.add_parser("inspect")
    inspect.add_argument("code")
    inspect.add_argument("--keeper", required=True)
    inspect.add_argument("--result", required=True)
    inspect.add_argument("--on")
    inspect.add_argument("--catch-count", type=int, default=0)
    inspect.add_argument("--pest")
    inspect.add_argument("--notes", default="")
    inspections = pest_sub.add_parser("inspections")
    inspections.add_argument("--monitor")
    inspections.add_argument("--zone")
    inspections.add_argument("--result")
    inspections.add_argument("--pest")
    inspections.add_argument("--limit", type=int, default=50)
    sighting = pest_sub.add_parser("sighting-report")
    sighting.add_argument("--zone", required=True)
    sighting.add_argument("--keeper", required=True)
    sighting.add_argument("--description", required=True)
    sighting.add_argument("--severity", default="medium")
    sighting.add_argument("--pest")
    sighting.add_argument("--on")
    sightings = pest_sub.add_parser("sightings")
    sightings.add_argument("--zone")
    sightings.add_argument("--status")
    sightings.add_argument("--severity")
    sightings.add_argument("--pest")
    sightings.add_argument("--as-of")
    sighting_close = pest_sub.add_parser("sighting-close")
    sighting_close.add_argument("sighting_id", type=int)
    sighting_close.add_argument("--keeper", required=True)
    sighting_close.add_argument("--resolution", required=True)
    sighting_close.add_argument("--on")
    treat = pest_sub.add_parser("treat")
    treat.add_argument("--zone", required=True)
    treat.add_argument("--keeper", required=True)
    treat.add_argument("--method", required=True)
    treat.add_argument("--on")
    treat.add_argument("--chemical")
    treat.add_argument("--sighting", type=int)
    treat.add_argument("--area-closed", action="store_true")
    treat.add_argument("--notes", default="")
    treatments = pest_sub.add_parser("treatments")
    treatments.add_argument("--zone")
    treatments.add_argument("--method")
    treatments.add_argument("--limit", type=int, default=50)
    due = pest_sub.add_parser("due")
    due.add_argument("--as-of")
    report = pest_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    waste_cmd = sub.add_parser(
        "waste", help="waste and recycling: streams, bins, diversion"
    )
    waste_sub = waste_cmd.add_subparsers(dest="action", required=True)
    create = waste_sub.add_parser("stream-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--contamination-limit-percent", type=float, default=10)
    create.add_argument("--notes", default="")
    listing = waste_sub.add_parser("streams")
    listing.add_argument("--category")
    listing.add_argument("--status")
    show = waste_sub.add_parser("stream-show")
    show.add_argument("code")
    retire = waste_sub.add_parser("stream-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    contractor_create = waste_sub.add_parser("contractor-create")
    contractor_create.add_argument("code")
    contractor_create.add_argument("--name", required=True)
    contractor_create.add_argument("--licence-ref", default="")
    contractor_create.add_argument("--licence-expires-on")
    contractor_create.add_argument("--licensed-hazardous", action="store_true")
    contractor_create.add_argument("--notes", default="")
    contractors = waste_sub.add_parser("contractors")
    contractors.add_argument("--status")
    contractors.add_argument("--as-of")
    contractor_status = waste_sub.add_parser("contractor-status")
    contractor_status.add_argument("code")
    contractor_status.add_argument("status")
    contractor_status.add_argument("--reason", required=True)
    bin_create = waste_sub.add_parser("bin-create")
    bin_create.add_argument("code")
    bin_create.add_argument("--stream", required=True)
    bin_create.add_argument("--location", required=True)
    bin_create.add_argument("--capacity-kg", type=float, required=True)
    bin_create.add_argument("--exhibit")
    bin_create.add_argument("--installed-on")
    bin_create.add_argument("--collection-interval-days", type=int, default=7)
    bin_create.add_argument("--notes", default="")
    bins = waste_sub.add_parser("bins")
    bins.add_argument("--stream")
    bins.add_argument("--status")
    bins.add_argument("--exhibit")
    bins.add_argument("--as-of")
    bin_show = waste_sub.add_parser("bin-show")
    bin_show.add_argument("code")
    bin_show.add_argument("--as-of")
    bin_remove = waste_sub.add_parser("bin-remove")
    bin_remove.add_argument("code")
    bin_remove.add_argument("--reason", required=True)
    bin_remove.add_argument("--on")
    collect = waste_sub.add_parser("collect")
    collect.add_argument("code")
    collect.add_argument("--contractor", required=True)
    collect.add_argument("--keeper", required=True)
    collect.add_argument("--weight-kg", type=float, required=True)
    collect.add_argument("--on")
    collect.add_argument("--contamination-percent", type=float, default=0)
    collect.add_argument("--outcome", default="accepted")
    collect.add_argument("--rejection-reason", default="")
    collect.add_argument("--manifest-ref", default="")
    collect.add_argument("--cost-cents", type=int)
    collect.add_argument("--overfill-reason", default="")
    collect.add_argument("--notes", default="")
    collections = waste_sub.add_parser("collections")
    collections.add_argument("--bin")
    collections.add_argument("--stream")
    collections.add_argument("--contractor")
    collections.add_argument("--outcome")
    collections.add_argument("--limit", type=int, default=50)
    goal = waste_sub.add_parser("goal-set")
    goal.add_argument("--month", required=True)
    goal.add_argument("--diversion-target-percent", type=float, required=True)
    goal.add_argument("--keeper", required=True)
    goal.add_argument("--notes", default="")
    waste_sub.add_parser("goals")
    due = waste_sub.add_parser("due")
    due.add_argument("--as-of")
    report = waste_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    lab_cmd = sub.add_parser(
        "lab", help="veterinary laboratory: orders, samples, results"
    )
    lab_sub = lab_cmd.add_subparsers(dest="action", required=True)
    create = lab_sub.add_parser("analyte-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--unit", required=True)
    create.add_argument("--sample-kind", required=True)
    create.add_argument("--method", default="")
    create.add_argument("--turnaround-days", type=int, default=3)
    create.add_argument("--notes", default="")
    listing = lab_sub.add_parser("analytes")
    listing.add_argument("--sample-kind")
    listing.add_argument("--status")
    retire = lab_sub.add_parser("analyte-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    range_set = lab_sub.add_parser("range-set")
    range_set.add_argument("--analyte", required=True)
    range_set.add_argument("--species", required=True)
    range_set.add_argument("--low", type=float, required=True)
    range_set.add_argument("--high", type=float, required=True)
    range_set.add_argument("--critical-low", type=float)
    range_set.add_argument("--critical-high", type=float)
    range_set.add_argument("--life-stage", default="any")
    range_set.add_argument("--notes", default="")
    ranges = lab_sub.add_parser("ranges")
    ranges.add_argument("--analyte")
    ranges.add_argument("--species")
    order_create = lab_sub.add_parser("order-create")
    order_create.add_argument("code")
    order_create.add_argument("--specimen", required=True)
    order_create.add_argument("--keeper", required=True)
    order_create.add_argument("--reason", required=True)
    order_create.add_argument("--kind", default="diagnostic")
    order_create.add_argument("--priority", default="routine")
    order_create.add_argument("--on")
    order_create.add_argument("--notes", default="")
    orders = lab_sub.add_parser("orders")
    orders.add_argument("--specimen")
    orders.add_argument("--status")
    orders.add_argument("--priority")
    orders.add_argument("--as-of")
    show = lab_sub.add_parser("order-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    cancel = lab_sub.add_parser("order-cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    sample_add = lab_sub.add_parser("sample-add")
    sample_add.add_argument("code")
    sample_add.add_argument("--order", required=True)
    sample_add.add_argument("--analyte", required=True)
    sample_add.add_argument("--keeper", required=True)
    sample_add.add_argument("--on")
    sample_add.add_argument("--volume-ml", type=float)
    sample_add.add_argument("--location", default="")
    sample_add.add_argument("--notes", default="")
    samples = lab_sub.add_parser("samples")
    samples.add_argument("--order")
    samples.add_argument("--analyte")
    samples.add_argument("--status")
    samples.add_argument("--specimen")
    samples.add_argument("--limit", type=int, default=100)
    sample_show = lab_sub.add_parser("sample-show")
    sample_show.add_argument("code")
    receive = lab_sub.add_parser("sample-receive")
    receive.add_argument("code")
    receive.add_argument("--keeper", required=True)
    receive.add_argument("--on")
    receive.add_argument("--location", default="laboratory")
    start = lab_sub.add_parser("sample-start")
    start.add_argument("code")
    start.add_argument("--keeper", required=True)
    start.add_argument("--on")
    start.add_argument("--location", default="laboratory")
    reject = lab_sub.add_parser("sample-reject")
    reject.add_argument("code")
    reject.add_argument("--keeper", required=True)
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    recollect = lab_sub.add_parser("sample-recollect")
    recollect.add_argument("code")
    recollect.add_argument("--new-code", required=True)
    recollect.add_argument("--keeper", required=True)
    recollect.add_argument("--on")
    recollect.add_argument("--volume-ml", type=float)
    recollect.add_argument("--location", default="")
    recollect.add_argument("--notes", default="")
    result = lab_sub.add_parser("result-report")
    result.add_argument("code")
    result.add_argument("--value", type=float, required=True)
    result.add_argument("--keeper", required=True)
    result.add_argument("--on")
    result.add_argument("--notes", default="")
    results = lab_sub.add_parser("results")
    results.add_argument("--specimen")
    results.add_argument("--analyte")
    results.add_argument("--flag")
    results.add_argument("--unacknowledged-critical", action="store_true")
    results.add_argument("--limit", type=int, default=100)
    ack = lab_sub.add_parser("result-ack")
    ack.add_argument("result_id", type=int)
    ack.add_argument("--keeper", required=True)
    ack.add_argument("--on")
    ack.add_argument("--notes", default="")
    due = lab_sub.add_parser("due")
    due.add_argument("--as-of")
    report = lab_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "pest":
        if args.action == "profile-create":
            return _one(
                pests.create_profile(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    risk=args.risk,
                    notes=args.notes,
                )
            )
        if args.action == "profiles":
            return _rows(
                pests.list_profiles(
                    store,
                    category=args.category,
                    risk=args.risk,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("risk", "RISK"),
                    ("status", "STATUS"),
                    ("open_sightings", "OPEN"),
                    ("total_catches", "CATCHES"),
                ],
            )
        if args.action == "profile-show":
            return _one(pests.get_profile(store, args.code, as_of=args.as_of))
        if args.action == "profile-retire":
            return _one(
                pests.retire_profile(store, actor, args.code, reason=args.reason)
            )
        if args.action == "zone-create":
            return _one(
                pests.create_zone(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    sensitivity=args.sensitivity,
                    exhibit_code=args.exhibit,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "zones":
            return _rows(
                pests.list_zones(
                    store,
                    sensitivity=args.sensitivity,
                    status=args.status,
                    exhibit_code=args.exhibit,
                ),
                [
                    ("code", "CODE"),
                    ("sensitivity", "SENSITIVITY"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                    ("active_monitors", "MONITORS"),
                    ("open_sightings", "OPEN"),
                ],
            )
        if args.action == "zone-close":
            return _one(pests.close_zone(store, actor, args.code, reason=args.reason))
        if args.action == "monitor-create":
            return _one(
                pests.create_monitor(
                    store,
                    actor,
                    code=args.code,
                    zone_code=args.zone,
                    kind=args.kind,
                    installed_on=args.installed_on,
                    check_interval_days=args.check_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "monitors":
            return _rows(
                pests.list_monitors(
                    store,
                    zone_code=args.zone,
                    kind=args.kind,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("zone_code", "ZONE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue", "OVERDUE"),
                    ("total_catches", "CATCHES"),
                ],
            )
        if args.action == "monitor-show":
            return _one(pests.get_monitor(store, args.code, as_of=args.as_of))
        if args.action == "monitor-remove":
            return _one(
                pests.remove_monitor(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    removed_on=args.on,
                )
            )
        if args.action == "inspect":
            return _one(
                pests.record_inspection(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    result=args.result,
                    inspected_on=args.on,
                    catch_count=args.catch_count,
                    pest_code=args.pest,
                    notes=args.notes,
                )
            )
        if args.action == "inspections":
            return _rows(
                pests.list_inspections(
                    store,
                    monitor_code=args.monitor,
                    zone_code=args.zone,
                    result=args.result,
                    pest_code=args.pest,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("monitor_code", "MONITOR"),
                    ("zone_code", "ZONE"),
                    ("result", "RESULT"),
                    ("catch_count", "CATCH"),
                    ("pest_code", "PEST"),
                    ("inspected_on", "ON"),
                ],
            )
        if args.action == "sighting-report":
            return _one(
                pests.report_sighting(
                    store,
                    actor,
                    zone_code=args.zone,
                    reported_by=args.keeper,
                    description=args.description,
                    severity=args.severity,
                    pest_code=args.pest,
                    reported_on=args.on,
                )
            )
        if args.action == "sightings":
            return _rows(
                pests.list_sightings(
                    store,
                    zone_code=args.zone,
                    status=args.status,
                    severity=args.severity,
                    pest_code=args.pest,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("pest_code", "PEST"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("age_days", "AGE_DAYS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "sighting-close":
            return _one(
                pests.close_sighting(
                    store,
                    actor,
                    args.sighting_id,
                    keeper_code=args.keeper,
                    resolution=args.resolution,
                    closed_on=args.on,
                )
            )
        if args.action == "treat":
            return _one(
                pests.record_treatment(
                    store,
                    actor,
                    zone_code=args.zone,
                    keeper_code=args.keeper,
                    method=args.method,
                    treated_on=args.on,
                    chemical_code=args.chemical,
                    sighting_id=args.sighting,
                    area_closed=args.area_closed,
                    notes=args.notes,
                )
            )
        if args.action == "treatments":
            return _rows(
                pests.list_treatments(
                    store,
                    zone_code=args.zone,
                    method=args.method,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("method", "METHOD"),
                    ("chemical_code", "CHEMICAL"),
                    ("keeper_code", "KEEPER"),
                    ("treated_on", "ON"),
                ],
            )
        if args.action == "due":
            return _rows(
                pests.due_pests(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("zone_code", "ZONE"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(pests.pest_report(store, as_of=args.as_of, days=args.days))
    if command == "waste":
        if args.action == "stream-create":
            return _one(
                waste.create_stream(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    contamination_limit_percent=(args.contamination_limit_percent),
                    notes=args.notes,
                )
            )
        if args.action == "streams":
            return _rows(
                waste.list_streams(store, category=args.category, status=args.status),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("status", "STATUS"),
                    ("active_bins", "BINS"),
                    ("accepted_kg", "ACCEPTED_KG"),
                    ("diverted", "DIVERTED"),
                ],
            )
        if args.action == "stream-show":
            return _one(waste.get_stream(store, args.code))
        if args.action == "stream-retire":
            return _one(
                waste.retire_stream(store, actor, args.code, reason=args.reason)
            )
        if args.action == "contractor-create":
            return _one(
                waste.create_contractor(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    licence_ref=args.licence_ref,
                    licence_expires_on=args.licence_expires_on,
                    licensed_hazardous=args.licensed_hazardous,
                    notes=args.notes,
                )
            )
        if args.action == "contractors":
            return _rows(
                waste.list_contractors(store, status=args.status, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("status", "STATUS"),
                    ("licensed_hazardous", "HAZARDOUS"),
                    ("licence_expires_on", "LICENCE_EXPIRES"),
                    ("licence_expired", "EXPIRED"),
                ],
            )
        if args.action == "contractor-status":
            return _one(
                waste.set_contractor_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "bin-create":
            return _one(
                waste.create_bin(
                    store,
                    actor,
                    code=args.code,
                    stream_code=args.stream,
                    location=args.location,
                    capacity_kg=args.capacity_kg,
                    exhibit_code=args.exhibit,
                    installed_on=args.installed_on,
                    collection_interval_days=args.collection_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "bins":
            return _rows(
                waste.list_bins(
                    store,
                    stream_code=args.stream,
                    status=args.status,
                    exhibit_code=args.exhibit,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("stream_code", "STREAM"),
                    ("location", "LOCATION"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "bin-show":
            return _one(waste.get_bin(store, args.code, as_of=args.as_of))
        if args.action == "bin-remove":
            return _one(
                waste.remove_bin(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    removed_on=args.on,
                )
            )
        if args.action == "collect":
            return _one(
                waste.record_collection(
                    store,
                    actor,
                    args.code,
                    contractor_code=args.contractor,
                    keeper_code=args.keeper,
                    weight_kg=args.weight_kg,
                    collected_on=args.on,
                    contamination_percent=args.contamination_percent,
                    outcome=args.outcome,
                    rejection_reason=args.rejection_reason,
                    manifest_ref=args.manifest_ref,
                    cost_cents=args.cost_cents,
                    overfill_reason=args.overfill_reason,
                    notes=args.notes,
                )
            )
        if args.action == "collections":
            return _rows(
                waste.list_collections(
                    store,
                    bin_code=args.bin,
                    stream_code=args.stream,
                    contractor_code=args.contractor,
                    outcome=args.outcome,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("bin_code", "BIN"),
                    ("stream_code", "STREAM"),
                    ("weight_kg", "KG"),
                    ("contamination_percent", "CONTAMINATION"),
                    ("outcome", "OUTCOME"),
                    ("collected_on", "ON"),
                ],
            )
        if args.action == "goal-set":
            return _one(
                waste.set_goal(
                    store,
                    actor,
                    month=args.month,
                    diversion_target_percent=args.diversion_target_percent,
                    keeper_code=args.keeper,
                    notes=args.notes,
                )
            )
        if args.action == "goals":
            return _rows(
                waste.list_goals(store),
                [
                    ("month", "MONTH"),
                    ("diversion_target_percent", "TARGET_PERCENT"),
                    ("set_by", "SET_BY"),
                ],
            )
        if args.action == "due":
            return _rows(
                waste.due_waste(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("stream_code", "STREAM"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(waste.waste_report(store, as_of=args.as_of, days=args.days))
    if command == "lab":
        if args.action == "analyte-create":
            return _one(
                lab.create_analyte(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    unit=args.unit,
                    sample_kind=args.sample_kind,
                    method=args.method,
                    turnaround_days=args.turnaround_days,
                    notes=args.notes,
                )
            )
        if args.action == "analytes":
            return _rows(
                lab.list_analytes(
                    store, sample_kind=args.sample_kind, status=args.status
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("unit", "UNIT"),
                    ("sample_kind", "SAMPLE"),
                    ("status", "STATUS"),
                    ("reference_ranges", "RANGES"),
                    ("open_samples", "OPEN"),
                ],
            )
        if args.action == "analyte-retire":
            return _one(lab.retire_analyte(store, actor, args.code, reason=args.reason))
        if args.action == "range-set":
            return _one(
                lab.set_reference_range(
                    store,
                    actor,
                    analyte_code=args.analyte,
                    species_code=args.species,
                    low=args.low,
                    high=args.high,
                    critical_low=args.critical_low,
                    critical_high=args.critical_high,
                    life_stage=args.life_stage,
                    notes=args.notes,
                )
            )
        if args.action == "ranges":
            return _rows(
                lab.list_reference_ranges(
                    store, analyte_code=args.analyte, species_code=args.species
                ),
                [
                    ("analyte_code", "ANALYTE"),
                    ("species_code", "SPECIES"),
                    ("life_stage", "STAGE"),
                    ("low_value", "LOW"),
                    ("high_value", "HIGH"),
                    ("critical_low", "CRIT_LOW"),
                    ("critical_high", "CRIT_HIGH"),
                ],
            )
        if args.action == "order-create":
            return _one(
                lab.create_order(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    requested_by=args.keeper,
                    reason=args.reason,
                    kind=args.kind,
                    priority=args.priority,
                    ordered_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "orders":
            return _rows(
                lab.list_orders(
                    store,
                    specimen_code=args.specimen,
                    status=args.status,
                    priority=args.priority,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("kind", "KIND"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("due_on", "DUE"),
                    ("pending", "PENDING"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "order-show":
            order = lab.get_order(store, args.code, as_of=args.as_of)
            return _one(order)
        if args.action == "order-cancel":
            order = lab.cancel_order(
                store, actor, args.code, reason=args.reason, cancelled_on=args.on
            )
            return _one(order)
        if args.action == "sample-add":
            sample = lab.add_sample(
                store,
                actor,
                args.order,
                code=args.code,
                analyte_code=args.analyte,
                collected_by=args.keeper,
                collected_on=args.on,
                volume_ml=args.volume_ml,
                location=args.location,
                notes=args.notes,
            )
            return _one(sample)
        if args.action == "samples":
            return _rows(
                lab.list_samples(
                    store,
                    order_code=args.order,
                    analyte_code=args.analyte,
                    status=args.status,
                    specimen_code=args.specimen,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("order_code", "ORDER"),
                    ("analyte_code", "ANALYTE"),
                    ("specimen_code", "SPECIMEN"),
                    ("status", "STATUS"),
                    ("collected_on", "COLLECTED"),
                    ("result_flag", "FLAG"),
                ],
            )
        if args.action == "sample-show":
            sample = lab.get_sample(store, args.code)
            return _one(sample)
        if args.action == "sample-receive":
            sample = lab.receive_sample(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                on=args.on,
                location=args.location,
            )
            return _one(sample)
        if args.action == "sample-start":
            sample = lab.start_analysis(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                on=args.on,
                location=args.location,
            )
            return _one(sample)
        if args.action == "sample-reject":
            sample = lab.reject_sample(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                reason=args.reason,
                on=args.on,
            )
            return _one(sample)
        if args.action == "sample-recollect":
            sample = lab.recollect_sample(
                store,
                actor,
                args.code,
                new_code=args.new_code,
                collected_by=args.keeper,
                collected_on=args.on,
                volume_ml=args.volume_ml,
                location=args.location,
                notes=args.notes,
            )
            return _one(sample)
        if args.action == "result-report":
            return _one(
                lab.report_result(
                    store,
                    actor,
                    args.code,
                    value=args.value,
                    reported_by=args.keeper,
                    reported_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "results":
            return _rows(
                lab.list_results(
                    store,
                    specimen_code=args.specimen,
                    analyte_code=args.analyte,
                    flag=args.flag,
                    unacknowledged_critical=args.unacknowledged_critical,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("sample_code", "SAMPLE"),
                    ("analyte_code", "ANALYTE"),
                    ("specimen_code", "SPECIMEN"),
                    ("value", "VALUE"),
                    ("unit", "UNIT"),
                    ("flag", "FLAG"),
                    ("acknowledged", "ACK"),
                ],
            )
        if args.action == "result-ack":
            return _one(
                lab.acknowledge_result(
                    store,
                    actor,
                    args.result_id,
                    keeper_code=args.keeper,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "due":
            return _rows(
                lab.due_lab(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("specimen_code", "SPECIMEN"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            report = lab.lab_report(store, as_of=args.as_of, days=args.days)
            return _one(report)
    return None
