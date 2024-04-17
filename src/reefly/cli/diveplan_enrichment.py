"""Dive-plan and enrichment commands."""

from __future__ import annotations

import argparse

from reefly import (
    diveops,
    enrichment,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    diveplan_cmd = sub.add_parser(
        "diveplan", help="dive operations: team plans, checklists, cylinders"
    )
    diveplan_sub = diveplan_cmd.add_subparsers(dest="action", required=True)
    create = diveplan_sub.add_parser("plan-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--duration-minutes", type=int, default=45)
    create.add_argument("--max-depth-m", type=float, default=6)
    create.add_argument("--notes", default="")
    plans = diveplan_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--status")
    plans.add_argument("--on")
    plans.add_argument("--limit", type=int, default=100)
    show = diveplan_sub.add_parser("plan-show")
    show.add_argument("code")
    team_add = diveplan_sub.add_parser("team-add")
    team_add.add_argument("code")
    team_add.add_argument("--keeper", required=True)
    team_add.add_argument("--role", required=True)
    team_remove = diveplan_sub.add_parser("team-remove")
    team_remove.add_argument("code")
    team_remove.add_argument("--keeper", required=True)
    team_remove.add_argument("--reason", required=True)
    check = diveplan_sub.add_parser("check")
    check.add_argument("code")
    check.add_argument("--item", required=True)
    check.add_argument("--keeper", required=True)
    check.add_argument("--on")
    check.add_argument("--notes", default="")
    cylinder_create = diveplan_sub.add_parser("cylinder-create")
    cylinder_create.add_argument("code")
    cylinder_create.add_argument("--size-litres", type=float, required=True)
    cylinder_create.add_argument("--last-visual-on", required=True)
    cylinder_create.add_argument("--last-hydro-on", required=True)
    cylinder_create.add_argument("--visual-interval-days", type=int, default=365)
    cylinder_create.add_argument("--hydro-interval-days", type=int, default=1825)
    cylinder_create.add_argument("--notes", default="")
    cylinders = diveplan_sub.add_parser("cylinders")
    cylinders.add_argument("--status")
    cylinders.add_argument("--as-of")
    cylinder_status = diveplan_sub.add_parser("cylinder-status")
    cylinder_status.add_argument("code")
    cylinder_status.add_argument("status")
    cylinder_status.add_argument("--reason", required=True)
    inspection = diveplan_sub.add_parser("cylinder-inspection")
    inspection.add_argument("code")
    inspection.add_argument("--kind", required=True)
    inspection.add_argument("--keeper", required=True)
    inspection.add_argument("--on")
    assign = diveplan_sub.add_parser("cylinder-assign")
    assign.add_argument("code")
    assign.add_argument("--cylinder", required=True)
    assign.add_argument("--keeper", required=True)
    assign.add_argument("--start-bar", type=float, required=True)
    end = diveplan_sub.add_parser("cylinder-end")
    end.add_argument("code")
    end.add_argument("--keeper", required=True)
    end.add_argument("--end-bar", type=float, required=True)
    approve = diveplan_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--keeper", required=True)
    approve.add_argument("--on")
    enter = diveplan_sub.add_parser("enter")
    enter.add_argument("code")
    enter.add_argument("--on")
    enter.add_argument("--start-time")
    complete = diveplan_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--duration-minutes", type=int, required=True)
    complete.add_argument("--findings", default="")
    complete.add_argument("--visibility-m", type=float)
    complete.add_argument("--water-temp-c", type=float)
    complete.add_argument("--incident")
    abort = diveplan_sub.add_parser("abort")
    abort.add_argument("code")
    abort.add_argument("--reason", required=True)
    abort.add_argument("--incident")
    cancel = diveplan_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    due = diveplan_sub.add_parser("due")
    due.add_argument("--as-of")
    report = diveplan_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    enrichment_cmd = sub.add_parser(
        "enrichment",
        help="enrichment programme: approvals, rotation plans, item care",
    )
    enrichment_sub = enrichment_cmd.add_subparsers(dest="action", required=True)
    approve = enrichment_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--species", required=True)
    approve.add_argument("--keeper", required=True)
    approve.add_argument("--on")
    approve.add_argument("--conditions", default="")
    approvals = enrichment_sub.add_parser("approvals")
    approvals.add_argument("--item")
    approvals.add_argument("--species")
    approvals.add_argument("--status")
    suspend = enrichment_sub.add_parser("suspend")
    suspend.add_argument("code")
    suspend.add_argument("--species", required=True)
    suspend.add_argument("--reason", required=True)
    create = enrichment_sub.add_parser("plan-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--variety-window-days", type=int, default=7)
    create.add_argument("--min-kinds", type=int, default=3)
    create.add_argument("--min-avg-engagement", type=float, default=2.5)
    create.add_argument("--starts-on")
    create.add_argument("--notes", default="")
    plans = enrichment_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--status")
    plans.add_argument("--as-of")
    show = enrichment_sub.add_parser("plan-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    plan_status = enrichment_sub.add_parser("plan-status")
    plan_status.add_argument("code")
    plan_status.add_argument("status")
    plan_status.add_argument("--reason", required=True)
    plan_status.add_argument("--on")
    schedule = enrichment_sub.add_parser("schedule")
    schedule.add_argument("code")
    schedule.add_argument("--item", required=True)
    schedule.add_argument("--keeper", required=True)
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--notes", default="")
    slots = enrichment_sub.add_parser("slots")
    slots.add_argument("--plan")
    slots.add_argument("--item")
    slots.add_argument("--status")
    slots.add_argument("--limit", type=int, default=100)
    complete = enrichment_sub.add_parser("complete")
    complete.add_argument("slot_id", type=int)
    complete.add_argument("--keeper", required=True)
    complete.add_argument("--engagement", type=int, required=True)
    complete.add_argument("--outcome", default="engaged")
    complete.add_argument("--duration-minutes", type=float, default=30)
    complete.add_argument("--specimen")
    complete.add_argument("--on")
    complete.add_argument("--notes", default="")
    skip = enrichment_sub.add_parser("skip")
    skip.add_argument("slot_id", type=int)
    skip.add_argument("--reason", required=True)
    skip.add_argument("--on")
    care = enrichment_sub.add_parser("care")
    care.add_argument("code")
    care.add_argument("--kind", required=True)
    care.add_argument("--keeper", required=True)
    care.add_argument("--on")
    care.add_argument("--reason", default="")
    states = enrichment_sub.add_parser("item-states")
    states.add_argument("--state")
    states.add_argument("--as-of")
    item_state = enrichment_sub.add_parser("item-state")
    item_state.add_argument("code")
    item_state.add_argument("--as-of")
    due = enrichment_sub.add_parser("due")
    due.add_argument("--as-of")
    report = enrichment_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "diveplan":
        if args.action == "plan-create":
            return _one(
                diveops.create_plan(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    purpose=args.purpose,
                    planned_on=args.on,
                    start_time=args.start_time,
                    planned_duration_minutes=args.duration_minutes,
                    max_depth_m=args.max_depth_m,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                diveops.list_plans(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    planned_on=args.on,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("purpose", "PURPOSE"),
                    ("planned_on", "ON"),
                    ("start_time", "START"),
                    ("status", "STATUS"),
                    ("supervisor", "SUPERVISOR"),
                ],
            )
        if args.action == "plan-show":
            return _one(diveops.get_plan(store, args.code))
        if args.action == "team-add":
            return _one(
                diveops.add_team_member(
                    store, actor, args.code, keeper_code=args.keeper, role=args.role
                )
            )
        if args.action == "team-remove":
            return _one(
                diveops.remove_team_member(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reason=args.reason,
                )
            )
        if args.action == "check":
            return _one(
                diveops.record_check(
                    store,
                    actor,
                    args.code,
                    item=args.item,
                    keeper_code=args.keeper,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "cylinder-create":
            return _one(
                diveops.create_cylinder(
                    store,
                    actor,
                    code=args.code,
                    size_litres=args.size_litres,
                    last_visual_on=args.last_visual_on,
                    last_hydro_on=args.last_hydro_on,
                    visual_interval_days=args.visual_interval_days,
                    hydro_interval_days=args.hydro_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "cylinders":
            return _rows(
                diveops.list_cylinders(store, status=args.status, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("size_litres", "LITRES"),
                    ("status", "STATUS"),
                    ("visual_due_on", "VISUAL_DUE"),
                    ("hydro_due_on", "HYDRO_DUE"),
                    ("inspection_overdue", "OVERDUE"),
                ],
            )
        if args.action == "cylinder-status":
            return _one(
                diveops.set_cylinder_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "cylinder-inspection":
            return _one(
                diveops.record_inspection(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    on=args.on,
                    keeper_code=args.keeper,
                )
            )
        if args.action == "cylinder-assign":
            return _one(
                diveops.assign_cylinder(
                    store,
                    actor,
                    args.code,
                    cylinder_code=args.cylinder,
                    keeper_code=args.keeper,
                    start_bar=args.start_bar,
                )
            )
        if args.action == "cylinder-end":
            return _one(
                diveops.record_end_pressure(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    end_bar=args.end_bar,
                )
            )
        if args.action == "approve":
            return _one(
                diveops.approve_plan(
                    store, actor, args.code, approver_code=args.keeper, on=args.on
                )
            )
        if args.action == "enter":
            return _one(
                diveops.enter_water(
                    store, actor, args.code, on=args.on, start_time=args.start_time
                )
            )
        if args.action == "complete":
            return _one(
                diveops.complete_plan(
                    store,
                    actor,
                    args.code,
                    actual_duration_minutes=args.duration_minutes,
                    findings=args.findings,
                    visibility_m=args.visibility_m,
                    water_temp_c=args.water_temp_c,
                    incident_code=args.incident,
                )
            )
        if args.action == "abort":
            return _one(
                diveops.abort_plan(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    incident_code=args.incident,
                )
            )
        if args.action == "cancel":
            return _one(
                diveops.cancel_plan(store, actor, args.code, reason=args.reason)
            )
        if args.action == "due":
            return _rows(
                diveops.due_diveops(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(diveops.diveops_report(store, as_of=args.as_of, days=args.days))
    if command == "enrichment":
        if args.action == "approve":
            return _one(
                enrichment.approve_item(
                    store,
                    actor,
                    item_code=args.code,
                    species_code=args.species,
                    keeper_code=args.keeper,
                    on=args.on,
                    conditions=args.conditions,
                )
            )
        if args.action == "approvals":
            return _rows(
                enrichment.list_approvals(
                    store,
                    item_code=args.item,
                    species_code=args.species,
                    status=args.status,
                ),
                [
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("approved_by", "APPROVED_BY"),
                ],
            )
        if args.action == "suspend":
            return _one(
                enrichment.suspend_approval(
                    store,
                    actor,
                    item_code=args.code,
                    species_code=args.species,
                    reason=args.reason,
                )
            )
        if args.action == "plan-create":
            return _one(
                enrichment.create_plan(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    variety_window_days=args.variety_window_days,
                    min_kinds=args.min_kinds,
                    min_avg_engagement=args.min_avg_engagement,
                    starts_on=args.starts_on,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                enrichment.list_plans(
                    store, tank_code=args.tank, status=args.status, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("window_kinds", "KINDS"),
                    ("min_kinds", "MIN_KINDS"),
                    ("window_avg_engagement", "ENGAGEMENT"),
                    ("next_slot_on", "NEXT_SLOT"),
                ],
            )
        if args.action == "plan-show":
            return _one(enrichment.get_plan(store, args.code, as_of=args.as_of))
        if args.action == "plan-status":
            return _one(
                enrichment.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "schedule":
            return _one(
                enrichment.schedule_slot(
                    store,
                    actor,
                    args.code,
                    item_code=args.item,
                    keeper_code=args.keeper,
                    scheduled_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "slots":
            return _rows(
                enrichment.list_slots(
                    store,
                    plan_code=args.plan,
                    item_code=args.item,
                    status=args.status,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("plan_code", "PLAN"),
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("scheduled_on", "ON"),
                    ("status", "STATUS"),
                    ("engagement", "ENGAGEMENT"),
                    ("response_score", "RESPONSE"),
                ],
            )
        if args.action == "complete":
            return _one(
                enrichment.complete_slot(
                    store,
                    actor,
                    args.slot_id,
                    keeper_code=args.keeper,
                    engagement=args.engagement,
                    outcome=args.outcome,
                    duration_minutes=args.duration_minutes,
                    specimen_code=args.specimen,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "skip":
            return _one(
                enrichment.skip_slot(
                    store, actor, args.slot_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "care":
            return _one(
                enrichment.item_care(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    keeper_code=args.keeper,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "item-states":
            return _rows(
                enrichment.list_item_states(store, state=args.state, as_of=args.as_of),
                [
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("state", "STATE"),
                    ("since_on", "SINCE"),
                    ("days_in_state", "DAYS"),
                ],
            )
        if args.action == "item-state":
            return _one(enrichment.get_item_state(store, args.code, as_of=args.as_of))
        if args.action == "due":
            return _rows(
                enrichment.due_enrichment(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                enrichment.enrichment_report(store, as_of=args.as_of, days=args.days)
            )
    return None
