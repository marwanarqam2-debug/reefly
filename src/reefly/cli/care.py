"""Water chemistry, feeding, medication and equipment commands."""

from __future__ import annotations

import argparse

from reefly import (
    acclimation,
    equipment,
    feeding,
    growth,
    health,
    identification,
    preventive,
    water,
)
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

    hl = sub.add_parser("health-check", help="animal health and treatment")
    hl_sub = hl.add_subparsers(dest="action", required=True)
    check = hl_sub.add_parser("record")
    check.add_argument("specimen")
    check.add_argument("--condition", required=True)
    check.add_argument("--kind", default="routine")
    check.add_argument("--checked-on")
    check.add_argument("--weight-kg", type=float)
    check.add_argument("--length-cm", type=float)
    check.add_argument("--findings", default="")
    check.add_argument("--next-check-days", type=int)
    listing = hl_sub.add_parser("list")
    listing.add_argument("specimen")
    hl_sub.add_parser("due")
    summary = hl_sub.add_parser("summary")
    summary.add_argument("specimen")
    prescribe = hl_sub.add_parser("prescribe")
    prescribe.add_argument("--specimen", required=True)
    prescribe.add_argument("--medication", required=True)
    prescribe.add_argument("--dose-basis", required=True)
    prescribe.add_argument("--dose-rate", type=float, required=True)
    prescribe.add_argument("--interval-days", type=int, default=1)
    prescribe.add_argument("--total-doses", type=int, default=1)
    prescribe.add_argument("--starts-on")
    prescribe.add_argument("--diagnosis", default="")
    prescribe.add_argument("--notes", default="")
    courses = hl_sub.add_parser("courses")
    courses.add_argument("--specimen")
    courses.add_argument("--status")
    administer = hl_sub.add_parser("administer")
    administer.add_argument("course_id", type=int)
    administer.add_argument("--given-on")
    administer.add_argument("--notes", default="")
    stop = hl_sub.add_parser("stop")
    stop.add_argument("course_id", type=int)
    stop.add_argument("--reason", required=True)
    hl_sub.add_parser("doses-due")
    protocol_create = hl_sub.add_parser("protocol-create")
    protocol_create.add_argument("code")
    protocol_create.add_argument("--name", required=True)
    protocol_create.add_argument("--kind", required=True)
    protocol_create.add_argument("--interval-days", type=int, required=True)
    protocol_create.add_argument("--species")
    protocol_create.add_argument("--grace-days", type=int, default=14)
    protocol_create.add_argument("--initial-offset-days", type=int, default=30)
    protocol_create.add_argument("--priority", default="routine")
    protocol_create.add_argument("--requires-vet", action="store_true")
    protocol_create.add_argument("--notes", default="")
    protocols = hl_sub.add_parser("protocols")
    protocols.add_argument("--species")
    protocols.add_argument("--status")
    protocols.add_argument("--kind")
    protocol_status = hl_sub.add_parser("protocol-status")
    protocol_status.add_argument("code")
    protocol_status.add_argument("status")
    protocol_status.add_argument("--reason", default="")
    generate = hl_sub.add_parser("preventive-generate")
    generate.add_argument("--horizon-days", type=int, default=30)
    generate.add_argument("--protocol")
    generate.add_argument("--on")
    preventive_due = hl_sub.add_parser("preventive-due")
    preventive_due.add_argument("--as-of")
    preventive_due.add_argument("--within-days", type=int, default=0)
    preventive_due.add_argument("--protocol")
    preventive_due.add_argument("--specimen")
    preventive_complete = hl_sub.add_parser("preventive-complete")
    preventive_complete.add_argument("task_id", type=int)
    preventive_complete.add_argument("--on")
    preventive_complete.add_argument("--condition")
    preventive_complete.add_argument("--weight-kg", type=float)
    preventive_complete.add_argument("--findings", default="")
    preventive_complete.add_argument("--outcome", default="")
    preventive_defer = hl_sub.add_parser("preventive-defer")
    preventive_defer.add_argument("task_id", type=int)
    preventive_defer.add_argument("--until", required=True)
    preventive_defer.add_argument("--reason", required=True)
    preventive_skip = hl_sub.add_parser("preventive-skip")
    preventive_skip.add_argument("task_id", type=int)
    preventive_skip.add_argument("--reason", required=True)
    preventive_skip.add_argument("--on")
    schedule = hl_sub.add_parser("preventive-schedule")
    schedule.add_argument("specimen")
    calendar = hl_sub.add_parser("preventive-calendar")
    calendar.add_argument("--from-on")
    calendar.add_argument("--days", type=int, default=30)
    preventive_report = hl_sub.add_parser("preventive-report")
    preventive_report.add_argument("--as-of")
    acc_plan = hl_sub.add_parser("acclimation-plan")
    acc_plan.add_argument("--specimen", required=True)
    acc_plan.add_argument("--tank", required=True)
    acc_plan.add_argument("--source-salinity", type=float, required=True)
    acc_plan.add_argument("--source-temperature", type=float, required=True)
    acc_plan.add_argument("--source-ph", type=float, required=True)
    acc_plan.add_argument("--container-litres", type=float, required=True)
    acc_plan.add_argument("--sensitivity", default="standard")
    acc_plan.add_argument("--exchange-multiple", type=float, default=3.0)
    acc_plan.add_argument("--target-salinity", type=float)
    acc_plan.add_argument("--target-temperature", type=float)
    acc_plan.add_argument("--target-ph", type=float)
    acc_plan.add_argument("--planned-on")
    acc_plan.add_argument("--notes", default="")
    acc_list = hl_sub.add_parser("acclimation-list")
    acc_list.add_argument("--status")
    acc_list.add_argument("--specimen")
    acc_list.add_argument("--tank")
    acc_show = hl_sub.add_parser("acclimation-show")
    acc_show.add_argument("session_id", type=int)
    acc_start = hl_sub.add_parser("acclimation-start")
    acc_start.add_argument("session_id", type=int)
    acc_start.add_argument("--on")
    acc_reading = hl_sub.add_parser("acclimation-reading")
    acc_reading.add_argument("session_id", type=int)
    acc_reading.add_argument("--elapsed-minutes", type=int, required=True)
    acc_reading.add_argument("--salinity", type=float)
    acc_reading.add_argument("--temperature", type=float)
    acc_reading.add_argument("--ph", type=float)
    acc_reading.add_argument("--notes", default="")
    acc_readings = hl_sub.add_parser("acclimation-readings")
    acc_readings.add_argument("session_id", type=int)
    acc_extend = hl_sub.add_parser("acclimation-extend")
    acc_extend.add_argument("session_id", type=int)
    acc_extend.add_argument("--extra-minutes", type=int, required=True)
    acc_extend.add_argument("--reason", required=True)
    acc_complete = hl_sub.add_parser("acclimation-complete")
    acc_complete.add_argument("session_id", type=int)
    acc_complete.add_argument("--elapsed-minutes", type=int, required=True)
    acc_complete.add_argument("--final-salinity", type=float, required=True)
    acc_complete.add_argument("--final-temperature", type=float, required=True)
    acc_complete.add_argument("--final-ph", type=float, required=True)
    acc_complete.add_argument("--on")
    acc_complete.add_argument("--outcome", default="")
    acc_abort = hl_sub.add_parser("acclimation-abort")
    acc_abort.add_argument("session_id", type=int)
    acc_abort.add_argument("--reason", required=True)
    hl_sub.add_parser("acclimation-report")
    gr_profile = hl_sub.add_parser("growth-profile-create")
    gr_profile.add_argument("--species", required=True)
    gr_profile.add_argument("--linf-cm", type=float, required=True)
    gr_profile.add_argument("--k-per-year", type=float, required=True)
    gr_profile.add_argument("--t0-years", type=float, default=0.0)
    gr_profile.add_argument("--lw-a", type=float, required=True)
    gr_profile.add_argument("--lw-b", type=float, required=True)
    gr_profile.add_argument("--source", default="")
    gr_profile.add_argument("--replace", action="store_true")
    gr_profiles = hl_sub.add_parser("growth-profiles")
    gr_profiles.add_argument("--species")
    gr_profiles.add_argument("--status")
    gr_retire = hl_sub.add_parser("growth-profile-retire")
    gr_retire.add_argument("profile_id", type=int)
    gr_age = hl_sub.add_parser("growth-age-basis")
    gr_age.add_argument("specimen")
    gr_age.add_argument("--hatch-on", required=True)
    gr_age.add_argument("--basis", default="known")
    gr_age.add_argument("--reason", default="")
    gr_measure = hl_sub.add_parser("growth-measure")
    gr_measure.add_argument("--specimen", required=True)
    gr_measure.add_argument("--length-cm", type=float)
    gr_measure.add_argument("--weight-kg", type=float)
    gr_measure.add_argument("--measured-on")
    gr_measure.add_argument("--method", default="tape")
    gr_measure.add_argument("--notes", default="")
    hl_sub.add_parser("growth-sync")
    gr_show = hl_sub.add_parser("growth-show")
    gr_show.add_argument("specimen")
    gr_due = hl_sub.add_parser("growth-due")
    gr_due.add_argument("--as-of")
    gr_report = hl_sub.add_parser("growth-report")
    gr_report.add_argument("--as-of")
    mk_apply = hl_sub.add_parser("mark-apply")
    mk_apply.add_argument("--specimen", required=True)
    mk_apply.add_argument("--kind", required=True)
    mk_apply.add_argument("--code", required=True)
    mk_apply.add_argument("--applied-on")
    mk_apply.add_argument("--location", default="")
    mk_apply.add_argument("--notes", default="")
    mk_list = hl_sub.add_parser("mark-list")
    mk_list.add_argument("--specimen")
    mk_list.add_argument("--kind")
    mk_list.add_argument("--status")
    mk_show = hl_sub.add_parser("mark-show")
    mk_show.add_argument("mark_id", type=int)
    mk_lookup = hl_sub.add_parser("mark-lookup")
    mk_lookup.add_argument("code")
    mk_verify = hl_sub.add_parser("mark-verify")
    mk_verify.add_argument("mark_id", type=int)
    mk_verify.add_argument("--read-code", required=True)
    mk_verify.add_argument("--on")
    mk_verify.add_argument("--notes", default="")
    mk_verifications = hl_sub.add_parser("mark-verifications")
    mk_verifications.add_argument("mark_id", type=int)
    mk_lost = hl_sub.add_parser("mark-lost")
    mk_lost.add_argument("mark_id", type=int)
    mk_lost.add_argument("--reason", required=True)
    mk_lost.add_argument("--on")
    mk_remove = hl_sub.add_parser("mark-remove")
    mk_remove.add_argument("mark_id", type=int)
    mk_remove.add_argument("--reason", required=True)
    mk_remove.add_argument("--on")
    mk_replace = hl_sub.add_parser("mark-replace")
    mk_replace.add_argument("mark_id", type=int)
    mk_replace.add_argument("--new-code", required=True)
    mk_replace.add_argument("--reason", required=True)
    mk_replace.add_argument("--on")
    mk_replace.add_argument("--location", default="")
    mk_due = hl_sub.add_parser("mark-due")
    mk_due.add_argument("--as-of")
    mk_report = hl_sub.add_parser("mark-report")
    mk_report.add_argument("--as-of")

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
    if command == "health-check":
        if args.action == "record":
            return _one(
                health.record_check(
                    store,
                    actor,
                    args.specimen,
                    condition=args.condition,
                    kind=args.kind,
                    checked_on=args.checked_on,
                    weight_kg=args.weight_kg,
                    length_cm=args.length_cm,
                    findings=args.findings,
                    next_check_days=args.next_check_days,
                )
            )
        if args.action == "list":
            return _rows(
                health.list_checks(store, args.specimen),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("condition", "CONDITION"),
                    ("checked_on", "CHECKED"),
                    ("weight_kg", "KG"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "due":
            return _rows(
                health.checks_due(store),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("last_condition", "LAST"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("never_checked", "NEVER"),
                ],
            )
        if args.action == "summary":
            return _one(health.specimen_health_summary(store, args.specimen))
        if args.action == "prescribe":
            return _one(
                health.prescribe(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    medication_code=args.medication,
                    dose_basis=args.dose_basis,
                    dose_rate=args.dose_rate,
                    interval_days=args.interval_days,
                    total_doses=args.total_doses,
                    starts_on=args.starts_on,
                    diagnosis=args.diagnosis,
                    notes=args.notes,
                )
            )
        if args.action == "courses":
            return _rows(
                health.list_courses(
                    store, specimen_code=args.specimen, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("medication_code", "MED"),
                    ("dose_amount", "DOSE"),
                    ("doses_given", "GIVEN"),
                    ("total_doses", "TOTAL"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "administer":
            return _one(
                health.administer(
                    store,
                    actor,
                    args.course_id,
                    given_on=args.given_on,
                    notes=args.notes,
                )
            )
        if args.action == "stop":
            return _one(
                health.stop_course(store, actor, args.course_id, reason=args.reason)
            )
        if args.action == "protocol-create":
            return _one(
                preventive.create_protocol(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    interval_days=args.interval_days,
                    species_code=args.species,
                    grace_days=args.grace_days,
                    initial_offset_days=args.initial_offset_days,
                    priority=args.priority,
                    requires_vet=args.requires_vet,
                    notes=args.notes,
                )
            )
        if args.action == "protocols":
            return _rows(
                preventive.list_protocols(
                    store,
                    species_code=args.species,
                    status=args.status,
                    kind=args.kind,
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("kind", "KIND"),
                    ("interval_days", "EVERY_D"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("open_tasks", "OPEN"),
                ],
            )
        if args.action == "protocol-status":
            return _one(
                preventive.set_protocol_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "preventive-generate":
            return _one(
                preventive.generate_tasks(
                    store,
                    actor,
                    horizon_days=args.horizon_days,
                    on=args.on,
                    protocol_code=args.protocol,
                )
            )
        if args.action == "preventive-due":
            return _rows(
                preventive.due_tasks(
                    store,
                    as_of=args.as_of,
                    within_days=args.within_days,
                    protocol_code=args.protocol,
                    specimen_code=args.specimen,
                ),
                [
                    ("id", "ID"),
                    ("protocol_code", "PROTOCOL"),
                    ("specimen_code", "SPECIMEN"),
                    ("effective_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("escalation", "LEVEL"),
                ],
            )
        if args.action == "preventive-complete":
            return _one(
                preventive.complete_task(
                    store,
                    actor,
                    args.task_id,
                    on=args.on,
                    condition=args.condition,
                    weight_kg=args.weight_kg,
                    findings=args.findings,
                    outcome=args.outcome,
                )
            )
        if args.action == "preventive-defer":
            return _one(
                preventive.defer_task(
                    store,
                    actor,
                    args.task_id,
                    until=args.until,
                    reason=args.reason,
                )
            )
        if args.action == "preventive-skip":
            return _one(
                preventive.skip_task(
                    store,
                    actor,
                    args.task_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "preventive-schedule":
            return _one(preventive.specimen_schedule(store, args.specimen))
        if args.action == "preventive-calendar":
            return _rows(
                preventive.calendar(store, from_on=args.from_on, days=args.days),
                [
                    ("effective_due_on", "DUE"),
                    ("protocol_code", "PROTOCOL"),
                    ("specimen_code", "SPECIMEN"),
                    ("tank_code", "TANK"),
                    ("priority", "PRIORITY"),
                ],
            )
        if args.action == "preventive-report":
            return _one(preventive.preventive_report(store, as_of=args.as_of))
        if args.action == "acclimation-plan":
            return _one(
                acclimation.plan_session(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                    source_salinity=args.source_salinity,
                    source_temperature=args.source_temperature,
                    source_ph=args.source_ph,
                    container_litres=args.container_litres,
                    sensitivity=args.sensitivity,
                    exchange_multiple=args.exchange_multiple,
                    target_salinity=args.target_salinity,
                    target_temperature=args.target_temperature,
                    target_ph=args.target_ph,
                    planned_on=args.planned_on,
                    notes=args.notes,
                )
            )
        if args.action == "acclimation-list":
            return _rows(
                acclimation.list_sessions(
                    store,
                    status=args.status,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("tank_code", "TANK"),
                    ("sensitivity", "SENSITIVITY"),
                    ("status", "STATUS"),
                    ("planned_minutes", "PLANNED_MIN"),
                    ("drip_ml_per_min", "DRIP_ML_MIN"),
                    ("driving_parameter", "DRIVER"),
                ],
            )
        if args.action == "acclimation-show":
            return _one(acclimation.get_session(store, args.session_id))
        if args.action == "acclimation-start":
            return _one(
                acclimation.start_session(store, actor, args.session_id, on=args.on)
            )
        if args.action == "acclimation-reading":
            return _one(
                acclimation.record_reading(
                    store,
                    actor,
                    args.session_id,
                    elapsed_minutes=args.elapsed_minutes,
                    salinity=args.salinity,
                    temperature=args.temperature,
                    ph=args.ph,
                    notes=args.notes,
                )
            )
        if args.action == "acclimation-readings":
            return _rows(
                acclimation.list_readings(store, args.session_id),
                [
                    ("elapsed_minutes", "ELAPSED_MIN"),
                    ("salinity_ppt", "SAL_PPT"),
                    ("temperature_c", "TEMP_C"),
                    ("ph", "PH"),
                    ("flagged", "FLAGGED"),
                    ("flag_reason", "FLAG"),
                ],
            )
        if args.action == "acclimation-extend":
            return _one(
                acclimation.extend_session(
                    store,
                    actor,
                    args.session_id,
                    extra_minutes=args.extra_minutes,
                    reason=args.reason,
                )
            )
        if args.action == "acclimation-complete":
            return _one(
                acclimation.complete_session(
                    store,
                    actor,
                    args.session_id,
                    elapsed_minutes=args.elapsed_minutes,
                    final_salinity=args.final_salinity,
                    final_temperature=args.final_temperature,
                    final_ph=args.final_ph,
                    on=args.on,
                    outcome=args.outcome,
                )
            )
        if args.action == "acclimation-abort":
            return _one(
                acclimation.abort_session(
                    store, actor, args.session_id, reason=args.reason
                )
            )
        if args.action == "acclimation-report":
            return _one(acclimation.acclimation_report(store))
        if args.action == "growth-profile-create":
            return _one(
                growth.create_profile(
                    store,
                    actor,
                    species_code=args.species,
                    linf_cm=args.linf_cm,
                    k_per_year=args.k_per_year,
                    t0_years=args.t0_years,
                    lw_a=args.lw_a,
                    lw_b=args.lw_b,
                    source=args.source,
                    replace=args.replace,
                )
            )
        if args.action == "growth-profiles":
            return _rows(
                growth.list_profiles(
                    store, species_code=args.species, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("species_code", "SPECIES"),
                    ("linf_cm", "LINF_CM"),
                    ("k_per_year", "K"),
                    ("lw_a", "LW_A"),
                    ("lw_b", "LW_B"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "growth-profile-retire":
            return _one(growth.retire_profile(store, actor, args.profile_id))
        if args.action == "growth-age-basis":
            return _one(
                growth.set_age_basis(
                    store,
                    actor,
                    args.specimen,
                    hatch_on=args.hatch_on,
                    basis=args.basis,
                    reason=args.reason,
                )
            )
        if args.action == "growth-measure":
            return _one(
                growth.record_measurement(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    length_cm=args.length_cm,
                    weight_kg=args.weight_kg,
                    measured_on=args.measured_on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "growth-sync":
            return _one(growth.sync_health_checks(store, actor))
        if args.action == "growth-show":
            return _one(growth.specimen_growth(store, args.specimen))
        if args.action == "growth-due":
            return _rows(
                growth.growth_due(store, as_of=args.as_of),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("life_stage", "STAGE"),
                    ("last_measured_on", "LAST"),
                    ("interval_days", "INTERVAL_D"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "growth-report":
            return _one(growth.growth_report(store, as_of=args.as_of))
        if args.action == "mark-apply":
            return _one(
                identification.apply_mark(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    kind=args.kind,
                    code=args.code,
                    applied_on=args.applied_on,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "mark-list":
            return _rows(
                identification.list_marks(
                    store,
                    specimen_code=args.specimen,
                    kind=args.kind,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("kind", "KIND"),
                    ("code", "CODE"),
                    ("status", "STATUS"),
                    ("verify_due_on", "VERIFY_DUE"),
                    ("mismatch_open", "MISMATCH"),
                ],
            )
        if args.action == "mark-show":
            return _one(identification.get_mark(store, args.mark_id))
        if args.action == "mark-lookup":
            return _one(identification.lookup_code(store, args.code))
        if args.action == "mark-verify":
            return _one(
                identification.verify_mark(
                    store,
                    actor,
                    args.mark_id,
                    read_code=args.read_code,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "mark-verifications":
            return _rows(
                identification.list_verifications(store, args.mark_id),
                [
                    ("verified_on", "VERIFIED"),
                    ("read_code", "READ_CODE"),
                    ("matched", "MATCHED"),
                    ("verified_by", "BY"),
                ],
            )
        if args.action == "mark-lost":
            return _one(
                identification.mark_lost(
                    store,
                    actor,
                    args.mark_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "mark-remove":
            return _one(
                identification.remove_mark(
                    store,
                    actor,
                    args.mark_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "mark-replace":
            return _one(
                identification.replace_mark(
                    store,
                    actor,
                    args.mark_id,
                    new_code=args.new_code,
                    reason=args.reason,
                    on=args.on,
                    location=args.location,
                )
            )
        if args.action == "mark-due":
            return _one(identification.identification_due(store, as_of=args.as_of))
        if args.action == "mark-report":
            return _one(identification.identification_report(store, as_of=args.as_of))
        if args.action == "doses-due":
            return _rows(
                health.doses_due(store),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("medication_code", "MED"),
                    ("dose_amount", "DOSE"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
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
    return None
