"""Breeding, cohort, keeper, shift, task and dive commands."""

from __future__ import annotations

import argparse
import os

from reefly import (
    breeding,
    keepers,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.errors import ValidationError
from reefly.render import key_values, table
from reefly.store import Store
from reefly.values import today_iso


def register(sub: SubParsers) -> None:
    breed = sub.add_parser("breeding", help="breeding groups and spawning")
    breed_sub = breed.add_subparsers(dest="action", required=True)
    create = breed_sub.add_parser("group")
    create.add_argument("code")
    create.add_argument("--species", required=True)
    create.add_argument("--tank", required=True)
    create.add_argument("--male")
    create.add_argument("--female")
    create.add_argument("--group-specimen")
    create.add_argument("--rest-days", type=int, default=30)
    create.add_argument("--started-on")
    create.add_argument("--notes", default="")
    listing = breed_sub.add_parser("groups")
    listing.add_argument("--status")
    listing.add_argument("--species")
    listing.add_argument("--tank")
    show = breed_sub.add_parser("show")
    show.add_argument("code")
    status = breed_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    spawn = breed_sub.add_parser("spawn")
    spawn.add_argument("code")
    spawn.add_argument("--spawned-on")
    spawn.add_argument("--method", default="natural")
    spawn.add_argument("--egg-count", type=int)
    spawn.add_argument("--fertilisation-percent", type=float)
    spawn.add_argument("--incubation-days", type=int, default=7)
    spawn.add_argument("--notes", default="")
    spawnings = breed_sub.add_parser("spawnings")
    spawnings.add_argument("--group")
    spawnings.add_argument("--status")
    hatch = breed_sub.add_parser("hatch")
    hatch.add_argument("spawning_id", type=int)
    hatch.add_argument("--larval-tank", required=True)
    hatch.add_argument("--initial-count", type=int, required=True)
    hatch.add_argument("--hatched-on")
    hatch.add_argument("--notes", default="")
    fail = breed_sub.add_parser("fail")
    fail.add_argument("spawning_id", type=int)
    fail.add_argument("--status", default="failed")
    fail.add_argument("--reason", required=True)
    breed_sub.add_parser("overdue-hatches")
    breed_sub.add_parser("report")

    cohort = sub.add_parser("cohort", help="larval cohorts")
    cohort_sub = cohort.add_subparsers(dest="action", required=True)
    listing = cohort_sub.add_parser("list")
    listing.add_argument("--stage")
    listing.add_argument("--species")
    listing.add_argument("--tank")
    show = cohort_sub.add_parser("show")
    show.add_argument("cohort_id", type=int)
    advance = cohort_sub.add_parser("advance")
    advance.add_argument("cohort_id", type=int)
    advance.add_argument("--stage", required=True)
    advance.add_argument("--on")
    advance.add_argument("--notes", default="")
    adjust = cohort_sub.add_parser("adjust")
    adjust.add_argument("cohort_id", type=int)
    adjust.add_argument("--kind", required=True)
    adjust.add_argument("--quantity", type=int, required=True)
    adjust.add_argument("--on")
    adjust.add_argument("--reason", required=True)
    graduate = cohort_sub.add_parser("graduate")
    graduate.add_argument("cohort_id", type=int)
    graduate.add_argument("--specimen", required=True)
    graduate.add_argument("--to", required=True)
    graduate.add_argument("--quantity", type=int)
    graduate.add_argument("--on")

    keeper = sub.add_parser("keeper", help="keepers, roles and certifications")
    keeper_sub = keeper.add_subparsers(dest="action", required=True)
    create = keeper_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--role", default="keeper")
    create.add_argument("--hired-on")
    create.add_argument("--dive-cert-level", default="none")
    create.add_argument("--dive-cert-expires-on")
    create.add_argument("--first-aid-expires-on")
    create.add_argument("--max-weekly-hours", type=float, default=40.0)
    create.add_argument("--notes", default="")
    listing = keeper_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--role")
    show = keeper_sub.add_parser("show")
    show.add_argument("code")
    status = keeper_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    renew = keeper_sub.add_parser("renew-dive-cert")
    renew.add_argument("code")
    renew.add_argument("--level", required=True)
    renew.add_argument("--expires-on", required=True)
    expiring = keeper_sub.add_parser("expiring-certs")
    expiring.add_argument("--within-days", type=int, default=30)
    expiring.add_argument("--as-of")
    # PINs travel in environment variables only, never argv (process
    # lists are world-readable): the new PIN in REEFLY_NEW_PIN, the
    # current or manager PIN in REEFLY_PIN.
    set_pin = keeper_sub.add_parser(
        "set-pin", help="enrol/change/reset a keeper PIN (REEFLY_NEW_PIN)"
    )
    set_pin.add_argument("code")
    set_pin.add_argument("--manager")
    clear_pin = keeper_sub.add_parser(
        "clear-pin", help="remove a keeper PIN (manager only)"
    )
    clear_pin.add_argument("code")
    clear_pin.add_argument("--manager", required=True)
    pin_status = keeper_sub.add_parser("pin-status", help="keeper PIN state")
    pin_status.add_argument("code")

    shift = sub.add_parser("shift", help="keeper shifts and roster")
    shift_sub = shift.add_subparsers(dest="action", required=True)
    schedule = shift_sub.add_parser("schedule")
    schedule.add_argument("--keeper", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--start-time", required=True)
    schedule.add_argument("--end-time", required=True)
    schedule.add_argument("--kind", default="day")
    schedule.add_argument("--exhibit")
    schedule.add_argument("--notes", default="")
    listing = shift_sub.add_parser("list")
    listing.add_argument("--keeper")
    listing.add_argument("--date")
    listing.add_argument("--status")
    show = shift_sub.add_parser("show")
    show.add_argument("shift_id", type=int)
    status = shift_sub.add_parser("status")
    status.add_argument("shift_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    roster = shift_sub.add_parser("roster")
    roster.add_argument("--date")
    hours = shift_sub.add_parser("hours")
    hours.add_argument("--date")

    task = sub.add_parser("task", help="keeper tasks")
    task_sub = task.add_subparsers(dest="action", required=True)
    create = task_sub.add_parser("create")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", default="general")
    create.add_argument("--priority", default="normal")
    create.add_argument("--keeper")
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--due-on")
    create.add_argument("--due-time")
    create.add_argument("--recurrence-days", type=int)
    create.add_argument("--notes", default="")
    listing = task_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--keeper")
    listing.add_argument("--tank")
    listing.add_argument("--kind")
    overdue = task_sub.add_parser("overdue")
    overdue.add_argument("--as-of")
    show = task_sub.add_parser("show")
    show.add_argument("task_id", type=int)
    assign = task_sub.add_parser("assign")
    assign.add_argument("task_id", type=int)
    assign.add_argument("--keeper")
    status = task_sub.add_parser("status")
    status.add_argument("task_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--completed-by")
    status.add_argument("--completed-on")
    status.add_argument("--reason", default="")
    workload = task_sub.add_parser("workload")
    workload.add_argument("--as-of")

    dive = sub.add_parser("dive", help="dive and in-tank cleaning sessions")
    dive_sub = dive.add_subparsers(dest="action", required=True)
    plan = dive_sub.add_parser("plan")
    plan.add_argument("--tank", required=True)
    plan.add_argument("--keeper", required=True)
    plan.add_argument("--date", required=True)
    plan.add_argument("--start-time", required=True)
    plan.add_argument("--duration-minutes", type=int, default=60)
    plan.add_argument("--purpose", default="cleaning")
    plan.add_argument("--buddy")
    plan.add_argument("--notes", default="")
    listing = dive_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--keeper")
    listing.add_argument("--status")
    show = dive_sub.add_parser("show")
    show.add_argument("dive_id", type=int)
    complete = dive_sub.add_parser("complete")
    complete.add_argument("dive_id", type=int)
    complete.add_argument("--visibility-m", type=float)
    complete.add_argument("--water-temp-c", type=float)
    complete.add_argument("--findings", default="")
    complete.add_argument("--actual-duration-minutes", type=int)
    abort = dive_sub.add_parser("abort")
    abort.add_argument("dive_id", type=int)
    abort.add_argument("--reason", required=True)
    report = dive_sub.add_parser("report")
    report.add_argument("--since")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "breeding":
        if args.action == "group":
            return _one(
                breeding.create_group(
                    store,
                    actor,
                    code=args.code,
                    species_code=args.species,
                    tank_code=args.tank,
                    male_specimen_code=args.male,
                    female_specimen_code=args.female,
                    group_specimen_code=args.group_specimen,
                    rest_days=args.rest_days,
                    started_on=args.started_on,
                    notes=args.notes,
                )
            )
        if args.action == "groups":
            return _rows(
                breeding.list_groups(
                    store,
                    status=args.status,
                    species_code=args.species,
                    tank_code=args.tank,
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("last_spawned_on", "LAST_SPAWN"),
                ],
            )
        if args.action == "show":
            return _one(breeding.group_summary(store, args.code))
        if args.action == "status":
            return _one(
                breeding.set_group_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "spawn":
            return _one(
                breeding.record_spawning(
                    store,
                    actor,
                    args.code,
                    spawned_on=args.spawned_on,
                    method=args.method,
                    egg_count=args.egg_count,
                    fertilisation_percent=args.fertilisation_percent,
                    incubation_days=args.incubation_days,
                    notes=args.notes,
                )
            )
        if args.action == "spawnings":
            return _rows(
                breeding.list_spawnings(
                    store, group_code=args.group, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("group_code", "GROUP"),
                    ("species_code", "SPECIES"),
                    ("spawned_on", "SPAWNED"),
                    ("egg_count", "EGGS"),
                    ("expected_hatch_on", "HATCH_BY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "hatch":
            return _one(
                breeding.hatch_spawning(
                    store,
                    actor,
                    args.spawning_id,
                    larval_tank_code=args.larval_tank,
                    initial_count=args.initial_count,
                    hatched_on=args.hatched_on,
                    notes=args.notes,
                )
            )
        if args.action == "fail":
            return _one(
                breeding.fail_spawning(
                    store,
                    actor,
                    args.spawning_id,
                    status=args.status,
                    reason=args.reason,
                )
            )
        if args.action == "overdue-hatches":
            return _rows(
                breeding.overdue_hatches(store),
                [
                    ("id", "ID"),
                    ("group_code", "GROUP"),
                    ("species_code", "SPECIES"),
                    ("expected_hatch_on", "HATCH_BY"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "report":
            return _one(breeding.breeding_report(store))
    if command == "cohort":
        if args.action == "list":
            return _rows(
                breeding.list_cohorts(
                    store,
                    stage=args.stage,
                    species_code=args.species,
                    tank_code=args.tank,
                ),
                [
                    ("id", "ID"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("stage", "STAGE"),
                    ("initial_count", "INITIAL"),
                    ("current_count", "NOW"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "show":
            return _one(breeding.cohort_summary(store, args.cohort_id))
        if args.action == "advance":
            return _one(
                breeding.advance_cohort(
                    store,
                    actor,
                    args.cohort_id,
                    stage=args.stage,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "adjust":
            return _one(
                breeding.adjust_cohort_count(
                    store,
                    actor,
                    args.cohort_id,
                    kind=args.kind,
                    quantity=args.quantity,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "graduate":
            return _one(
                breeding.graduate_cohort(
                    store,
                    actor,
                    args.cohort_id,
                    specimen_code=args.specimen,
                    destination_tank_code=args.to,
                    quantity=args.quantity,
                    on=args.on,
                )
            )
    if command == "keeper":
        if args.action == "create":
            return _one(
                keepers.create_keeper(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    role=args.role,
                    hired_on=args.hired_on,
                    dive_cert_level=args.dive_cert_level,
                    dive_cert_expires_on=args.dive_cert_expires_on,
                    first_aid_expires_on=args.first_aid_expires_on,
                    max_weekly_hours=args.max_weekly_hours,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_keepers(store, status=args.status, role=args.role),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("role", "ROLE"),
                    ("status", "STATUS"),
                    ("dive_cert_level", "DIVE_CERT"),
                    ("dive_cert_expires_on", "CERT_EXPIRES"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_keeper(store, args.code))
        if args.action == "status":
            return _one(
                keepers.set_keeper_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "renew-dive-cert":
            return _one(
                keepers.renew_dive_cert(
                    store,
                    actor,
                    args.code,
                    level=args.level,
                    expires_on=args.expires_on,
                )
            )
        if args.action == "set-pin":
            new_pin = os.environ.get("REEFLY_NEW_PIN")
            if not new_pin:
                raise ValidationError(
                    "set-pin reads the new PIN from the REEFLY_NEW_PIN "
                    "environment variable (never an argument); set it and retry",
                    code="pin_env_required",
                )
            return _one(
                keepers.set_keeper_pin(
                    store,
                    actor,
                    args.code,
                    new_pin,
                    current_pin=os.environ.get("REEFLY_PIN") or None,
                    manager_code=args.manager,
                )
            )
        if args.action == "clear-pin":
            return _one(
                keepers.clear_keeper_pin(
                    store,
                    actor,
                    args.code,
                    manager_code=args.manager,
                    current_pin=os.environ.get("REEFLY_PIN") or None,
                )
            )
        if args.action == "pin-status":
            return _one(keepers.credential_status(store, args.code))
        if args.action == "expiring-certs":
            return _rows(
                keepers.expiring_certs(
                    store, within_days=args.within_days, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("dive_cert_level", "DIVE_CERT"),
                    ("dive_cert_expires_on", "DIVE_EXPIRES"),
                    ("first_aid_expires_on", "FIRST_AID_EXPIRES"),
                    ("dive_cert_expired", "DIVE_EXPIRED"),
                ],
            )
    if command == "shift":
        if args.action == "schedule":
            return _one(
                keepers.schedule_shift(
                    store,
                    actor,
                    keeper_code=args.keeper,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_shifts(
                    store,
                    keeper_code=args.keeper,
                    shift_date=args.date,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("shift_date", "DATE"),
                    ("starts_at", "START"),
                    ("ends_at", "END"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_shift(store, args.shift_id))
        if args.action == "status":
            return _one(
                keepers.set_shift_status(
                    store, actor, args.shift_id, args.new_status, reason=args.reason
                )
            )
        if args.action == "roster":
            result = keepers.roster(store, args.date)
            shifts = result.pop("shifts")
            payload = dict(result)
            payload["shifts"] = shifts
            return payload, key_values(
                [(k, v) for k, v in result.items()]
            ) + "\n" + table(
                shifts,
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("starts_at", "START"),
                    ("ends_at", "END"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "hours":
            return _rows(
                keepers.hours_report(store, args.date),
                [
                    ("keeper_code", "KEEPER"),
                    ("name", "NAME"),
                    ("shift_count", "SHIFTS"),
                    ("hours", "HOURS"),
                    ("max_weekly_hours", "MAX"),
                    ("utilisation_percent", "UTIL_%"),
                ],
            )
    if command == "task":
        if args.action == "create":
            return _one(
                keepers.create_task(
                    store,
                    actor,
                    title=args.title,
                    kind=args.kind,
                    priority=args.priority,
                    keeper_code=args.keeper,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    due_on=args.due_on,
                    due_time=args.due_time,
                    recurrence_days=args.recurrence_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_tasks(
                    store,
                    status=args.status,
                    keeper_code=args.keeper,
                    tank_code=args.tank,
                    kind=args.kind,
                ),
                [
                    ("id", "ID"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                    ("tank_code", "TANK"),
                    ("due_on", "DUE"),
                ],
            )
        if args.action == "overdue":
            return _rows(
                keepers.list_tasks(store, overdue_as_of=args.as_of or today_iso()),
                [
                    ("id", "ID"),
                    ("title", "TITLE"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                    ("due_on", "DUE"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_task(store, args.task_id))
        if args.action == "assign":
            return _one(keepers.assign_task(store, actor, args.task_id, args.keeper))
        if args.action == "status":
            return _one(
                keepers.set_task_status(
                    store,
                    actor,
                    args.task_id,
                    args.new_status,
                    completed_by=args.completed_by,
                    completed_on=args.completed_on,
                    reason=args.reason,
                )
            )
        if args.action == "workload":
            return _rows(
                keepers.workload_report(store, args.as_of),
                [
                    ("keeper_code", "KEEPER"),
                    ("open_tasks", "OPEN"),
                    ("overdue_tasks", "OVERDUE"),
                    ("high_priority_tasks", "HIGH"),
                    ("blocked_tasks", "BLOCKED"),
                ],
            )
    if command == "dive":
        if args.action == "plan":
            return _one(
                keepers.plan_dive(
                    store,
                    actor,
                    tank_code=args.tank,
                    keeper_code=args.keeper,
                    dive_date=args.date,
                    start_time=args.start_time,
                    duration_minutes=args.duration_minutes,
                    purpose=args.purpose,
                    buddy_code=args.buddy,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_dives(
                    store,
                    tank_code=args.tank,
                    keeper_code=args.keeper,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("keeper_code", "DIVER"),
                    ("buddy_code", "BUDDY"),
                    ("dive_date", "DATE"),
                    ("started_at", "START"),
                    ("duration_minutes", "MINUTES"),
                    ("purpose", "PURPOSE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_dive(store, args.dive_id))
        if args.action == "complete":
            return _one(
                keepers.complete_dive(
                    store,
                    actor,
                    args.dive_id,
                    visibility_m=args.visibility_m,
                    water_temp_c=args.water_temp_c,
                    findings=args.findings,
                    actual_duration_minutes=args.actual_duration_minutes,
                )
            )
        if args.action == "abort":
            return _one(
                keepers.abort_dive(store, actor, args.dive_id, reason=args.reason)
            )
        if args.action == "report":
            return _rows(
                keepers.dive_report(store, since=args.since),
                [
                    ("tank_code", "TANK"),
                    ("completed", "COMPLETED"),
                    ("aborted", "ABORTED"),
                    ("planned", "PLANNED"),
                    ("hours_underwater", "HOURS"),
                    ("last_dive_on", "LAST_DIVE"),
                ],
            )
    return None
