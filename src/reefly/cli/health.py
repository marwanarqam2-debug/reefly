"""Animal health commands: checks, preventive, acclimation,
growth, identification marks and anesthesia.

Split out of ``care.py`` when the health-check surface outgrew the
1,000-line CLI area guard; the command names are unchanged.
"""

from __future__ import annotations

import argparse

from reefly import (
    acclimation,
    anesthesia,
    growth,
    health,
    identification,
    preventive,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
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

    an_plan = hl_sub.add_parser("anesthesia-plan")
    an_plan.add_argument("--specimen", required=True)
    an_plan.add_argument("--agent", required=True)
    an_plan.add_argument("--dose-rate", type=float, required=True)
    an_plan.add_argument("--purpose", required=True)
    an_plan.add_argument("--planned-on")
    an_plan.add_argument("--bath-litres", type=float)
    an_plan.add_argument("--weight-kg", type=float)
    an_plan.add_argument("--required-fast-hours", type=float, default=24.0)
    an_plan.add_argument("--fasted-hours", type=float, default=0.0)
    an_plan.add_argument("--emergency", action="store_true")
    an_plan.add_argument("--emergency-reason", default="")
    an_plan.add_argument("--health-check-id", type=int)
    an_plan.add_argument("--notes", default="")
    an_list = hl_sub.add_parser("anesthesia-list")
    an_list.add_argument("--specimen")
    an_list.add_argument("--status")
    an_list.add_argument("--agent")
    an_show = hl_sub.add_parser("anesthesia-show")
    an_show.add_argument("event_id", type=int)
    an_approve = hl_sub.add_parser("anesthesia-approve")
    an_approve.add_argument("event_id", type=int)
    an_approve.add_argument("--approver", required=True)
    an_start = hl_sub.add_parser("anesthesia-start")
    an_start.add_argument("event_id", type=int)
    an_start.add_argument("--on")
    an_start.add_argument("--fasted-hours", type=float)
    an_vitals = hl_sub.add_parser("anesthesia-vitals")
    an_vitals.add_argument("event_id", type=int)
    an_vitals.add_argument("--elapsed-minutes", type=int, required=True)
    an_vitals.add_argument("--heart-rate", type=float)
    an_vitals.add_argument("--opercular-rate", type=float)
    an_vitals.add_argument("--reflex-score", type=int)
    an_vitals.add_argument("--notes", default="")
    an_vitals_list = hl_sub.add_parser("anesthesia-vitals-list")
    an_vitals_list.add_argument("event_id", type=int)
    an_recover = hl_sub.add_parser("anesthesia-recover")
    an_recover.add_argument("event_id", type=int)
    an_review = hl_sub.add_parser("anesthesia-review-adverse")
    an_review.add_argument("event_id", type=int)
    an_review.add_argument("--review", required=True)
    an_review.add_argument("--reviewer", required=True)
    an_complete = hl_sub.add_parser("anesthesia-complete")
    an_complete.add_argument("event_id", type=int)
    an_complete.add_argument("--recovery-score", type=int, required=True)
    an_complete.add_argument("--on")
    an_complete.add_argument("--observation-note", default="")
    an_cancel = hl_sub.add_parser("anesthesia-cancel")
    an_cancel.add_argument("event_id", type=int)
    an_cancel.add_argument("--reason", required=True)
    an_due = hl_sub.add_parser("anesthesia-due")
    an_due.add_argument("--as-of")
    an_report = hl_sub.add_parser("anesthesia-report")
    an_report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command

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
        if args.action == "anesthesia-plan":
            return _one(
                anesthesia.plan_event(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    agent=args.agent,
                    dose_rate=args.dose_rate,
                    purpose=args.purpose,
                    planned_on=args.planned_on,
                    bath_litres=args.bath_litres,
                    weight_kg=args.weight_kg,
                    required_fast_hours=args.required_fast_hours,
                    fasted_hours=args.fasted_hours,
                    emergency=args.emergency,
                    emergency_reason=args.emergency_reason,
                    health_check_id=args.health_check_id,
                    notes=args.notes,
                )
            )
        if args.action == "anesthesia-list":
            return _rows(
                anesthesia.list_events(
                    store,
                    specimen_code=args.specimen,
                    status=args.status,
                    agent=args.agent,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("agent", "AGENT"),
                    ("total_dose_mg", "DOSE_MG"),
                    ("purpose", "PURPOSE"),
                    ("status", "STATUS"),
                    ("planned_on", "PLANNED"),
                    ("adverse_open", "ADVERSE"),
                ],
            )
        if args.action == "anesthesia-show":
            return _one(anesthesia.get_event(store, args.event_id))
        if args.action == "anesthesia-approve":
            return _one(
                anesthesia.approve_event(
                    store, actor, args.event_id, approver=args.approver
                )
            )
        if args.action == "anesthesia-start":
            return _one(
                anesthesia.start_event(
                    store,
                    actor,
                    args.event_id,
                    on=args.on,
                    fasted_hours=args.fasted_hours,
                )
            )
        if args.action == "anesthesia-vitals":
            return _one(
                anesthesia.record_vitals(
                    store,
                    actor,
                    args.event_id,
                    elapsed_minutes=args.elapsed_minutes,
                    heart_rate_bpm=args.heart_rate,
                    opercular_rate=args.opercular_rate,
                    reflex_score=args.reflex_score,
                    notes=args.notes,
                )
            )
        if args.action == "anesthesia-vitals-list":
            return _rows(
                anesthesia.list_vitals(store, args.event_id),
                [
                    ("elapsed_minutes", "ELAPSED_MIN"),
                    ("heart_rate_bpm", "HR_BPM"),
                    ("opercular_rate", "OPERCULAR"),
                    ("reflex_score", "REFLEX"),
                    ("adverse", "ADVERSE"),
                ],
            )
        if args.action == "anesthesia-recover":
            return _one(anesthesia.begin_recovery(store, actor, args.event_id))
        if args.action == "anesthesia-review-adverse":
            return _one(
                anesthesia.review_adverse(
                    store,
                    actor,
                    args.event_id,
                    review=args.review,
                    reviewer=args.reviewer,
                )
            )
        if args.action == "anesthesia-complete":
            return _one(
                anesthesia.complete_event(
                    store,
                    actor,
                    args.event_id,
                    recovery_score=args.recovery_score,
                    on=args.on,
                    observation_note=args.observation_note,
                )
            )
        if args.action == "anesthesia-cancel":
            return _one(
                anesthesia.cancel_event(store, actor, args.event_id, reason=args.reason)
            )
        if args.action == "anesthesia-due":
            return _one(anesthesia.anesthesia_due(store, as_of=args.as_of))
        if args.action == "anesthesia-report":
            return _one(anesthesia.anesthesia_report(store, as_of=args.as_of))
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
    return None
