"""Lighting and animal-welfare commands."""

from __future__ import annotations

import argparse

from reefly import (
    lighting,
    welfare,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    lighting_cmd = sub.add_parser("lighting", help="lighting and photoperiod")
    lighting_sub = lighting_cmd.add_subparsers(dest="action", required=True)
    create = lighting_sub.add_parser("fixture-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="led")
    create.add_argument("--wattage", type=float, required=True)
    create.add_argument("--par", type=float, required=True)
    create.add_argument("--kelvin", type=int, default=10000)
    create.add_argument("--installed-on")
    create.add_argument("--lamp-life-hours", type=float)
    create.add_argument("--notes", default="")
    fixtures = lighting_sub.add_parser("fixtures")
    fixtures.add_argument("--tank")
    fixtures.add_argument("--status")
    fixtures.add_argument("--kind")
    fixtures.add_argument("--lamp-due", action="store_true")
    show = lighting_sub.add_parser("fixture")
    show.add_argument("code")
    status = lighting_sub.add_parser("fixture-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    log_hours = lighting_sub.add_parser("log-hours")
    log_hours.add_argument("code")
    log_hours.add_argument("--hours", type=float, required=True)
    log_hours.add_argument("--on")
    replace = lighting_sub.add_parser("replace-lamp")
    replace.add_argument("code")
    replace.add_argument("--on")
    replace.add_argument("--reason", default="scheduled")
    replace.add_argument("--cost", default="0")
    replace.add_argument("--notes", default="")
    replacements = lighting_sub.add_parser("replacements")
    replacements.add_argument("--fixture")
    replacements.add_argument("--limit", type=int, default=100)
    schedule = lighting_sub.add_parser("schedule-create")
    schedule.add_argument("--tank", required=True)
    schedule.add_argument("--name", required=True)
    schedule.add_argument("--lights-on", required=True)
    schedule.add_argument("--lights-off", required=True)
    schedule.add_argument("--ramp-minutes", type=int, default=30)
    schedule.add_argument("--peak-percent", type=float, default=100.0)
    schedule.add_argument("--moonlight-percent", type=float, default=0.0)
    schedule.add_argument("--seasonal", action="store_true")
    schedule.add_argument("--no-activate", action="store_true")
    schedule.add_argument("--effective-from")
    schedule.add_argument("--notes", default="")
    schedules = lighting_sub.add_parser("schedules")
    schedules.add_argument("--tank")
    schedules.add_argument("--active", action="store_true", dest="active_only")
    for verb in ("schedule-activate", "schedule-deactivate"):
        cmd = lighting_sub.add_parser(verb)
        cmd.add_argument("schedule_id", type=int)
    reading = lighting_sub.add_parser("reading")
    reading.add_argument("--tank", required=True)
    reading.add_argument("--par", type=float, required=True)
    reading.add_argument("--fixture")
    reading.add_argument("--depth-cm", type=float, default=0.0)
    reading.add_argument("--position", default="")
    reading.add_argument("--on")
    reading.add_argument("--notes", default="")
    readings = lighting_sub.add_parser("readings")
    readings.add_argument("--tank")
    readings.add_argument("--from", dest="date_from")
    readings.add_argument("--to", dest="date_to")
    readings.add_argument("--limit", type=int, default=100)
    need = lighting_sub.add_parser("species-need")
    need.add_argument("species")
    need.add_argument("--par-min", type=float, required=True)
    need.add_argument("--par-max", type=float, required=True)
    need.add_argument("--photoperiod-min", type=float, required=True)
    need.add_argument("--photoperiod-max", type=float, required=True)
    need.add_argument("--notes", default="")
    lighting_sub.add_parser("species-needs")
    audit = lighting_sub.add_parser("audit")
    audit.add_argument("tank")
    audit.add_argument("--depth-cm", type=float, default=50.0)
    audit.add_argument("--on")
    report = lighting_sub.add_parser("report")
    report.add_argument("--as-of")

    welfare_cmd = sub.add_parser("welfare", help="animal welfare")
    welfare_sub = welfare_cmd.add_subparsers(dest="action", required=True)
    observe = welfare_sub.add_parser("observe")
    observe.add_argument("specimen")
    observe.add_argument("--behavior", required=True)
    observe.add_argument("--duration-minutes", type=float, default=0.0)
    observe.add_argument("--intensity", type=int, default=3)
    observe.add_argument("--context", default="")
    observe.add_argument("--on")
    observe.add_argument("--notes", default="")
    observations = welfare_sub.add_parser("observations")
    observations.add_argument("--specimen")
    observations.add_argument("--behavior")
    observations.add_argument("--from", dest="date_from")
    observations.add_argument("--to", dest="date_to")
    observations.add_argument("--limit", type=int, default=100)
    summary = welfare_sub.add_parser("behavior-summary")
    summary.add_argument("specimen")
    summary.add_argument("--days", type=int, default=30)
    summary.add_argument("--as-of")
    item = welfare_sub.add_parser("item-create")
    item.add_argument("code")
    item.add_argument("--name", required=True)
    item.add_argument("--kind", required=True)
    item.add_argument("--tank")
    item.add_argument("--rotation-days", type=int, default=14)
    item.add_argument("--introduced-on")
    item.add_argument("--notes", default="")
    items = welfare_sub.add_parser("items")
    items.add_argument("--tank")
    items.add_argument("--status")
    items.add_argument("--rotation-due", action="store_true")
    items.add_argument("--as-of")
    rotate = welfare_sub.add_parser("item-rotate")
    rotate.add_argument("code")
    rotate.add_argument("--on")
    rotate.add_argument("--tank")
    item_status = welfare_sub.add_parser("item-status")
    item_status.add_argument("code")
    item_status.add_argument("status")
    item_status.add_argument("--reason", default="")
    session = welfare_sub.add_parser("session")
    session.add_argument("--item", required=True)
    session.add_argument("--engagement", type=int, required=True)
    session.add_argument("--specimen")
    session.add_argument("--tank")
    session.add_argument("--duration-minutes", type=float, default=0.0)
    session.add_argument("--outcome", default="engaged")
    session.add_argument("--on")
    session.add_argument("--notes", default="")
    sessions = welfare_sub.add_parser("sessions")
    sessions.add_argument("--item")
    sessions.add_argument("--specimen")
    sessions.add_argument("--limit", type=int, default=100)
    assess = welfare_sub.add_parser("assess")
    assess.add_argument("specimen")
    assess.add_argument("--nutrition", type=int, required=True)
    assess.add_argument("--environment", type=int, required=True)
    assess.add_argument("--health", type=int, required=True)
    assess.add_argument("--behavior", type=int, required=True)
    assess.add_argument("--mental-state", type=int, required=True)
    assess.add_argument("--on")
    assess.add_argument("--owner", default="")
    assess.add_argument("--notes", default="")
    assessments = welfare_sub.add_parser("assessments")
    assessments.add_argument("--specimen")
    assessments.add_argument("--grade")
    assessments.add_argument("--limit", type=int, default=100)
    overdue = welfare_sub.add_parser("overdue-assessments")
    overdue.add_argument("--as-of")
    action = welfare_sub.add_parser("action-add")
    action.add_argument("--specimen", required=True)
    action.add_argument("--title", required=True)
    action.add_argument("--due-on", required=True)
    action.add_argument("--owner", default="")
    action.add_argument("--notes", default="")
    actions = welfare_sub.add_parser("actions")
    actions.add_argument("--specimen")
    actions.add_argument("--status")
    actions.add_argument("--overdue", action="store_true", dest="overdue_only")
    actions.add_argument("--as-of")
    for verb in ("action-done", "action-cancel"):
        cmd = welfare_sub.add_parser(verb)
        cmd.add_argument("action_id", type=int)
        cmd.add_argument("--on")
        cmd.add_argument("--notes", default="")
    profile = welfare_sub.add_parser("profile-create")
    profile.add_argument("code")
    profile.add_argument("--name", required=True)
    profile.add_argument("--species")
    profile.add_argument("--group-label", default="")
    profile.add_argument("--weights")
    profile.add_argument("--interval-days", type=int, default=30)
    profile.add_argument("--notes", default="")
    profiles = welfare_sub.add_parser("profile-list")
    profiles.add_argument("--status")
    profiles.add_argument("--species")
    profile_show = welfare_sub.add_parser("profile-show")
    profile_show.add_argument("code")
    profile_retire = welfare_sub.add_parser("profile-retire")
    profile_retire.add_argument("code")
    profile_retire.add_argument("--reason", default="")
    indicator = welfare_sub.add_parser("indicator-assess")
    indicator.add_argument("code")
    indicator.add_argument("--profile", required=True)
    indicator.add_argument("--assessor", required=True)
    indicator.add_argument("--specimen")
    indicator.add_argument("--species")
    indicator.add_argument("--tank")
    indicator.add_argument("--body-condition", type=int, required=True)
    indicator.add_argument("--behaviour", type=int, required=True)
    indicator.add_argument("--appetite", type=int, required=True)
    indicator.add_argument("--social-interaction", type=int, required=True)
    indicator.add_argument("--environment-use", type=int, required=True)
    indicator.add_argument("--on")
    indicator.add_argument("--supersedes")
    indicator.add_argument("--plan-owner")
    indicator.add_argument("--plan-due-days", type=int)
    indicator.add_argument("--required-actions", default="")
    indicator.add_argument("--notes", default="")
    indicator_list = welfare_sub.add_parser("indicator-assessments")
    indicator_list.add_argument("--profile")
    indicator_list.add_argument("--specimen")
    indicator_list.add_argument("--band")
    indicator_list.add_argument(
        "--current-only", action="store_true", dest="current_only"
    )
    indicator_list.add_argument("--limit", type=int, default=100)
    indicator_show = welfare_sub.add_parser("indicator-show")
    indicator_show.add_argument("code")
    plans = welfare_sub.add_parser("plan-list")
    plans.add_argument("--status")
    plans.add_argument("--owner")
    plans.add_argument("--overdue", action="store_true", dest="overdue_only")
    plans.add_argument("--as-of")
    plan_show = welfare_sub.add_parser("plan-show")
    plan_show.add_argument("code")
    plan_show.add_argument("--as-of")
    plan_status = welfare_sub.add_parser("plan-status")
    plan_status.add_argument("code")
    plan_status.add_argument("--status", required=True)
    plan_status.add_argument("--outcome", default="")
    plan_status.add_argument("--reason", default="")
    plan_status.add_argument("--on")
    plan_assign = welfare_sub.add_parser("plan-assign")
    plan_assign.add_argument("code")
    plan_assign.add_argument("--owner", required=True)
    due = welfare_sub.add_parser("due")
    due.add_argument("--as-of")
    report = welfare_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "lighting":
        if args.action == "fixture-create":
            return _one(
                lighting.create_fixture(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    kind=args.kind,
                    wattage=args.wattage,
                    par_at_surface=args.par,
                    kelvin=args.kelvin,
                    installed_on=args.installed_on,
                    lamp_life_hours=args.lamp_life_hours,
                    notes=args.notes,
                )
            )
        if args.action == "fixtures":
            return _rows(
                lighting.list_fixtures(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    kind=args.kind,
                    lamp_due=args.lamp_due,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("wattage", "WATTS"),
                    ("effective_par", "PAR"),
                    ("status", "STATUS"),
                    ("lamp_state", "LAMP"),
                    ("life_used_percent", "LIFE_%"),
                ],
            )
        if args.action == "fixture":
            return _one(lighting.get_fixture(store, args.code))
        if args.action == "fixture-status":
            return _one(
                lighting.set_fixture_status(
                    store, actor, args.code, status=args.status, reason=args.reason
                )
            )
        if args.action == "log-hours":
            return _one(
                lighting.log_fixture_hours(
                    store, actor, args.code, hours=args.hours, on=args.on
                )
            )
        if args.action == "replace-lamp":
            return _one(
                lighting.replace_lamp(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    reason=args.reason,
                    cost_cents=args.cost,
                    notes=args.notes,
                )
            )
        if args.action == "replacements":
            return _rows(
                lighting.list_lamp_replacements(
                    store, fixture_code=args.fixture, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("fixture_code", "FIXTURE"),
                    ("replaced_on", "ON"),
                    ("hours_at_replacement", "HOURS"),
                    ("reason", "REASON"),
                    ("cost_cents", "COST_CENTS"),
                ],
            )
        if args.action == "schedule-create":
            return _one(
                lighting.create_schedule(
                    store,
                    actor,
                    tank_code=args.tank,
                    name=args.name,
                    lights_on=args.lights_on,
                    lights_off=args.lights_off,
                    ramp_minutes=args.ramp_minutes,
                    peak_percent=args.peak_percent,
                    moonlight_percent=args.moonlight_percent,
                    seasonal=args.seasonal,
                    activate=not args.no_activate,
                    effective_from=args.effective_from,
                    notes=args.notes,
                )
            )
        if args.action == "schedules":
            return _rows(
                lighting.list_schedules(
                    store, tank_code=args.tank, active_only=args.active_only
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("name", "NAME"),
                    ("lights_on", "ON"),
                    ("lights_off", "OFF"),
                    ("photoperiod_hours", "PHOTO_H"),
                    ("peak_percent", "PEAK_%"),
                    ("active", "ACTIVE"),
                ],
            )
        if args.action in ("schedule-activate", "schedule-deactivate"):
            return _one(
                lighting.set_schedule_active(
                    store,
                    actor,
                    args.schedule_id,
                    active=args.action == "schedule-activate",
                )
            )
        if args.action == "reading":
            return _one(
                lighting.record_reading(
                    store,
                    actor,
                    tank_code=args.tank,
                    par=args.par,
                    fixture_code=args.fixture,
                    depth_cm=args.depth_cm,
                    position=args.position,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                lighting.list_readings(
                    store,
                    tank_code=args.tank,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("measured_on", "ON"),
                    ("par", "PAR"),
                    ("depth_cm", "DEPTH_CM"),
                    ("position", "POSITION"),
                ],
            )
        if args.action == "species-need":
            return _one(
                lighting.set_species_need(
                    store,
                    actor,
                    species_code=args.species,
                    par_min=args.par_min,
                    par_max=args.par_max,
                    photoperiod_min_hours=args.photoperiod_min,
                    photoperiod_max_hours=args.photoperiod_max,
                    notes=args.notes,
                )
            )
        if args.action == "species-needs":
            return _rows(
                lighting.list_species_needs(store),
                [
                    ("species_code", "SPECIES"),
                    ("common_name", "NAME"),
                    ("par_min", "PAR_MIN"),
                    ("par_max", "PAR_MAX"),
                    ("photoperiod_min_hours", "PHOTO_MIN"),
                    ("photoperiod_max_hours", "PHOTO_MAX"),
                ],
            )
        if args.action == "audit":
            return _one(
                lighting.tank_light_audit(
                    store, args.tank, depth_cm=args.depth_cm, on=args.on
                )
            )
        if args.action == "report":
            return _one(lighting.lighting_report(store, as_of=args.as_of))
    if command == "welfare":
        if args.action == "observe":
            return _one(
                welfare.record_observation(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    behavior=args.behavior,
                    duration_minutes=args.duration_minutes,
                    intensity=args.intensity,
                    context=args.context,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "observations":
            return _rows(
                welfare.list_observations(
                    store,
                    specimen_code=args.specimen,
                    behavior=args.behavior,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("observed_on", "ON"),
                    ("behavior", "BEHAVIOR"),
                    ("duration_minutes", "MINUTES"),
                    ("intensity", "INTENSITY"),
                ],
            )
        if args.action == "behavior-summary":
            return _one(
                welfare.behavior_summary(
                    store, args.specimen, days=args.days, as_of=args.as_of
                )
            )
        if args.action == "item-create":
            return _one(
                welfare.create_item(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    tank_code=args.tank,
                    rotation_days=args.rotation_days,
                    introduced_on=args.introduced_on,
                    notes=args.notes,
                )
            )
        if args.action == "items":
            return _rows(
                welfare.list_items(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    rotation_due=args.rotation_due,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("next_rotation_on", "ROTATE_BY"),
                    ("rotation_due", "DUE"),
                    ("avg_engagement", "ENGAGEMENT"),
                ],
            )
        if args.action == "item-rotate":
            return _one(
                welfare.rotate_item(
                    store, actor, args.code, on=args.on, tank_code=args.tank
                )
            )
        if args.action == "item-status":
            return _one(
                welfare.set_item_status(
                    store, actor, args.code, status=args.status, reason=args.reason
                )
            )
        if args.action == "session":
            return _one(
                welfare.record_session(
                    store,
                    actor,
                    item_code=args.item,
                    engagement=args.engagement,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                    duration_minutes=args.duration_minutes,
                    outcome=args.outcome,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                welfare.list_sessions(
                    store,
                    item_code=args.item,
                    specimen_code=args.specimen,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("item_code", "ITEM"),
                    ("specimen_code", "SPECIMEN"),
                    ("session_on", "ON"),
                    ("engagement", "ENGAGEMENT"),
                    ("outcome", "OUTCOME"),
                ],
            )
        if args.action == "assess":
            return _one(
                welfare.assess_welfare(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    nutrition=args.nutrition,
                    environment=args.environment,
                    health=args.health,
                    behavior=args.behavior,
                    mental_state=args.mental_state,
                    on=args.on,
                    notes=args.notes,
                    action_owner=args.owner,
                )
            )
        if args.action == "assessments":
            return _rows(
                welfare.list_assessments(
                    store,
                    specimen_code=args.specimen,
                    grade=args.grade,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("assessed_on", "ON"),
                    ("overall", "OVERALL"),
                    ("grade", "GRADE"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "overdue-assessments":
            return _rows(
                welfare.overdue_assessments(store, as_of=args.as_of),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("last_grade", "GRADE"),
                    ("next_due_on", "NEXT_DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "action-add":
            return _one(
                welfare.add_action(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    title=args.title,
                    due_on=args.due_on,
                    owner=args.owner,
                    notes=args.notes,
                )
            )
        if args.action == "actions":
            return _rows(
                welfare.list_actions(
                    store,
                    specimen_code=args.specimen,
                    status=args.status,
                    overdue_only=args.overdue_only,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("title", "TITLE"),
                    ("owner", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action in ("action-done", "action-cancel"):
            return _one(
                welfare.set_action_status(
                    store,
                    actor,
                    args.action_id,
                    status="done" if args.action == "action-done" else "cancelled",
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "profile-create":
            return _one(
                welfare.create_profile(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    species_code=args.species,
                    group_label=args.group_label,
                    weights=args.weights,
                    assessment_interval_days=args.interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "profile-list":
            return _rows(
                welfare.list_profiles(
                    store, status=args.status, species_code=args.species
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("species_code", "SPECIES"),
                    ("group_label", "GROUP"),
                    ("assessment_interval_days", "INTERVAL_D"),
                    ("status", "STATUS"),
                    ("assessments", "ASSESSMENTS"),
                ],
            )
        if args.action == "profile-show":
            return _one(welfare.get_profile(store, args.code))
        if args.action == "profile-retire":
            return _one(
                welfare.retire_profile(store, actor, args.code, reason=args.reason)
            )
        if args.action == "indicator-assess":
            return _one(
                welfare.record_indicator_assessment(
                    store,
                    actor,
                    code=args.code,
                    profile_code=args.profile,
                    assessor_code=args.assessor,
                    body_condition=args.body_condition,
                    behaviour=args.behaviour,
                    appetite=args.appetite,
                    social_interaction=args.social_interaction,
                    environment_use=args.environment_use,
                    subject_kind="group" if args.species or args.tank else "specimen",
                    specimen_code=args.specimen,
                    species_code=args.species,
                    tank_code=args.tank,
                    on=args.on,
                    supersedes_code=args.supersedes,
                    plan_owner_code=args.plan_owner,
                    plan_due_days=args.plan_due_days,
                    required_actions=args.required_actions,
                    notes=args.notes,
                )
            )
        if args.action == "indicator-assessments":
            return _rows(
                welfare.list_indicator_assessments(
                    store,
                    profile_code=args.profile,
                    specimen_code=args.specimen,
                    band=args.band,
                    include_superseded=not args.current_only,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("profile_code", "PROFILE"),
                    ("subject_label", "SUBJECT"),
                    ("assessed_on", "ON"),
                    ("assessor_code", "ASSESSOR"),
                    ("weighted_score", "SCORE"),
                    ("band", "BAND"),
                    ("superseded_by_code", "SUPERSEDED_BY"),
                ],
            )
        if args.action == "indicator-show":
            return _one(welfare.get_indicator_assessment(store, args.code))
        if args.action == "plan-list":
            return _rows(
                welfare.list_action_plans(
                    store,
                    status=args.status,
                    owner_code=args.owner,
                    overdue_only=args.overdue_only,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("subject_label", "SUBJECT"),
                    ("owner_code", "OWNER"),
                    ("status", "STATUS"),
                    ("due_on", "DUE"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "plan-show":
            return _one(welfare.get_action_plan(store, args.code, as_of=args.as_of))
        if args.action == "plan-status":
            return _one(
                welfare.set_action_plan_status(
                    store,
                    actor,
                    args.code,
                    status=args.status,
                    outcome=args.outcome,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "plan-assign":
            return _one(
                welfare.assign_action_plan(
                    store, actor, args.code, owner_code=args.owner
                )
            )
        if args.action == "due":
            return _rows(
                welfare.welfare_due(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("subject_label", "SUBJECT"),
                    ("due_on", "DUE"),
                    ("days_overdue", "DAYS_OVERDUE"),
                    ("detail", "DETAIL"),
                ],
            )
        if args.action == "report":
            return _one(welfare.welfare_report(store, as_of=args.as_of, days=args.days))
    return None
