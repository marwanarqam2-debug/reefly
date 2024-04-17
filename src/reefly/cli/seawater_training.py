"""Seawater supply and staff-training commands."""

from __future__ import annotations

import argparse

from reefly import (
    seawater,
    training,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    seawater_cmd = sub.add_parser(
        "seawater", help="artificial seawater and source-water batches"
    )
    sea_sub = seawater_cmd.add_subparsers(dest="action", required=True)
    source_create = sea_sub.add_parser("source-create")
    source_create.add_argument("code")
    source_create.add_argument("--name", required=True)
    source_create.add_argument("--kind", required=True)
    source_create.add_argument("--salinity-ppt", type=float, default=0.0)
    source_create.add_argument("--notes", default="")
    sources = sea_sub.add_parser("sources")
    sources.add_argument("--status")
    source_status = sea_sub.add_parser("source-status")
    source_status.add_argument("code")
    source_status.add_argument("new_status")
    source_status.add_argument("--reason", default="")
    storage_create = sea_sub.add_parser("storage-create")
    storage_create.add_argument("code")
    storage_create.add_argument("--name", required=True)
    storage_create.add_argument("--capacity-litres", type=float, required=True)
    storage_create.add_argument("--location", default="")
    storage_create.add_argument("--notes", default="")
    storage_list = sea_sub.add_parser("storage")
    storage_list.add_argument("--status")
    storage_status = sea_sub.add_parser("storage-status")
    storage_status.add_argument("code")
    storage_status.add_argument("new_status")
    storage_status.add_argument("--reason", default="")
    mix = sea_sub.add_parser("mix")
    mix.add_argument("code")
    mix.add_argument("--source", required=True)
    mix.add_argument("--storage", required=True)
    mix.add_argument("--kind", required=True)
    mix.add_argument("--volume-litres", type=float, required=True)
    mix.add_argument("--target-salinity-ppt", type=float, required=True)
    mix.add_argument("--mixed-on")
    mix.add_argument("--shelf-life-days", type=int)
    mix.add_argument("--no-salt-stock", action="store_true")
    mix.add_argument("--notes", default="")
    batches = sea_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--kind")
    batches.add_argument("--usable", action="store_true")
    batches.add_argument("--as-of")
    batch_show = sea_sub.add_parser("show")
    batch_show.add_argument("code")
    batch_show.add_argument("--as-of")
    qc = sea_sub.add_parser("qc-record")
    qc.add_argument("code")
    qc.add_argument("--tested-on")
    qc.add_argument("--salinity", type=float)
    qc.add_argument("--temperature", type=float)
    qc.add_argument("--ph", type=float)
    qc.add_argument("--ammonia", type=float)
    qc.add_argument("--nitrite", type=float)
    qc.add_argument("--nitrate", type=float)
    qc.add_argument("--alkalinity", type=float)
    qc.add_argument("--calcium", type=float)
    qc.add_argument("--dissolved-oxygen", type=float)
    qc.add_argument("--notes", default="")
    qc_list = sea_sub.add_parser("qc")
    qc_list.add_argument("code")
    adjust = sea_sub.add_parser("adjust")
    adjust.add_argument("code")
    adjust.add_argument("--kind", required=True)
    adjust.add_argument("--amount", type=float, required=True)
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--on")
    adjust.add_argument("--no-salt-stock", action="store_true")
    release = sea_sub.add_parser("release")
    release.add_argument("code")
    release.add_argument("--on")
    quarantine = sea_sub.add_parser("quarantine")
    quarantine.add_argument("code")
    quarantine.add_argument("--reason", required=True)
    allocate = sea_sub.add_parser("allocate")
    allocate.add_argument("code")
    allocate.add_argument("tank")
    allocate.add_argument("--volume-litres", type=float, required=True)
    allocate.add_argument("--purpose", default="water-change")
    allocate.add_argument("--on")
    allocate.add_argument("--notes", default="")
    allocations = sea_sub.add_parser("allocations")
    allocations.add_argument("--batch")
    allocations.add_argument("--tank")
    allocations.add_argument("--recall-outstanding", action="store_true")
    recall = sea_sub.add_parser("recall")
    recall.add_argument("code")
    recall.add_argument("--reason", required=True)
    recall.add_argument("--on")
    recall_ack = sea_sub.add_parser("recall-ack")
    recall_ack.add_argument("allocation_id", type=int)
    recall_ack.add_argument("--action-taken", required=True)
    recall_ack.add_argument("--on")
    discard = sea_sub.add_parser("discard")
    discard.add_argument("code")
    discard.add_argument("--reason", required=True)
    expire = sea_sub.add_parser("expire-sweep")
    expire.add_argument("--as-of")
    report = sea_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=3)

    training_cmd = sub.add_parser(
        "training", help="animal training behaviours, plans and sessions"
    )
    train_sub = training_cmd.add_subparsers(dest="action", required=True)
    behavior_create = train_sub.add_parser("behavior-create")
    behavior_create.add_argument("code")
    behavior_create.add_argument("--name", required=True)
    behavior_create.add_argument("--category", required=True)
    behavior_create.add_argument("--species")
    behavior_create.add_argument("--cue", default="")
    behavior_create.add_argument("--difficulty", type=int, default=3)
    behavior_create.add_argument("--notes", default="")
    behaviors = train_sub.add_parser("behaviors")
    behaviors.add_argument("--status")
    behaviors.add_argument("--category")
    behaviors.add_argument("--species")
    behavior_retire = train_sub.add_parser("behavior-retire")
    behavior_retire.add_argument("code")
    behavior_retire.add_argument("--reason", default="")
    plan_create = train_sub.add_parser("plan-create")
    plan_create.add_argument("code")
    plan_create.add_argument("--specimen", required=True)
    plan_create.add_argument("--behavior", required=True)
    plan_create.add_argument("--trainer", required=True)
    plan_create.add_argument("--step", action="append", default=[])
    plan_create.add_argument("--criterion-percent", type=float, default=80.0)
    plan_create.add_argument("--sessions-to-advance", type=int, default=3)
    plan_create.add_argument("--session-interval-days", type=int, default=2)
    plan_create.add_argument("--started-on")
    plan_create.add_argument("--notes", default="")
    plans = train_sub.add_parser("plans")
    plans.add_argument("--status")
    plans.add_argument("--specimen")
    plans.add_argument("--trainer")
    plans.add_argument("--needs-review", action="store_true")
    plans.add_argument("--as-of")
    plan_show = train_sub.add_parser("show")
    plan_show.add_argument("code")
    plan_show.add_argument("--as-of")
    session = train_sub.add_parser("session-record")
    session.add_argument("code")
    session.add_argument("--trainer")
    session.add_argument("--on")
    session.add_argument("--start-time", default="09:00")
    session.add_argument("--duration-minutes", type=int, default=15)
    session.add_argument("--trials", type=int, default=0)
    session.add_argument("--successes", type=int, default=0)
    session.add_argument("--outcome", default="completed")
    session.add_argument("--reward-feed")
    session.add_argument("--reward-grams", type=float, default=0.0)
    session.add_argument("--notes", default="")
    sessions = train_sub.add_parser("sessions")
    sessions.add_argument("--plan")
    sessions.add_argument("--specimen")
    sessions.add_argument("--trainer")
    sessions.add_argument("--limit", type=int, default=100)
    plan_status = train_sub.add_parser("status")
    plan_status.add_argument("code")
    plan_status.add_argument("new_status")
    plan_status.add_argument("--reason", default="")
    plan_status.add_argument("--on")
    assign = train_sub.add_parser("assign-trainer")
    assign.add_argument("code")
    assign.add_argument("trainer")
    assign.add_argument("--reason", default="")
    review = train_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--decision", required=True)
    review.add_argument("--reason", required=True)
    review.add_argument("--on")
    due = train_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--within-days", type=int, default=0)
    report = train_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "seawater":
        if args.action == "source-create":
            return _one(
                seawater.create_source(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    salinity_ppt=args.salinity_ppt,
                    notes=args.notes,
                )
            )
        if args.action == "sources":
            return _rows(
                seawater.list_sources(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("salinity_ppt", "PPT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "source-status":
            return _one(
                seawater.set_source_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "storage-create":
            return _one(
                seawater.create_storage(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    capacity_litres=args.capacity_litres,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "storage":
            return _rows(
                seawater.list_storage(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("capacity_litres", "CAPACITY_L"),
                    ("occupied_litres", "HELD_L"),
                    ("location", "LOCATION"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "storage-status":
            return _one(
                seawater.set_storage_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "mix":
            return _one(
                seawater.mix_batch(
                    store,
                    actor,
                    code=args.code,
                    source_code=args.source,
                    storage_code=args.storage,
                    kind=args.kind,
                    volume_litres=args.volume_litres,
                    target_salinity_ppt=args.target_salinity_ppt,
                    mixed_on=args.mixed_on,
                    shelf_life_days=args.shelf_life_days,
                    use_salt_stock=not args.no_salt_stock,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                seawater.list_batches(
                    store,
                    status=args.status,
                    kind=args.kind,
                    usable_only=args.usable,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("storage_code", "STORAGE"),
                    ("target_salinity_ppt", "TARGET_PPT"),
                    ("remaining_litres", "LEFT_L"),
                    ("expires_on", "EXPIRES"),
                    ("usable", "USABLE"),
                ],
            )
        if args.action == "show":
            return _one(seawater.get_batch(store, args.code, as_of=args.as_of))
        if args.action == "qc-record":
            return _one(
                seawater.record_qc(
                    store,
                    actor,
                    args.code,
                    tested_on=args.tested_on,
                    notes=args.notes,
                    salinity=args.salinity,
                    temperature=args.temperature,
                    ph=args.ph,
                    ammonia=args.ammonia,
                    nitrite=args.nitrite,
                    nitrate=args.nitrate,
                    alkalinity=args.alkalinity,
                    calcium=args.calcium,
                    dissolved_oxygen=args.dissolved_oxygen,
                )
            )
        if args.action == "qc":
            return _rows(
                seawater.list_qc(store, args.code),
                [
                    ("id", "ID"),
                    ("tested_on", "ON"),
                    ("tester", "BY"),
                    ("salinity_ppt", "PPT"),
                    ("ph", "PH"),
                    ("outcome", "OUTCOME"),
                    ("failures", "FAILURES"),
                ],
            )
        if args.action == "adjust":
            return _one(
                seawater.adjust_batch(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount=args.amount,
                    reason=args.reason,
                    on=args.on,
                    use_salt_stock=not args.no_salt_stock,
                )
            )
        if args.action == "release":
            return _one(seawater.release_batch(store, actor, args.code, on=args.on))
        if args.action == "quarantine":
            return _one(
                seawater.quarantine_batch(store, actor, args.code, reason=args.reason)
            )
        if args.action == "allocate":
            return _one(
                seawater.allocate(
                    store,
                    actor,
                    args.code,
                    args.tank,
                    volume_litres=args.volume_litres,
                    purpose=args.purpose,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "allocations":
            return _rows(
                seawater.list_allocations(
                    store,
                    batch_code=args.batch,
                    tank_code=args.tank,
                    recall_outstanding=args.recall_outstanding,
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("tank_code", "TANK"),
                    ("volume_litres", "LITRES"),
                    ("purpose", "PURPOSE"),
                    ("allocated_on", "ON"),
                    ("recall_flagged", "RECALLED"),
                    ("recall_acknowledged_on", "ACKED"),
                ],
            )
        if args.action == "recall":
            return _one(
                seawater.recall_batch(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "recall-ack":
            return _one(
                seawater.acknowledge_recall(
                    store,
                    actor,
                    args.allocation_id,
                    action=args.action,
                    on=args.on,
                )
            )
        if args.action == "discard":
            return _one(
                seawater.discard_batch(store, actor, args.code, reason=args.reason)
            )
        if args.action == "expire-sweep":
            return _one(seawater.sweep_expired(store, actor, as_of=args.as_of))
        if args.action == "report":
            return _one(
                seawater.seawater_report(
                    store, as_of=args.as_of, within_days=args.within_days
                )
            )
    if command == "training":
        if args.action == "behavior-create":
            return _one(
                training.create_behavior(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    species_code=args.species,
                    cue=args.cue,
                    difficulty=args.difficulty,
                    notes=args.notes,
                )
            )
        if args.action == "behaviors":
            return _rows(
                training.list_behaviors(
                    store,
                    status=args.status,
                    category=args.category,
                    species_code=args.species,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("species_code", "SPECIES"),
                    ("difficulty", "DIFFICULTY"),
                    ("status", "STATUS"),
                    ("live_plans", "LIVE_PLANS"),
                    ("mastered_plans", "MASTERED"),
                ],
            )
        if args.action == "behavior-retire":
            return _one(
                training.retire_behavior(store, actor, args.code, reason=args.reason)
            )
        if args.action == "plan-create":
            return _one(
                training.create_plan(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    behavior_code=args.behavior,
                    trainer_code=args.trainer,
                    steps=args.step or None,
                    criterion_percent=args.criterion_percent,
                    sessions_to_advance=args.sessions_to_advance,
                    session_interval_days=args.session_interval_days,
                    started_on=args.started_on,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                training.list_plans(
                    store,
                    status=args.status,
                    specimen_code=args.specimen,
                    trainer_code=args.trainer,
                    needs_review=args.needs_review,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("behavior_code", "BEHAVIOR"),
                    ("trainer_code", "TRAINER"),
                    ("status", "STATUS"),
                    ("current_step", "STEP"),
                    ("total_steps", "OF"),
                    ("progress_percent", "PROGRESS_%"),
                    ("next_due_on", "NEXT_DUE"),
                    ("needs_review", "REVIEW"),
                ],
            )
        if args.action == "show":
            return _one(training.get_plan(store, args.code, as_of=args.as_of))
        if args.action == "session-record":
            return _one(
                training.record_session(
                    store,
                    actor,
                    args.code,
                    trainer_code=args.trainer,
                    session_on=args.on,
                    start_time=args.start_time,
                    duration_minutes=args.duration_minutes,
                    trials=args.trials,
                    successes=args.successes,
                    outcome=args.outcome,
                    reward_feed_code=args.reward_feed,
                    reward_grams=args.reward_grams,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                training.list_sessions(
                    store,
                    plan_code=args.plan,
                    specimen_code=args.specimen,
                    trainer_code=args.trainer,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("plan_code", "PLAN"),
                    ("specimen_code", "SPECIMEN"),
                    ("session_on", "ON"),
                    ("start_time", "AT"),
                    ("duration_minutes", "MINUTES"),
                    ("trials", "TRIALS"),
                    ("successes", "SUCCESSES"),
                    ("success_percent", "SUCCESS_%"),
                    ("outcome", "OUTCOME"),
                    ("trainer_code", "TRAINER"),
                ],
            )
        if args.action == "status":
            return _one(
                training.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "assign-trainer":
            return _one(
                training.assign_trainer(
                    store, actor, args.code, args.trainer, reason=args.reason
                )
            )
        if args.action == "review":
            return _one(
                training.review_plan(
                    store,
                    actor,
                    args.code,
                    decision=args.decision,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                training.due_plans(
                    store, as_of=args.as_of, within_days=args.within_days
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("behavior_code", "BEHAVIOR"),
                    ("trainer_code", "TRAINER"),
                    ("current_step_title", "STEP"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue_days", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "report":
            return _one(
                training.training_report(store, as_of=args.as_of, days=args.days)
            )
    return None
