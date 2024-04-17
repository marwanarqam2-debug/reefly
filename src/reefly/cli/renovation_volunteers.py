"""Renovation and volunteer commands."""

from __future__ import annotations

import argparse

from reefly import (
    renovation,
    volunteers,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    renovation_cmd = sub.add_parser(
        "renovation", help="habitat renovation and decant projects"
    )
    ren_sub = renovation_cmd.add_subparsers(dest="action", required=True)
    create = ren_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--kind", default="refurbishment")
    create.add_argument("--budget")
    create.add_argument("--planned-start-on")
    create.add_argument("--planned-end-on")
    create.add_argument("--notes", default="")
    listing = ren_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--tank")
    listing.add_argument("--live", action="store_true")
    listing.add_argument("--as-of")
    show = ren_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    phase_add = ren_sub.add_parser("phase-add")
    phase_add.add_argument("project")
    phase_add.add_argument("--seq", type=int, required=True)
    phase_add.add_argument("--title", required=True)
    phase_add.add_argument("--kind", default="works")
    phase_add.add_argument("--depends-on-seq", type=int)
    phase_add.add_argument("--owner-keeper")
    phase_add.add_argument("--budget")
    phase_add.add_argument("--planned-start-on")
    phase_add.add_argument("--planned-due-on")
    phase_add.add_argument("--notes", default="")
    phases = ren_sub.add_parser("phases")
    phases.add_argument("project")
    phase_start = ren_sub.add_parser("phase-start")
    phase_start.add_argument("phase_id", type=int)
    phase_start.add_argument("--on")
    phase_done = ren_sub.add_parser("phase-done")
    phase_done.add_argument("phase_id", type=int)
    phase_done.add_argument("--on")
    phase_done.add_argument("--notes", default="")
    phase_skip = ren_sub.add_parser("phase-skip")
    phase_skip.add_argument("phase_id", type=int)
    phase_skip.add_argument("--reason", required=True)
    phase_skip.add_argument("--on")
    overdue = ren_sub.add_parser("overdue-phases")
    overdue.add_argument("--as-of")
    decant_plan = ren_sub.add_parser("decant-plan")
    decant_plan.add_argument("project")
    decant_plan.add_argument("specimen")
    decant_plan.add_argument("--holding-tank", required=True)
    decant_plan.add_argument("--planned-on")
    decant_plan.add_argument("--notes", default="")
    decants = ren_sub.add_parser("decants")
    decants.add_argument("project")
    decants.add_argument("--status")
    coverage = ren_sub.add_parser("decant-coverage")
    coverage.add_argument("project")
    decant_move = ren_sub.add_parser("decant-move")
    decant_move.add_argument("move_id", type=int)
    decant_move.add_argument("--on")
    decant_move.add_argument("--holding-tank")
    decant_return = ren_sub.add_parser("decant-return")
    decant_return.add_argument("move_id", type=int)
    decant_return.add_argument("--on")
    decant_waive = ren_sub.add_parser("decant-waive")
    decant_waive.add_argument("move_id", type=int)
    decant_waive.add_argument("--reason", required=True)
    decant_cancel = ren_sub.add_parser("decant-cancel")
    decant_cancel.add_argument("move_id", type=int)
    decant_cancel.add_argument("--reason", default="")
    cost = ren_sub.add_parser("cost")
    cost.add_argument("project")
    cost.add_argument("--kind", required=True)
    cost.add_argument("--description", required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--category", default="other")
    cost.add_argument("--phase", type=int)
    cost.add_argument("--commitment", type=int)
    cost.add_argument("--on")
    cost.add_argument("--supplier", default="")
    cost.add_argument("--reference", default="")
    cost.add_argument("--override-reason", default="")
    cost.add_argument("--notes", default="")
    costs = ren_sub.add_parser("costs")
    costs.add_argument("project")
    costs.add_argument("--kind")
    for name in (
        "start-decanting",
        "start-works",
        "start-recommissioning",
        "start-restocking",
    ):
        stage = ren_sub.add_parser(name)
        stage.add_argument("code")
        stage.add_argument("--on")
    check = ren_sub.add_parser("recommissioning-check")
    check.add_argument("code")
    check.add_argument("--on")
    check.add_argument("--notes", default="")
    checks = ren_sub.add_parser("checks")
    checks.add_argument("code")
    complete = ren_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    complete.add_argument("--waiver-reason", default="")
    cancel = ren_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    report = ren_sub.add_parser("report")
    report.add_argument("--as-of")

    volunteer_cmd = sub.add_parser(
        "volunteer", help="volunteer checks, rostering and recognition"
    )
    vol_sub = volunteer_cmd.add_subparsers(dest="action", required=True)
    create = vol_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--role", default="guide")
    create.add_argument("--email", default="")
    create.add_argument("--phone", default="")
    create.add_argument("--joined-on")
    create.add_argument("--max-weekly-hours", type=float, default=20.0)
    create.add_argument("--emergency-contact", default="")
    create.add_argument("--notes", default="")
    listing = vol_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--role")
    listing.add_argument("--eligible", action="store_true")
    listing.add_argument("--as-of")
    show = vol_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    status = vol_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    status.add_argument("--on")
    check = vol_sub.add_parser("check-record")
    check.add_argument("volunteer")
    check.add_argument("--kind", required=True)
    check.add_argument("--outcome", default="passed")
    check.add_argument("--completed-on")
    check.add_argument("--expires-on")
    check.add_argument("--reference", default="")
    check.add_argument("--notes", default="")
    checks = vol_sub.add_parser("checks")
    checks.add_argument("volunteer")
    expiring = vol_sub.add_parser("expiring-checks")
    expiring.add_argument("--within-days", type=int, default=30)
    expiring.add_argument("--as-of")
    need_create = vol_sub.add_parser("need-create")
    need_create.add_argument("code")
    need_create.add_argument("--role", required=True)
    need_create.add_argument("--supervisor", required=True)
    need_create.add_argument("--date", required=True)
    need_create.add_argument("--start-time", required=True)
    need_create.add_argument("--end-time", required=True)
    need_create.add_argument("--exhibit")
    need_create.add_argument("--event")
    need_create.add_argument("--slots", type=int, default=1)
    need_create.add_argument("--notes", default="")
    needs = vol_sub.add_parser("needs")
    needs.add_argument("--on")
    needs.add_argument("--status")
    needs.add_argument("--unfilled", action="store_true")
    needs.add_argument("--from-date")
    need_cancel = vol_sub.add_parser("need-cancel")
    need_cancel.add_argument("code")
    need_cancel.add_argument("--reason", required=True)
    roster = vol_sub.add_parser("roster")
    roster.add_argument("volunteer")
    roster.add_argument("--supervisor", required=True)
    roster.add_argument("--date", required=True)
    roster.add_argument("--start-time", required=True)
    roster.add_argument("--end-time", required=True)
    roster.add_argument("--role")
    roster.add_argument("--exhibit")
    roster.add_argument("--event")
    roster.add_argument("--need")
    roster.add_argument("--notes", default="")
    shifts = vol_sub.add_parser("shifts")
    shifts.add_argument("--volunteer")
    shifts.add_argument("--on")
    shifts.add_argument("--status")
    shifts.add_argument("--exhibit")
    shifts.add_argument("--event")
    shift_complete = vol_sub.add_parser("shift-complete")
    shift_complete.add_argument("shift_id", type=int)
    shift_complete.add_argument("--hours", type=float)
    shift_complete.add_argument("--notes", default="")
    shift_cancel = vol_sub.add_parser("shift-cancel")
    shift_cancel.add_argument("shift_id", type=int)
    shift_cancel.add_argument("--reason", required=True)
    shift_no_show = vol_sub.add_parser("shift-no-show")
    shift_no_show.add_argument("shift_id", type=int)
    shift_no_show.add_argument("--reason", default="")
    award = vol_sub.add_parser("award")
    award.add_argument("volunteer")
    award.add_argument("--milestone-hours", type=int, required=True)
    award.add_argument("--on")
    award.add_argument("--notes", default="")
    recognitions = vol_sub.add_parser("recognitions")
    recognitions.add_argument("--volunteer")
    report = vol_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=30)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "renovation":
        if args.action == "create":
            return _one(
                renovation.create_project(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    title=args.title,
                    kind=args.kind,
                    budget=args.budget,
                    planned_start_on=args.planned_start_on,
                    planned_end_on=args.planned_end_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                renovation.list_projects(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    live_only=args.live,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("planned_end_on", "ENDS"),
                    ("budget_cents", "BUDGET_C"),
                    ("spent_cents", "SPENT_C"),
                    ("decant_outstanding", "DECANTS_OUT"),
                    ("overdue_phase_count", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(renovation.get_project(store, args.code, as_of=args.as_of))
        if args.action == "phase-add":
            return _one(
                renovation.add_phase(
                    store,
                    actor,
                    args.project,
                    seq=args.seq,
                    title=args.title,
                    kind=args.kind,
                    depends_on_seq=args.depends_on_seq,
                    owner_keeper_code=args.owner_keeper,
                    budget=args.budget,
                    planned_start_on=args.planned_start_on,
                    planned_due_on=args.planned_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "phases":
            return _rows(
                renovation.list_phases(store, args.project),
                [
                    ("id", "ID"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("planned_due_on", "DUE"),
                    ("budget_cents", "BUDGET_C"),
                    ("spent_cents", "SPENT_C"),
                ],
            )
        if args.action == "phase-start":
            return _one(renovation.start_phase(store, actor, args.phase_id, on=args.on))
        if args.action == "phase-done":
            return _one(
                renovation.complete_phase(
                    store, actor, args.phase_id, on=args.on, notes=args.notes
                )
            )
        if args.action == "phase-skip":
            return _one(
                renovation.skip_phase(
                    store, actor, args.phase_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "overdue-phases":
            return _rows(
                renovation.overdue_phases(store, as_of=args.as_of),
                [
                    ("project_code", "PROJECT"),
                    ("tank_code", "TANK"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("planned_due_on", "DUE"),
                    ("days_overdue", "DAYS_OVER"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "decant-plan":
            return _one(
                renovation.plan_decant(
                    store,
                    actor,
                    args.project,
                    args.specimen,
                    args.holding_tank,
                    planned_on=args.planned_on,
                    notes=args.notes,
                )
            )
        if args.action == "decants":
            return _rows(
                renovation.list_decant_moves(store, args.project, status=args.status),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("quantity", "QTY"),
                    ("holding_tank_code", "HOLDING"),
                    ("status", "STATUS"),
                    ("moved_on", "MOVED"),
                    ("returned_on", "RETURNED"),
                ],
            )
        if args.action == "decant-coverage":
            return _one(renovation.decant_coverage(store, args.project))
        if args.action == "decant-move":
            return _one(
                renovation.execute_decant(
                    store,
                    actor,
                    args.move_id,
                    on=args.on,
                    holding_tank_code=args.holding_tank,
                )
            )
        if args.action == "decant-return":
            return _one(
                renovation.return_decant(store, actor, args.move_id, on=args.on)
            )
        if args.action == "decant-waive":
            return _one(
                renovation.waive_decant(store, actor, args.move_id, reason=args.reason)
            )
        if args.action == "decant-cancel":
            return _one(
                renovation.cancel_decant_plan(
                    store, actor, args.move_id, reason=args.reason
                )
            )
        if args.action == "cost":
            return _one(
                renovation.record_cost(
                    store,
                    actor,
                    args.project,
                    entry_kind=args.kind,
                    description=args.description,
                    amount=args.amount,
                    category=args.category,
                    phase_id=args.phase,
                    commitment_id=args.commitment,
                    incurred_on=args.on,
                    supplier=args.supplier,
                    reference=args.reference,
                    override_reason=args.override_reason,
                    notes=args.notes,
                )
            )
        if args.action == "costs":
            return _rows(
                renovation.list_costs(store, args.project, entry_kind=args.kind),
                [
                    ("id", "ID"),
                    ("entry_kind", "KIND"),
                    ("category", "CATEGORY"),
                    ("description", "DESCRIPTION"),
                    ("amount_cents", "AMOUNT_C"),
                    ("incurred_on", "ON"),
                    ("supplier", "SUPPLIER"),
                ],
            )
        if args.action == "start-decanting":
            return _one(renovation.start_decanting(store, actor, args.code, on=args.on))
        if args.action == "start-works":
            return _one(renovation.start_works(store, actor, args.code, on=args.on))
        if args.action == "start-recommissioning":
            return _one(
                renovation.start_recommissioning(store, actor, args.code, on=args.on)
            )
        if args.action == "start-restocking":
            return _one(
                renovation.start_restocking(store, actor, args.code, on=args.on)
            )
        if args.action == "recommissioning-check":
            return _one(
                renovation.run_recommissioning_check(
                    store, actor, args.code, on=args.on, notes=args.notes
                )
            )
        if args.action == "checks":
            return _rows(
                renovation.list_checks(store, args.code),
                [
                    ("id", "ID"),
                    ("checked_on", "ON"),
                    ("checked_by", "BY"),
                    ("outcome", "OUTCOME"),
                    ("water_test_id", "TEST"),
                    ("failures", "FAILURES"),
                ],
            )
        if args.action == "complete":
            return _one(
                renovation.complete_project(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    waiver_reason=args.waiver_reason,
                )
            )
        if args.action == "cancel":
            return _one(
                renovation.cancel_project(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "report":
            return _one(renovation.renovation_report(store, as_of=args.as_of))
    if command == "volunteer":
        if args.action == "create":
            return _one(
                volunteers.create_volunteer(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    role=args.role,
                    email=args.email,
                    phone=args.phone,
                    joined_on=args.joined_on,
                    max_weekly_hours=args.max_weekly_hours,
                    emergency_contact=args.emergency_contact,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                volunteers.list_volunteers(
                    store,
                    status=args.status,
                    role=args.role,
                    eligible_only=args.eligible,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("role", "ROLE"),
                    ("status", "STATUS"),
                    ("total_hours", "HOURS"),
                    ("eligible", "ELIGIBLE"),
                    ("next_milestone_hours", "NEXT_MILESTONE"),
                ],
            )
        if args.action == "show":
            return _one(volunteers.get_volunteer(store, args.code, as_of=args.as_of))
        if args.action == "status":
            return _one(
                volunteers.set_volunteer_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "check-record":
            return _one(
                volunteers.record_check(
                    store,
                    actor,
                    args.volunteer,
                    kind=args.kind,
                    outcome=args.outcome,
                    completed_on=args.completed_on,
                    expires_on=args.expires_on,
                    reference=args.reference,
                    notes=args.notes,
                )
            )
        if args.action == "checks":
            return _rows(
                volunteers.list_checks(store, args.volunteer),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("outcome", "OUTCOME"),
                    ("completed_on", "COMPLETED"),
                    ("expires_on", "EXPIRES"),
                    ("reference", "REFERENCE"),
                ],
            )
        if args.action == "expiring-checks":
            return _rows(
                volunteers.expiring_checks(
                    store, within_days=args.within_days, as_of=args.as_of
                ),
                [
                    ("volunteer_code", "VOLUNTEER"),
                    ("kind", "KIND"),
                    ("expires_on", "EXPIRES"),
                    ("days_until_expiry", "DAYS_LEFT"),
                    ("required", "REQUIRED"),
                    ("volunteer_status", "STATUS"),
                ],
            )
        if args.action == "need-create":
            return _one(
                volunteers.create_need(
                    store,
                    actor,
                    code=args.code,
                    role=args.role,
                    supervisor_keeper_code=args.supervisor,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    slots=args.slots,
                    notes=args.notes,
                )
            )
        if args.action == "needs":
            return _rows(
                volunteers.list_needs(
                    store,
                    on=args.on,
                    status=args.status,
                    unfilled_only=args.unfilled,
                    from_date=args.from_date,
                ),
                [
                    ("code", "CODE"),
                    ("role", "ROLE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("event_code", "EVENT"),
                    ("shift_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("slots", "SLOTS"),
                    ("filled", "FILLED"),
                    ("unfilled", "UNFILLED"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "need-cancel":
            return _one(
                volunteers.cancel_need(store, actor, args.code, reason=args.reason)
            )
        if args.action == "roster":
            return _one(
                volunteers.roster_shift(
                    store,
                    actor,
                    args.volunteer,
                    supervisor_keeper_code=args.supervisor,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    role=args.role,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    need_code=args.need,
                    notes=args.notes,
                )
            )
        if args.action == "shifts":
            return _rows(
                volunteers.list_shifts(
                    store,
                    volunteer_code=args.volunteer,
                    on=args.on,
                    status=args.status,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                ),
                [
                    ("id", "ID"),
                    ("volunteer_code", "VOLUNTEER"),
                    ("role", "ROLE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("event_code", "EVENT"),
                    ("shift_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("status", "STATUS"),
                    ("hours_logged", "HOURS"),
                ],
            )
        if args.action == "shift-complete":
            return _one(
                volunteers.complete_shift(
                    store,
                    actor,
                    args.shift_id,
                    hours=args.hours,
                    notes=args.notes,
                )
            )
        if args.action == "shift-cancel":
            return _one(
                volunteers.cancel_shift(store, actor, args.shift_id, reason=args.reason)
            )
        if args.action == "shift-no-show":
            return _one(
                volunteers.no_show_shift(
                    store, actor, args.shift_id, reason=args.reason
                )
            )
        if args.action == "award":
            return _one(
                volunteers.award_recognition(
                    store,
                    actor,
                    args.volunteer,
                    milestone_hours=args.milestone_hours,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "recognitions":
            return _rows(
                volunteers.list_recognitions(store, volunteer_code=args.volunteer),
                [
                    ("id", "ID"),
                    ("volunteer_code", "VOLUNTEER"),
                    ("milestone_hours", "MILESTONE"),
                    ("awarded_on", "AWARDED"),
                    ("awarded_by", "BY"),
                ],
            )
        if args.action == "report":
            return _one(
                volunteers.volunteer_report(
                    store, as_of=args.as_of, within_days=args.within_days
                )
            )
    return None
