"""Census and coral-propagation commands."""

from __future__ import annotations

import argparse

from reefly import (
    census,
    propagation,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    census_cmd = sub.add_parser(
        "census", help="animal census counts and reconciliation"
    )
    census_sub = census_cmd.add_subparsers(dest="action", required=True)
    create = census_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--counter", required=True)
    create.add_argument("--kind", default="routine")
    create.add_argument("--scheduled-on")
    create.add_argument("--tolerance-percent", type=float, default=0.0)
    create.add_argument("--notes", default="")
    listing = census_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--tank")
    listing.add_argument("--counter")
    show = census_sub.add_parser("show")
    show.add_argument("code")
    count = census_sub.add_parser("count")
    count.add_argument("code")
    count.add_argument("--specimen")
    count.add_argument("--line-id", type=int)
    count.add_argument("--counted", type=int, required=True)
    count.add_argument("--counted-by")
    count.add_argument("--method", default="visual")
    count.add_argument("--on")
    count.add_argument("--notes", default="")
    found = census_sub.add_parser("found")
    found.add_argument("code")
    found.add_argument("--species", required=True)
    found.add_argument("--counted", type=int, required=True)
    found.add_argument("--counted-by")
    found.add_argument("--method", default="visual")
    found.add_argument("--on")
    found.add_argument("--notes", default="")
    submit = census_sub.add_parser("submit")
    submit.add_argument("code")
    submit.add_argument("--on")
    reopen = census_sub.add_parser("reopen")
    reopen.add_argument("code")
    reopen.add_argument("--reason", default="")
    resolve = census_sub.add_parser("resolve")
    resolve.add_argument("code")
    resolve.add_argument("--specimen")
    resolve.add_argument("--line-id", type=int)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--resolved-by", required=True)
    resolve.add_argument("--note", required=True)
    resolve.add_argument("--on")
    resolve.add_argument("--new-specimen")
    reconcile = census_sub.add_parser("reconcile")
    reconcile.add_argument("code")
    reconcile.add_argument("--verifier", required=True)
    reconcile.add_argument("--on")
    cancel = census_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    variances = census_sub.add_parser("variances")
    variances.add_argument("--as-of")
    variances.add_argument("--threatened-only", action="store_true")
    due = census_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--interval-days", type=int, default=90)
    report = census_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=365)

    coral_cmd = sub.add_parser(
        "coral", help="coral propagation: colonies, frags, grow-out"
    )
    coral_sub = coral_cmd.add_subparsers(dest="action", required=True)
    colony_create = coral_sub.add_parser("colony-create")
    colony_create.add_argument("code")
    colony_create.add_argument("--specimen", required=True)
    colony_create.add_argument("--growth-form", required=True)
    colony_create.add_argument("--max-frags", type=int, default=20)
    colony_create.add_argument("--recovery-days", type=int, default=90)
    colony_create.add_argument("--health", default="stable")
    colony_create.add_argument("--enrolled-on")
    colony_create.add_argument("--notes", default="")
    colonies = coral_sub.add_parser("colonies")
    colonies.add_argument("--status")
    colonies.add_argument("--species")
    colonies.add_argument("--cuttable-only", action="store_true")
    colonies.add_argument("--as-of")
    colony_show = coral_sub.add_parser("colony-show")
    colony_show.add_argument("code")
    colony_show.add_argument("--as-of")
    colony_health = coral_sub.add_parser("colony-health")
    colony_health.add_argument("code")
    colony_health.add_argument("--health", required=True)
    colony_health.add_argument("--assessed-by", required=True)
    colony_health.add_argument("--on")
    colony_health.add_argument("--notes", default="")
    colony_retire = coral_sub.add_parser("colony-retire")
    colony_retire.add_argument("code")
    colony_retire.add_argument("--reason", required=True)
    cut = coral_sub.add_parser("cut")
    cut.add_argument("code")
    cut.add_argument("--colony", required=True)
    cut.add_argument("--keeper", required=True)
    cut.add_argument("--grow-out-tank", required=True)
    cut.add_argument("--frags", type=int, required=True)
    cut.add_argument("--method", default="bone-cutters")
    cut.add_argument("--plug-type", default="ceramic-plug")
    cut.add_argument("--on")
    cut.add_argument("--healing-days", type=int, default=21)
    cut.add_argument("--ready-size-cm", type=float, default=3.0)
    cut.add_argument("--initial-size-cm", type=float, default=2.0)
    cut.add_argument("--notes", default="")
    batches = coral_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--colony")
    batches.add_argument("--tank")
    batches.add_argument("--as-of")
    batch_show = coral_sub.add_parser("batch-show")
    batch_show.add_argument("code")
    batch_show.add_argument("--as-of")
    frags = coral_sub.add_parser("frags")
    frags.add_argument("--batch")
    frags.add_argument("--status")
    frags.add_argument("--tank")
    frags.add_argument("--species")
    frags.add_argument("--as-of")
    frag_show = coral_sub.add_parser("frag-show")
    frag_show.add_argument("frag_id", type=int)
    frag_show.add_argument("--as-of")
    observe = coral_sub.add_parser("observe")
    observe.add_argument("frag_id", type=int)
    observe.add_argument("--keeper", required=True)
    observe.add_argument("--size-cm", type=float, required=True)
    observe.add_argument("--polyp-extension", type=int, default=3)
    observe.add_argument("--tissue-loss-percent", type=float, default=0.0)
    observe.add_argument("--algae-percent", type=float, default=0.0)
    observe.add_argument("--health", default="stable")
    observe.add_argument("--on")
    observe.add_argument("--notes", default="")
    ready = coral_sub.add_parser("ready")
    ready.add_argument("--batch")
    ready.add_argument("--frag-id", type=int)
    ready.add_argument("--as-of")
    dispose = coral_sub.add_parser("dispose")
    dispose.add_argument("frag_id", type=int)
    dispose.add_argument("--disposition", required=True)
    dispose.add_argument("--keeper", required=True)
    dispose.add_argument("--on")
    dispose.add_argument("--price")
    dispose.add_argument("--recipient", default="")
    dispose.add_argument("--reason", default="")
    due = coral_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--interval-days", type=int, default=14)
    report = coral_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=365)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "census":
        if args.action == "create":
            return _one(
                census.create_session(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    counter_code=args.counter,
                    kind=args.kind,
                    scheduled_on=args.scheduled_on,
                    tolerance_percent=args.tolerance_percent,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                census.list_sessions(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    counter_code=args.counter,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("counter_code", "COUNTER"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("scheduled_on", "SCHEDULED"),
                    ("expected_animals", "EXPECTED"),
                    ("counted_animals", "COUNTED"),
                    ("variance_lines", "VARIANCES"),
                    ("accuracy_percent", "ACCURACY_%"),
                ],
            )
        if args.action == "show":
            return _one(census.get_session(store, args.code))
        if args.action == "count":
            return _one(
                census.record_count(
                    store,
                    actor,
                    args.code,
                    specimen_code=args.specimen,
                    line_id=args.line_id,
                    counted_quantity=args.counted,
                    counted_by=args.counted_by,
                    method=args.method,
                    counted_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "found":
            return _one(
                census.record_found(
                    store,
                    actor,
                    args.code,
                    species_code=args.species,
                    counted_quantity=args.counted,
                    counted_by=args.counted_by,
                    method=args.method,
                    counted_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "submit":
            return _one(
                census.submit_session(store, actor, args.code, submitted_on=args.on)
            )
        if args.action == "reopen":
            return _one(
                census.reopen_session(store, actor, args.code, reason=args.reason)
            )
        if args.action == "resolve":
            return _one(
                census.resolve_line(
                    store,
                    actor,
                    args.code,
                    specimen_code=args.specimen,
                    line_id=args.line_id,
                    resolution=args.resolution,
                    resolved_by=args.resolved_by,
                    note=args.note,
                    resolved_on=args.on,
                    new_specimen_code=args.new_specimen,
                )
            )
        if args.action == "reconcile":
            return _one(
                census.reconcile_session(
                    store,
                    actor,
                    args.code,
                    verifier_code=args.verifier,
                    reconciled_on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                census.cancel_session(store, actor, args.code, reason=args.reason)
            )
        if args.action == "variances":
            return _rows(
                census.list_variances(
                    store, as_of=args.as_of, threatened_only=args.threatened_only
                ),
                [
                    ("session_code", "CENSUS"),
                    ("tank_code", "TANK"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("expected_quantity", "EXPECTED"),
                    ("counted_quantity", "COUNTED"),
                    ("variance", "VARIANCE"),
                    ("threatened", "THREATENED"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "due":
            return _rows(
                census.due_census(
                    store, as_of=args.as_of, interval_days=args.interval_days
                ),
                [
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("animals", "ANIMALS"),
                    ("threatened_animals", "THREATENED"),
                    ("last_reconciled_on", "LAST_RECONCILED"),
                    ("overdue_days", "OVERDUE_DAYS"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(census.census_report(store, as_of=args.as_of, days=args.days))
    if command == "coral":
        if args.action == "colony-create":
            return _one(
                propagation.create_colony(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    growth_form=args.growth_form,
                    max_frags_per_cutting=args.max_frags,
                    recovery_days=args.recovery_days,
                    health=args.health,
                    enrolled_on=args.enrolled_on,
                    notes=args.notes,
                )
            )
        if args.action == "colonies":
            return _rows(
                propagation.list_colonies(
                    store,
                    status=args.status,
                    species_code=args.species,
                    cuttable_only=args.cuttable_only,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("growth_form", "FORM"),
                    ("health", "HEALTH"),
                    ("status", "STATUS"),
                    ("cuttable", "CUTTABLE"),
                    ("next_cut_on", "NEXT_CUT"),
                    ("frags_cut", "FRAGS"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "colony-show":
            return _one(propagation.get_colony(store, args.code, as_of=args.as_of))
        if args.action == "colony-health":
            return _one(
                propagation.set_colony_health(
                    store,
                    actor,
                    args.code,
                    health=args.health,
                    assessed_by=args.assessed_by,
                    assessed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "colony-retire":
            return _one(
                propagation.retire_colony(store, actor, args.code, reason=args.reason)
            )
        if args.action == "cut":
            return _one(
                propagation.cut_batch(
                    store,
                    actor,
                    code=args.code,
                    colony_code=args.colony,
                    keeper_code=args.keeper,
                    grow_out_tank_code=args.grow_out_tank,
                    frag_count=args.frags,
                    method=args.method,
                    plug_type=args.plug_type,
                    cut_on=args.on,
                    healing_days=args.healing_days,
                    ready_size_cm=args.ready_size_cm,
                    initial_size_cm=args.initial_size_cm,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                propagation.list_batches(
                    store,
                    status=args.status,
                    colony_code=args.colony,
                    tank_code=args.tank,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("colony_code", "COLONY"),
                    ("species_code", "SPECIES"),
                    ("grow_out_tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("cut_on", "CUT"),
                    ("healed_on", "HEALED"),
                    ("frags", "FRAGS"),
                    ("ready", "READY"),
                    ("live", "LIVE"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "batch-show":
            return _one(propagation.get_batch(store, args.code, as_of=args.as_of))
        if args.action == "frags":
            return _rows(
                propagation.list_frags(
                    store,
                    batch_code=args.batch,
                    status=args.status,
                    tank_code=args.tank,
                    species_code=args.species,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("label", "LABEL"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("current_size_cm", "SIZE_CM"),
                    ("last_health", "HEALTH"),
                    ("growth_mm_per_month", "GROWTH_MM_MO"),
                    ("ready_eligible", "ELIGIBLE"),
                ],
            )
        if args.action == "frag-show":
            return _one(propagation.get_frag(store, args.frag_id, as_of=args.as_of))
        if args.action == "observe":
            return _one(
                propagation.record_observation(
                    store,
                    actor,
                    args.frag_id,
                    keeper_code=args.keeper,
                    size_cm=args.size_cm,
                    polyp_extension=args.polyp_extension,
                    tissue_loss_percent=args.tissue_loss_percent,
                    algae_percent=args.algae_percent,
                    health=args.health,
                    observed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "ready":
            return _one(
                propagation.mark_ready(
                    store,
                    actor,
                    batch_code=args.batch,
                    frag_id=args.frag_id,
                    as_of=args.as_of,
                )
            )
        if args.action == "dispose":
            return _one(
                propagation.dispose_frag(
                    store,
                    actor,
                    args.frag_id,
                    disposition=args.disposition,
                    keeper_code=args.keeper,
                    disposed_on=args.on,
                    price=args.price,
                    recipient=args.recipient,
                    reason=args.reason,
                )
            )
        if args.action == "due":
            return _rows(
                propagation.due_observations(
                    store, as_of=args.as_of, interval_days=args.interval_days
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("label", "LABEL"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("last_observed_on", "LAST_OBSERVED"),
                    ("overdue_days", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "report":
            return _one(
                propagation.propagation_report(store, as_of=args.as_of, days=args.days)
            )
    return None
