"""Biosecurity and animal-transport commands."""

from __future__ import annotations

import argparse

from reefly import (
    biosecurity,
    exposure,
    transport,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    biosecurity_cmd = sub.add_parser(
        "biosecurity", help="pests, pathogens, outbreaks and fallow"
    )
    bio_sub = biosecurity_cmd.add_subparsers(dest="action", required=True)
    threat_create = bio_sub.add_parser("threat-create")
    threat_create.add_argument("code")
    threat_create.add_argument("--name", required=True)
    threat_create.add_argument("--kind", required=True)
    threat_create.add_argument("--host-scope", default="all")
    threat_create.add_argument("--severity", default="moderate")
    threat_create.add_argument("--fallow-days", type=int, default=30)
    threat_create.add_argument("--treatment-notes", default="")
    threat_create.add_argument("--notes", default="")
    threats = bio_sub.add_parser("threats")
    threats.add_argument("--kind")
    outbreak = bio_sub.add_parser("outbreak")
    outbreak.add_argument("code")
    outbreak.add_argument("--threat", required=True)
    outbreak.add_argument("--tank", required=True)
    outbreak.add_argument("--detected-on")
    outbreak.add_argument("--source", default="")
    outbreak.add_argument("--severity")
    outbreak.add_argument("--notes", default="")
    outbreaks = bio_sub.add_parser("outbreaks")
    outbreaks.add_argument("--status")
    outbreaks.add_argument("--tank")
    outbreaks.add_argument("--threat")
    outbreak_show = bio_sub.add_parser("outbreak-show")
    outbreak_show.add_argument("code")
    outbreak_status = bio_sub.add_parser("outbreak-status")
    outbreak_status.add_argument("code")
    outbreak_status.add_argument("status")
    outbreak_status.add_argument("--on")
    outbreak_status.add_argument("--reason", default="")
    observe = bio_sub.add_parser("observe")
    observe.add_argument("outbreak")
    observe.add_argument("--result", required=True)
    observe.add_argument("--on")
    observe.add_argument("--affected", type=int, default=0)
    observe.add_argument("--specimen")
    observe.add_argument("--notes", default="")
    observations = bio_sub.add_parser("observations")
    observations.add_argument("outbreak")
    treat = bio_sub.add_parser("treat")
    treat.add_argument("outbreak")
    treat.add_argument("--kind", required=True)
    treat.add_argument("--product", default="")
    treat.add_argument("--dose", default="")
    treat.add_argument("--on")
    treat.add_argument("--withdrawal-days", type=int, default=0)
    treat.add_argument("--notes", default="")
    treatments = bio_sub.add_parser("treatments")
    treatments.add_argument("outbreak")
    check_tank = bio_sub.add_parser("check-tank")
    check_tank.add_argument("tank")
    fallow_start = bio_sub.add_parser("fallow-start")
    fallow_start.add_argument("code")
    fallow_start.add_argument("--tank", required=True)
    fallow_start.add_argument("--threat", required=True)
    fallow_start.add_argument("--started-on")
    fallow_start.add_argument("--required-days", type=int)
    fallow_start.add_argument("--notes", default="")
    fallows = bio_sub.add_parser("fallows")
    fallows.add_argument("--status")
    fallows.add_argument("--tank")
    fallow_complete = bio_sub.add_parser("fallow-complete")
    fallow_complete.add_argument("code")
    fallow_complete.add_argument("--on")
    fallow_complete.add_argument("--abandon", action="store_true")
    fallow_complete.add_argument("--reason", default="")
    report = bio_sub.add_parser("report")
    report.add_argument("--as-of")
    trace = bio_sub.add_parser("trace", help="trace outbreak exposure contacts")
    trace.add_argument("code")
    trace.add_argument("--outbreak", required=True)
    trace.add_argument("--window-days", type=int)
    trace.add_argument("--traced-on")
    trace.add_argument("--notes", default="")
    traces = bio_sub.add_parser("traces")
    traces.add_argument("--outbreak")
    traces.add_argument("--status")
    trace_show = bio_sub.add_parser("trace-show")
    trace_show.add_argument("code")
    contacts = bio_sub.add_parser("contacts")
    contacts.add_argument("trace")
    contacts.add_argument("--status")
    contacts.add_argument("--risk")
    contact_status = bio_sub.add_parser("contact-status")
    contact_status.add_argument("trace")
    contact_status.add_argument("specimen")
    contact_status.add_argument("status")
    contact_status.add_argument("--on")
    contact_status.add_argument("--reason", default="")
    contact_status.add_argument("--outbreak-code")
    trace_due = bio_sub.add_parser("trace-due")
    trace_due.add_argument("--as-of")
    trace_report = bio_sub.add_parser("trace-report")
    trace_report.add_argument("--as-of")

    transport_cmd = sub.add_parser(
        "transport", help="animal transport shipments and containers"
    )
    tr_sub = transport_cmd.add_subparsers(dest="action", required=True)
    container_create = tr_sub.add_parser("container-create")
    container_create.add_argument("code")
    container_create.add_argument("--name", required=True)
    container_create.add_argument("--kind", default="box")
    container_create.add_argument("--volume-litres", type=float, required=True)
    container_create.add_argument("--max-animals", type=int, default=1)
    container_create.add_argument("--oxygen-system", default="air")
    container_create.add_argument("--insulated", action="store_true")
    container_create.add_argument("--notes", default="")
    containers = tr_sub.add_parser("containers")
    containers.add_argument("--status")
    container_status = tr_sub.add_parser("container-status")
    container_status.add_argument("code")
    container_status.add_argument("status")
    container_status.add_argument("--reason", default="")
    plan = tr_sub.add_parser("plan")
    plan.add_argument("code")
    plan.add_argument("--direction", required=True)
    plan.add_argument("--purpose", required=True)
    plan.add_argument("--institution", required=True)
    plan.add_argument("--departs-on", required=True)
    plan.add_argument("--expected-arrival-on", required=True)
    plan.add_argument("--permit")
    plan.add_argument("--deaccession")
    plan.add_argument("--destination-tank")
    plan.add_argument("--carrier", default="")
    plan.add_argument("--transport-cost")
    plan.add_argument("--notes", default="")
    shipments = tr_sub.add_parser("shipments")
    shipments.add_argument("--status")
    shipments.add_argument("--direction")
    shipments.add_argument("--institution")
    shipments.add_argument("--as-of")
    shipment_show = tr_sub.add_parser("show")
    shipment_show.add_argument("code")
    shipment_show.add_argument("--as-of")
    add = tr_sub.add_parser("add")
    add.add_argument("shipment")
    add.add_argument("specimen")
    remove = tr_sub.add_parser("remove")
    remove.add_argument("shipment")
    remove.add_argument("specimen")
    pack = tr_sub.add_parser("pack")
    pack.add_argument("shipment")
    pack.add_argument("specimen")
    pack.add_argument("--container", required=True)
    pack.add_argument("--temperature", type=float, required=True)
    pack.add_argument("--ph", type=float, required=True)
    pack.add_argument("--salinity", type=float, required=True)
    pack.add_argument("--ammonia", type=float, default=0.0)
    pack.add_argument("--oxygen", type=float, default=7.0)
    pack.add_argument("--on")
    packed = tr_sub.add_parser("packed")
    packed.add_argument("shipment")
    depart = tr_sub.add_parser("depart")
    depart.add_argument("shipment")
    depart.add_argument("--on")
    checkpoint = tr_sub.add_parser("checkpoint")
    checkpoint.add_argument("shipment")
    checkpoint.add_argument("--location", required=True)
    checkpoint.add_argument("--temperature", type=float, required=True)
    checkpoint.add_argument("--oxygen-failed", action="store_true")
    checkpoint.add_argument("--on")
    checkpoint.add_argument("--notes", default="")
    checkpoints = tr_sub.add_parser("checkpoints")
    checkpoints.add_argument("shipment")
    arrive = tr_sub.add_parser("arrive")
    arrive.add_argument("shipment")
    arrive.add_argument("--on")
    condition = tr_sub.add_parser("condition")
    condition.add_argument("shipment")
    condition.add_argument("specimen")
    condition.add_argument("--condition", required=True)
    condition.add_argument("--notes", default="")
    acclimate = tr_sub.add_parser("acclimate")
    acclimate.add_argument("shipment")
    acclimate.add_argument("specimen")
    acclimate.add_argument("--bag-temperature", type=float, required=True)
    acclimate.add_argument("--tank-temperature", type=float, required=True)
    acclimate.add_argument("--bag-salinity", type=float, required=True)
    acclimate.add_argument("--tank-salinity", type=float, required=True)
    acclimate.add_argument("--minutes", type=int, default=0)
    acclimate.add_argument("--on")
    acclimate.add_argument("--notes", default="")
    acclimation = tr_sub.add_parser("acclimation")
    acclimation.add_argument("shipment")
    complete = tr_sub.add_parser("complete")
    complete.add_argument("shipment")
    complete.add_argument("--on")
    complete.add_argument("--quarantine-days", type=int)
    cancel = tr_sub.add_parser("cancel")
    cancel.add_argument("shipment")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    report = tr_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "biosecurity":
        if args.action == "threat-create":
            return _one(
                biosecurity.create_threat(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    host_scope=args.host_scope,
                    severity=args.severity,
                    fallow_days=args.fallow_days,
                    treatment_notes=args.treatment_notes,
                    notes=args.notes,
                )
            )
        if args.action == "threats":
            return _rows(
                biosecurity.list_threats(store, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("host_scope", "HOSTS"),
                    ("severity", "SEVERITY"),
                    ("fallow_days", "FALLOW_DAYS"),
                    ("live_outbreaks", "LIVE"),
                ],
            )
        if args.action == "outbreak":
            return _one(
                biosecurity.report_outbreak(
                    store,
                    actor,
                    code=args.code,
                    threat_code=args.threat,
                    tank_code=args.tank,
                    detected_on=args.detected_on,
                    source=args.source,
                    severity=args.severity,
                    notes=args.notes,
                )
            )
        if args.action == "outbreaks":
            return _rows(
                biosecurity.list_outbreaks(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    threat_code=args.threat,
                ),
                [
                    ("code", "CODE"),
                    ("threat_code", "THREAT"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("severity", "SEVERITY"),
                    ("detected_on", "DETECTED"),
                    ("restricted", "RESTRICTED"),
                ],
            )
        if args.action == "outbreak-show":
            return _one(biosecurity.get_outbreak(store, args.code))
        if args.action == "outbreak-status":
            return _one(
                biosecurity.set_outbreak_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "observe":
            return _one(
                biosecurity.record_observation(
                    store,
                    actor,
                    args.outbreak,
                    result=args.result,
                    observed_on=args.on,
                    affected_count=args.affected,
                    specimen_code=args.specimen,
                    notes=args.notes,
                )
            )
        if args.action == "observations":
            return _rows(
                biosecurity.list_observations(store, args.outbreak),
                [
                    ("id", "ID"),
                    ("observed_on", "ON"),
                    ("result", "RESULT"),
                    ("affected_count", "AFFECTED"),
                    ("specimen_code", "SPECIMEN"),
                ],
            )
        if args.action == "treat":
            return _one(
                biosecurity.record_treatment(
                    store,
                    actor,
                    args.outbreak,
                    kind=args.kind,
                    product=args.product,
                    dose=args.dose,
                    applied_on=args.on,
                    withdrawal_days=args.withdrawal_days,
                    notes=args.notes,
                )
            )
        if args.action == "treatments":
            return _rows(
                biosecurity.list_treatments(store, args.outbreak),
                [
                    ("id", "ID"),
                    ("applied_on", "ON"),
                    ("kind", "KIND"),
                    ("product", "PRODUCT"),
                    ("withdrawal_until", "WITHDRAWAL_UNTIL"),
                ],
            )
        if args.action == "check-tank":
            return _one(biosecurity.check_tank(store, args.tank))
        if args.action == "fallow-start":
            return _one(
                biosecurity.start_fallow(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    threat_code=args.threat,
                    started_on=args.started_on,
                    required_days=args.required_days,
                    notes=args.notes,
                )
            )
        if args.action == "fallows":
            return _rows(
                biosecurity.list_fallows(
                    store, status=args.status, tank_code=args.tank
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("threat_code", "THREAT"),
                    ("status", "STATUS"),
                    ("started_on", "STARTED"),
                    ("eligible_on", "ELIGIBLE"),
                    ("days_remaining", "DAYS_LEFT"),
                ],
            )
        if args.action == "fallow-complete":
            return _one(
                biosecurity.complete_fallow(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    abandon=args.abandon,
                    reason=args.reason,
                )
            )
        if args.action == "report":
            return _one(biosecurity.biosecurity_report(store, as_of=args.as_of))
        if args.action == "trace":
            return _one(
                exposure.trace_outbreak(
                    store,
                    actor,
                    code=args.code,
                    outbreak_code=args.outbreak,
                    window_days=args.window_days,
                    traced_on=args.traced_on,
                    notes=args.notes,
                )
            )
        if args.action == "traces":
            return _rows(
                exposure.list_traces(
                    store, outbreak_code=args.outbreak, status=args.status
                ),
                [
                    ("code", "CODE"),
                    ("outbreak_code", "OUTBREAK"),
                    ("status", "STATUS"),
                    ("traced_on", "TRACED"),
                    ("contact_count", "CONTACTS"),
                    ("high_risk_contacts", "HIGH"),
                    ("open_contacts", "OPEN"),
                ],
            )
        if args.action == "trace-show":
            return _one(exposure.get_trace(store, args.code))
        if args.action == "contacts":
            return _rows(
                exposure.list_contacts(
                    store, args.trace, status=args.status, risk=args.risk
                ),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("exposure_kind", "KIND"),
                    ("risk", "RISK"),
                    ("recommendation", "ACTION"),
                    ("status", "STATUS"),
                    ("current_tank_code", "TANK"),
                    ("watch_until", "WATCH_UNTIL"),
                ],
            )
        if args.action == "contact-status":
            return _one(
                exposure.set_contact_status(
                    store,
                    actor,
                    args.trace,
                    args.specimen,
                    args.status,
                    on=args.on,
                    reason=args.reason,
                    outbreak_code=args.outbreak_code,
                )
            )
        if args.action == "trace-due":
            return _rows(
                exposure.due_contacts(store, as_of=args.as_of),
                [
                    ("trace_code", "TRACE"),
                    ("specimen_code", "SPECIMEN"),
                    ("risk", "RISK"),
                    ("status", "STATUS"),
                    ("watch_until", "WATCH_UNTIL"),
                    ("due_reasons", "DUE"),
                ],
            )
        if args.action == "trace-report":
            return _one(exposure.exposure_report(store, as_of=args.as_of))
    if command == "transport":
        if args.action == "container-create":
            return _one(
                transport.create_container(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    volume_litres=args.volume_litres,
                    max_animals=args.max_animals,
                    oxygen_system=args.oxygen_system,
                    insulated=args.insulated,
                    notes=args.notes,
                )
            )
        if args.action == "containers":
            return _rows(
                transport.list_containers(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("volume_litres", "LITRES"),
                    ("max_animals", "MAX"),
                    ("status", "STATUS"),
                    ("live_animals", "CARRYING"),
                ],
            )
        if args.action == "container-status":
            return _one(
                transport.set_container_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "plan":
            return _one(
                transport.plan_shipment(
                    store,
                    actor,
                    code=args.code,
                    direction=args.direction,
                    purpose=args.purpose,
                    institution_code=args.institution,
                    departs_on=args.departs_on,
                    expected_arrival_on=args.expected_arrival_on,
                    permit_code=args.permit,
                    deaccession_code=args.deaccession,
                    destination_tank_code=args.destination_tank,
                    carrier=args.carrier,
                    transport_cost=args.transport_cost,
                    notes=args.notes,
                )
            )
        if args.action == "shipments":
            return _rows(
                transport.list_shipments(
                    store,
                    status=args.status,
                    direction=args.direction,
                    institution_code=args.institution,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("direction", "DIRECTION"),
                    ("purpose", "PURPOSE"),
                    ("institution_code", "INSTITUTION"),
                    ("status", "STATUS"),
                    ("departs_on", "DEPARTS"),
                    ("expected_arrival_on", "EXPECTED"),
                    ("animal_count", "ANIMALS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(transport.get_shipment(store, args.code, as_of=args.as_of))
        if args.action == "add":
            return _one(
                transport.add_animal(store, actor, args.shipment, args.specimen)
            )
        if args.action == "remove":
            return _one(
                transport.remove_animal(store, actor, args.shipment, args.specimen)
            )
        if args.action == "pack":
            return _one(
                transport.pack_animal(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    container_code=args.container,
                    temperature_c=args.temperature,
                    ph=args.ph,
                    salinity_ppt=args.salinity,
                    ammonia_mg_l=args.ammonia,
                    dissolved_oxygen_mg_l=args.oxygen,
                    packed_on=args.on,
                )
            )
        if args.action == "packed":
            return _one(transport.mark_packed(store, actor, args.shipment))
        if args.action == "depart":
            return _one(transport.depart(store, actor, args.shipment, on=args.on))
        if args.action == "checkpoint":
            return _one(
                transport.record_checkpoint(
                    store,
                    actor,
                    args.shipment,
                    location=args.location,
                    temperature_c=args.temperature,
                    oxygen_ok=not args.oxygen_failed,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "checkpoints":
            return _rows(
                transport.list_checkpoints(store, args.shipment),
                [
                    ("id", "ID"),
                    ("recorded_on", "ON"),
                    ("location", "LOCATION"),
                    ("temperature_c", "TEMP_C"),
                    ("excursion", "EXCURSION"),
                ],
            )
        if args.action == "arrive":
            return _one(transport.arrive(store, actor, args.shipment, on=args.on))
        if args.action == "condition":
            return _one(
                transport.record_arrival_condition(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    condition=args.condition,
                    notes=args.notes,
                )
            )
        if args.action == "acclimate":
            return _one(
                transport.record_acclimation(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    bag_temperature_c=args.bag_temperature,
                    tank_temperature_c=args.tank_temperature,
                    bag_salinity_ppt=args.bag_salinity,
                    tank_salinity_ppt=args.tank_salinity,
                    minutes=args.minutes,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "acclimation":
            return _rows(
                transport.list_acclimation(store, args.shipment),
                [
                    ("id", "ID"),
                    ("recorded_on", "ON"),
                    ("specimen_code", "SPECIMEN"),
                    ("bag_temperature_c", "BAG_C"),
                    ("tank_temperature_c", "TANK_C"),
                    ("within_tolerance", "WITHIN"),
                ],
            )
        if args.action == "complete":
            return _one(
                transport.complete(
                    store,
                    actor,
                    args.shipment,
                    on=args.on,
                    quarantine_days=args.quarantine_days,
                )
            )
        if args.action == "cancel":
            return _one(
                transport.cancel(
                    store, actor, args.shipment, reason=args.reason, on=args.on
                )
            )
        if args.action == "report":
            return _one(transport.transport_report(store, as_of=args.as_of))
    return None
