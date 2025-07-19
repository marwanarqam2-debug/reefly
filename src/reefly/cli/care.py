"""Water chemistry, feeding, medication, equipment and algae commands."""

from __future__ import annotations

import argparse

from reefly import algae, equipment, feeding, health, water
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import lot_exposure as render_lot_exposure
from reefly.store import Store


def register(sub: SubParsers) -> None:
    water_cmd = sub.add_parser("water", help="water chemistry tests and alerts")
    water_sub = water_cmd.add_subparsers(dest="action", required=True)
    record = water_sub.add_parser("record")
    record.add_argument("tank")
    record.add_argument("--tested-on")
    record.add_argument("--temperature", type=float)
    record.add_argument("--ph", type=float)
    record.add_argument("--ammonia", type=float)
    record.add_argument("--nitrite", type=float)
    record.add_argument("--nitrate", type=float)
    record.add_argument("--salinity", type=float)
    record.add_argument("--alkalinity", type=float)
    record.add_argument("--calcium", type=float)
    record.add_argument("--dissolved-oxygen", type=float)
    record.add_argument("--notes", default="")
    listing = water_sub.add_parser("list")
    listing.add_argument("tank")
    listing.add_argument("--limit", type=int, default=20)
    alerts = water_sub.add_parser("alerts")
    alerts.add_argument("--tank")
    alerts.add_argument("--status")
    alerts.add_argument("--severity")
    ack = water_sub.add_parser("ack")
    ack.add_argument("alert_id", type=int)
    resolve = water_sub.add_parser("resolve")
    resolve.add_argument("alert_id", type=int)
    resolve.add_argument("--resolution", required=True)
    trend = water_sub.add_parser("trend")
    trend.add_argument("tank")
    trend.add_argument("parameter")
    trend.add_argument("--days", type=int, default=30)
    water_sub.add_parser("due")
    assign = water_sub.add_parser("assign")
    assign.add_argument("alert_id", type=int)
    assign.add_argument("--keeper", required=True)
    escalate = water_sub.add_parser("escalate")
    escalate.add_argument("alert_id", type=int)
    escalate.add_argument("--reason", required=True)
    escalate.add_argument("--escalated-on")
    sweep = water_sub.add_parser("escalate-overdue")
    sweep.add_argument("--as-of")
    alert_due = water_sub.add_parser("alert-due")
    alert_due.add_argument("--as-of")
    alert_report = water_sub.add_parser("alert-report")
    alert_report.add_argument("--as-of")

    feed = sub.add_parser("feed", help="feed stock")
    feed_sub = feed.add_subparsers(dest="action", required=True)
    create = feed_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--stock-grams", type=float, default=0)
    create.add_argument("--reorder-grams", type=float, default=0)
    create.add_argument("--expires-on")
    create.add_argument("--supplier", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--lot")
    create.add_argument("--received-on")
    listing = feed_sub.add_parser("list")
    listing.add_argument("--kind")
    restock = feed_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--grams", type=float, required=True)
    restock.add_argument("--expires-on")
    restock.add_argument("--supplier", default="")
    restock.add_argument("--lot")
    restock.add_argument("--received-on")
    feed_sub.add_parser("stock-report")

    plan = sub.add_parser("feeding", help="feeding plans and events")
    plan_sub = plan.add_subparsers(dest="action", required=True)
    create = plan_sub.add_parser("plan")
    create.add_argument("--tank", required=True)
    create.add_argument("--feed", required=True)
    create.add_argument("--ration-grams", type=float, required=True)
    create.add_argument("--interval-days", type=int, default=1)
    create.add_argument("--specimen")
    create.add_argument("--starts-on")
    create.add_argument("--fasting-days", help="comma list, e.g. mon,thu")
    create.add_argument("--notes", default="")
    listing = plan_sub.add_parser("plans")
    listing.add_argument("--tank")
    listing.add_argument("--status")
    status = plan_sub.add_parser("status")
    status.add_argument("plan_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    status.add_argument("--on")
    record = plan_sub.add_parser("record")
    record.add_argument("plan_id", type=int)
    record.add_argument("--grams", type=float)
    record.add_argument("--fed-on")
    record.add_argument("--notes", default="")
    record.add_argument("--override-keeper")
    record.add_argument("--override-reason", default="")
    plan_sub.add_parser("due")
    history = plan_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--limit", type=int, default=50)
    suggest = plan_sub.add_parser("suggest")
    suggest.add_argument("tank")
    escalate = plan_sub.add_parser("escalate-overdue")
    escalate.add_argument("--as-of")
    escalate.add_argument("--threshold-days", type=int, default=3)
    compliance = plan_sub.add_parser("compliance")
    compliance.add_argument("--days", type=int, default=30)
    compliance.add_argument("--as-of")
    lots = plan_sub.add_parser("lots")
    lots.add_argument("--feed")
    lots.add_argument("--status")
    quarantine_lot = plan_sub.add_parser("quarantine-lot")
    quarantine_lot.add_argument("feed")
    quarantine_lot.add_argument("lot")
    quarantine_lot.add_argument("--reason", required=True)
    release_lot = plan_sub.add_parser("release-lot")
    release_lot.add_argument("feed")
    release_lot.add_argument("lot")
    release_lot.add_argument("--on")
    recall = plan_sub.add_parser("recall")
    recall.add_argument("feed")
    recall.add_argument("lot")
    recall.add_argument("--by", required=True)
    recall.add_argument("--reason", required=True)
    recall.add_argument("--on")
    exposure = plan_sub.add_parser("exposure")
    exposure.add_argument("feed")
    exposure.add_argument("lot")

    med = sub.add_parser("medication", help="medication stock")
    med_sub = med.add_subparsers(dest="action", required=True)
    create = med_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--unit", default="ml")
    create.add_argument("--stock", type=float, default=0)
    create.add_argument("--reorder", type=float, default=0)
    create.add_argument("--expires-on")
    create.add_argument("--withdrawal-days", type=int, default=0)
    create.add_argument("--notes", default="")
    med_sub.add_parser("list")
    restock = med_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--amount", type=float, required=True)
    restock.add_argument("--expires-on")

    eq = sub.add_parser("equipment", help="life-support equipment")
    eq_sub = eq.add_subparsers(dest="action", required=True)
    create = eq_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--manufacturer", default="")
    create.add_argument("--model", default="")
    create.add_argument("--installed-on")
    create.add_argument("--maintenance-interval-days", type=int)
    create.add_argument("--critical", action="store_true", default=None)
    create.add_argument("--purchase-cost")
    create.add_argument("--notes", default="")
    listing = eq_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = eq_sub.add_parser("show")
    show.add_argument("code")
    status = eq_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    status.add_argument("--on")
    reading = eq_sub.add_parser("reading")
    reading.add_argument("code")
    reading.add_argument("--kind", required=True)
    reading.add_argument("--value", type=float, required=True)
    reading.add_argument("--expected-min", type=float)
    reading.add_argument("--expected-max", type=float)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = eq_sub.add_parser("readings")
    readings.add_argument("code")
    readings.add_argument("--kind")
    maint = eq_sub.add_parser("maintain")
    maint.add_argument("code")
    maint.add_argument("--kind", required=True)
    maint.add_argument("--done-on")
    maint.add_argument("--cost")
    maint.add_argument("--downtime-hours", type=float, default=0)
    maint.add_argument("--notes", default="")
    maint.add_argument("--no-return", action="store_true")
    history = eq_sub.add_parser("history")
    history.add_argument("code")
    eq_sub.add_parser("due")
    eq_sub.add_parser("risk")
    eq_sub.add_parser("redundancy")
    outages = eq_sub.add_parser("outages")
    outages.add_argument("--as-of")

    alg = sub.add_parser("algae", help="algal bloom and nuisance response")
    alg_sub = alg.add_subparsers(dest="action", required=True)
    detect = alg_sub.add_parser("detect")
    detect.add_argument("--tank", required=True)
    detect.add_argument("--kind", required=True)
    detect.add_argument("--coverage-percent", type=float, required=True)
    detect.add_argument("--detected-on")
    detect.add_argument("--suspected-cause", default="")
    detect.add_argument("--notes", default="")
    listing = alg_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    show = alg_sub.add_parser("show")
    show.add_argument("outbreak_id", type=int)
    act = alg_sub.add_parser("action-plan")
    act.add_argument("outbreak_id", type=int)
    act.add_argument("--kind", required=True)
    act.add_argument("--planned-on")
    act.add_argument("--chemical", default="")
    act.add_argument("--blackout-days", type=int)
    act.add_argument("--approver")
    act.add_argument("--notes", default="")
    acts = alg_sub.add_parser("actions")
    acts.add_argument("outbreak_id", type=int)
    done = alg_sub.add_parser("action-done")
    done.add_argument("action_id", type=int)
    done.add_argument("--on")
    done.add_argument("--notes", default="")
    skip = alg_sub.add_parser("action-skip")
    skip.add_argument("action_id", type=int)
    skip.add_argument("--reason", required=True)
    reassess = alg_sub.add_parser("reassess")
    reassess.add_argument("outbreak_id", type=int)
    reassess.add_argument("--coverage-percent", type=float, required=True)
    reassess.add_argument("--on")
    reassess.add_argument("--notes", default="")
    resolve = alg_sub.add_parser("resolve")
    resolve.add_argument("outbreak_id", type=int)
    resolve.add_argument("--on")
    resolve.add_argument("--resolution", default="")
    due = alg_sub.add_parser("due")
    due.add_argument("--as-of")
    report = alg_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "water":
        if args.action == "record":
            return _one(
                water.record_test(
                    store,
                    actor,
                    args.tank,
                    tested_on=args.tested_on,
                    notes=args.notes,
                    temperature=args.temperature,
                    ph=args.ph,
                    ammonia=args.ammonia,
                    nitrite=args.nitrite,
                    nitrate=args.nitrate,
                    salinity=args.salinity,
                    alkalinity=args.alkalinity,
                    calcium=args.calcium,
                    dissolved_oxygen=args.dissolved_oxygen,
                )
            )
        if args.action == "list":
            return _rows(
                water.list_tests(store, args.tank, limit=args.limit),
                [
                    ("id", "ID"),
                    ("tested_at", "TESTED"),
                    ("tester", "TESTER"),
                    ("temperature_c", "TEMP_C"),
                    ("ph", "PH"),
                    ("ammonia_mg_l", "NH3"),
                    ("nitrite_mg_l", "NO2"),
                    ("nitrate_mg_l", "NO3"),
                    ("salinity_ppt", "SAL_PPT"),
                ],
            )
        if args.action == "alerts":
            return _rows(
                water.list_alerts(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    severity=args.severity,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("parameter", "PARAM"),
                    ("value", "VALUE"),
                    ("severity", "SEVERITY"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("assigned_keeper_code", "ASSIGNEE"),
                    ("escalation_level", "ESC"),
                    ("ack_due_on", "ACK_DUE"),
                    ("resolve_due_on", "RESOLVE_DUE"),
                    ("message", "MESSAGE"),
                ],
            )
        if args.action == "assign":
            return _one(
                water.assign_alert(store, actor, args.alert_id, keeper_code=args.keeper)
            )
        if args.action == "escalate":
            return _one(
                water.escalate_alert(
                    store,
                    actor,
                    args.alert_id,
                    reason=args.reason,
                    escalated_on=args.escalated_on,
                )
            )
        if args.action == "escalate-overdue":
            return _rows(
                water.escalate_overdue(store, actor, as_of=args.as_of),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("parameter", "PARAM"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("escalation_level", "ESC"),
                    ("sla_breach", "BREACH"),
                    ("days_overdue", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "alert-due":
            return _rows(
                water.due_alerts(store, as_of=args.as_of),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("parameter", "PARAM"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("assigned_keeper_code", "ASSIGNEE"),
                    ("escalation_level", "ESC"),
                    ("ack_due_on", "ACK_DUE"),
                    ("resolve_due_on", "RESOLVE_DUE"),
                    ("days_overdue", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "alert-report":
            return _one(water.alert_report(store, as_of=args.as_of))
        if args.action == "ack":
            return _one(water.acknowledge_alert(store, actor, args.alert_id))
        if args.action == "resolve":
            return _one(
                water.resolve_alert(
                    store, actor, args.alert_id, resolution=args.resolution
                )
            )
        if args.action == "trend":
            return _one(water.trend(store, args.tank, args.parameter, days=args.days))
        if args.action == "due":
            return _rows(
                water.due_tests(store),
                [
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("last_tested_on", "LAST_TEST"),
                    ("days_since_test", "DAYS_SINCE"),
                    ("interval_days", "INTERVAL_D"),
                ],
            )
    if command == "feed":
        if args.action == "create":
            return _one(
                feeding.create_feed(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    stock_grams=args.stock_grams,
                    reorder_grams=args.reorder_grams,
                    expires_on=args.expires_on,
                    supplier=args.supplier,
                    notes=args.notes,
                    lot_code=args.lot,
                    received_on=args.received_on,
                )
            )
        if args.action == "list":
            return _rows(
                feeding.list_feeds(store, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("stock_grams", "STOCK_G"),
                    ("reorder_grams", "REORDER_G"),
                    ("expires_on", "EXPIRES"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "restock":
            return _one(
                feeding.restock_feed(
                    store,
                    actor,
                    args.code,
                    grams=args.grams,
                    expires_on=args.expires_on,
                    supplier=args.supplier,
                    lot_code=args.lot,
                    received_on=args.received_on,
                )
            )
        if args.action == "stock-report":
            return _one(feeding.stock_report(store))
    if command == "feeding":
        if args.action == "plan":
            return _one(
                feeding.create_plan(
                    store,
                    actor,
                    tank_code=args.tank,
                    feed_code=args.feed,
                    ration_grams=args.ration_grams,
                    interval_days=args.interval_days,
                    specimen_code=args.specimen,
                    starts_on=args.starts_on,
                    fasting_weekdays=args.fasting_days,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                feeding.list_plans(store, tank_code=args.tank, status=args.status),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("specimen_code", "SPECIMEN"),
                    ("feed_code", "FEED"),
                    ("ration_grams", "RATION_G"),
                    ("interval_days", "EVERY_D"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "status":
            return _one(
                feeding.set_plan_status(
                    store, actor, args.plan_id, args.new_status, reason=args.reason
                )
            )
        if args.action == "record":
            return _one(
                feeding.record_feeding(
                    store,
                    actor,
                    args.plan_id,
                    grams=args.grams,
                    fed_on=args.fed_on,
                    notes=args.notes,
                    override_by=args.override_keeper,
                    override_reason=args.override_reason,
                )
            )
        if args.action == "due":
            return _rows(
                feeding.due_plans(store),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("feed_code", "FEED"),
                    ("ration_grams", "RATION_G"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("stock_covers_ration", "STOCK_OK"),
                ],
            )
        if args.action == "history":
            return _rows(
                feeding.feeding_history(store, tank_code=args.tank, limit=args.limit),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("feed_code", "FEED"),
                    ("grams", "GRAMS"),
                    ("fed_on", "FED_ON"),
                    ("fed_by", "BY"),
                    ("deviation_percent", "DEV_%"),
                ],
            )
        if args.action == "suggest":
            return _one(feeding.suggested_ration_grams(store, args.tank))
        if args.action == "escalate-overdue":
            return _rows(
                feeding.escalate_overdue(
                    store,
                    actor,
                    as_of=args.as_of,
                    threshold_days=args.threshold_days,
                ),
                [
                    ("id", "PLAN"),
                    ("tank_code", "TANK"),
                    ("feed_code", "FEED"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("task_id", "TASK"),
                ],
            )
        if args.action == "compliance":
            return _one(
                feeding.compliance_report(store, days=args.days, as_of=args.as_of)
            )
        if args.action == "lots":
            return _rows(
                feeding.list_lots(store, feed_code=args.feed, status=args.status),
                [
                    ("feed_code", "FEED"),
                    ("lot_code", "LOT"),
                    ("status", "STATUS"),
                    ("received_on", "RECEIVED"),
                    ("expires_on", "EXPIRES"),
                    ("remaining_grams", "REMAINING_G"),
                    ("quantity_grams", "QUANTITY_G"),
                    ("usable", "USABLE"),
                    ("supplier", "SUPPLIER"),
                ],
            )
        if args.action == "quarantine-lot":
            return _one(
                feeding.quarantine_lot(
                    store, actor, args.feed, args.lot, reason=args.reason
                )
            )
        if args.action == "release-lot":
            return _one(
                feeding.release_lot(store, actor, args.feed, args.lot, on=args.on)
            )
        if args.action == "recall":
            report = feeding.recall_lot(
                store,
                actor,
                args.feed,
                args.lot,
                by_keeper=args.by,
                reason=args.reason,
                on=args.on,
            )
            return report, render_lot_exposure(report)
        if args.action == "exposure":
            report = feeding.lot_exposure(store, args.feed, args.lot)
            return report, render_lot_exposure(report)
    if command == "medication":
        if args.action == "create":
            return _one(
                health.create_medication(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    unit=args.unit,
                    stock_amount=args.stock,
                    reorder_amount=args.reorder,
                    expires_on=args.expires_on,
                    withdrawal_days=args.withdrawal_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                health.list_medications(store),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("unit", "UNIT"),
                    ("stock_amount", "STOCK"),
                    ("expires_on", "EXPIRES"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "restock":
            return _one(
                health.restock_medication(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    expires_on=args.expires_on,
                )
            )
    if command == "equipment":
        if args.action == "create":
            return _one(
                equipment.create_equipment(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    manufacturer=args.manufacturer,
                    model=args.model,
                    installed_on=args.installed_on,
                    maintenance_interval_days=args.maintenance_interval_days,
                    critical=args.critical,
                    purchase_cost=args.purchase_cost,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                equipment.list_equipment(
                    store, tank_code=args.tank, status=args.status, kind=args.kind
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("critical", "CRITICAL"),
                    ("next_maintenance_on", "MAINT_DUE"),
                ],
            )
        if args.action == "show":
            return _one(equipment.equipment_summary(store, args.code))
        if args.action == "status":
            return _one(
                equipment.set_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "reading":
            return _one(
                equipment.record_reading(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    value=args.value,
                    expected_min=args.expected_min,
                    expected_max=args.expected_max,
                    read_on=args.read_on,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                equipment.list_readings(store, args.code, kind=args.kind),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("value", "VALUE"),
                    ("expected_min", "MIN"),
                    ("expected_max", "MAX"),
                    ("in_band", "IN_BAND"),
                    ("read_on", "READ_ON"),
                ],
            )
        if args.action == "maintain":
            return _one(
                equipment.record_maintenance(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    done_on=args.done_on,
                    cost=args.cost,
                    downtime_hours=args.downtime_hours,
                    notes=args.notes,
                    return_to_service=not args.no_return,
                )
            )
        if args.action == "history":
            return _rows(
                equipment.maintenance_history(store, args.code),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("done_on", "DONE"),
                    ("done_by", "BY"),
                    ("cost", "COST"),
                    ("downtime_hours", "DOWNTIME_H"),
                ],
            )
        if args.action == "due":
            return _rows(
                equipment.maintenance_due(store),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("critical", "CRITICAL"),
                    ("next_maintenance_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "risk":
            return _one(equipment.tank_risk_report(store))
        if args.action == "redundancy":
            return _one(equipment.redundancy_report(store))
        if args.action == "outages":
            return _one(equipment.outage_report(store, as_of=args.as_of))

    if command == "algae":
        if args.action == "detect":
            return _one(
                algae.detect_outbreak(
                    store,
                    actor,
                    tank_code=args.tank,
                    kind=args.kind,
                    coverage_percent=args.coverage_percent,
                    detected_on=args.detected_on,
                    suspected_cause=args.suspected_cause,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                algae.list_outbreaks(
                    store,
                    tank_code=args.tank,
                    kind=args.kind,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("current_coverage_percent", "COVERAGE_PCT"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("escalated", "ESCALATED"),
                ],
            )
        if args.action == "show":
            return _one(algae.get_outbreak(store, args.outbreak_id))
        if args.action == "action-plan":
            return _one(
                algae.plan_action(
                    store,
                    actor,
                    args.outbreak_id,
                    kind=args.kind,
                    planned_on=args.planned_on,
                    chemical=args.chemical,
                    blackout_days=args.blackout_days,
                    approver=args.approver,
                    notes=args.notes,
                )
            )
        if args.action == "actions":
            return _rows(
                algae.list_actions(store, args.outbreak_id),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("planned_on", "PLANNED"),
                    ("done_on", "DONE"),
                ],
            )
        if args.action == "action-done":
            return _one(
                algae.complete_action(
                    store,
                    actor,
                    args.action_id,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "action-skip":
            return _one(
                algae.skip_action(store, actor, args.action_id, reason=args.reason)
            )
        if args.action == "reassess":
            return _one(
                algae.reassess(
                    store,
                    actor,
                    args.outbreak_id,
                    coverage_percent=args.coverage_percent,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "resolve":
            return _one(
                algae.resolve_outbreak(
                    store,
                    actor,
                    args.outbreak_id,
                    on=args.on,
                    resolution=args.resolution,
                )
            )
        if args.action == "due":
            return _one(algae.algae_due(store, as_of=args.as_of))
        if args.action == "report":
            return _one(algae.algae_report(store, as_of=args.as_of))
    return None
