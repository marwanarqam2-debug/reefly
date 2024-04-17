"""Habitat and education commands."""

from __future__ import annotations

import argparse

from reefly import (
    education,
    habitat,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    habitat_cmd = sub.add_parser(
        "habitat",
        help="habitat/aquascape features, inspections and work",
    )
    habitat_sub = habitat_cmd.add_subparsers(dest="action", required=True)
    create = habitat_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--material", required=True)
    create.add_argument("--footprint-m2", type=float, required=True)
    create.add_argument("--coverage-percent", type=float, required=True)
    create.add_argument("--inspection-interval-days", type=int, default=30)
    create.add_argument("--planned-on")
    create.add_argument("--notes", default="")
    listing = habitat_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--flagged", action="store_true", default=None)
    listing.add_argument("--as-of")
    show = habitat_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    install = habitat_sub.add_parser("install")
    install.add_argument("code")
    install.add_argument("--keeper", required=True)
    install.add_argument("--on")
    quarantine = habitat_sub.add_parser("quarantine")
    quarantine.add_argument("code")
    quarantine.add_argument("--keeper", required=True)
    quarantine.add_argument("--reason", required=True)
    quarantine.add_argument("--on")
    release = habitat_sub.add_parser("release")
    release.add_argument("code")
    release.add_argument("--keeper", required=True)
    release.add_argument("--on")
    inspect = habitat_sub.add_parser("inspect")
    inspect.add_argument("code")
    inspect.add_argument("--keeper", required=True)
    inspect.add_argument("--cover-percent", type=float, required=True)
    inspect.add_argument("--algae-percent", type=float, required=True)
    inspect.add_argument("--stability-score", type=float, required=True)
    inspect.add_argument("--condition-score", type=float, required=True)
    inspect.add_argument("--action-required")
    inspect.add_argument("--on")
    inspect.add_argument("--notes", default="")
    inspections = habitat_sub.add_parser("inspections")
    inspections.add_argument("--feature")
    inspections.add_argument("--limit", type=int, default=100)
    work_schedule = habitat_sub.add_parser("work-schedule")
    work_schedule.add_argument("code")
    work_schedule.add_argument("--kind", required=True)
    work_schedule.add_argument("--keeper", required=True)
    work_schedule.add_argument("--on", required=True)
    work_schedule.add_argument("--notes", default="")
    work_list = habitat_sub.add_parser("work-list")
    work_list.add_argument("--feature")
    work_list.add_argument("--status")
    work_list.add_argument("--limit", type=int, default=100)
    work_complete = habitat_sub.add_parser("work-complete")
    work_complete.add_argument("work_id", type=int)
    work_complete.add_argument("--keeper", required=True)
    work_complete.add_argument("--on")
    work_complete.add_argument("--new-coverage-percent", type=float)
    work_complete.add_argument("--notes", default="")
    work_cancel = habitat_sub.add_parser("work-cancel")
    work_cancel.add_argument("work_id", type=int)
    work_cancel.add_argument("--reason", required=True)
    work_cancel.add_argument("--on")
    remove = habitat_sub.add_parser("remove")
    remove.add_argument("code")
    remove.add_argument("--keeper", required=True)
    remove.add_argument("--reason", required=True)
    remove.add_argument("--on")
    due = habitat_sub.add_parser("due")
    due.add_argument("--as-of")
    report = habitat_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    education_cmd = sub.add_parser(
        "education",
        help="education programmes, sessions and group bookings",
    )
    education_sub = education_cmd.add_subparsers(dest="action", required=True)
    create = education_sub.add_parser("programme-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--audience", required=True)
    create.add_argument("--age-min", type=int, required=True)
    create.add_argument("--age-max", type=int, required=True)
    create.add_argument("--capacity", type=int, required=True)
    create.add_argument("--duration-minutes", type=int, required=True)
    create.add_argument("--fee-cents", type=int, default=0)
    create.add_argument("--max-children-per-adult", type=int, default=8)
    create.add_argument("--learning-outcomes", default="")
    create.add_argument("--notes", default="")
    listing = education_sub.add_parser("programmes")
    listing.add_argument("--audience")
    listing.add_argument("--status")
    show = education_sub.add_parser("programme-show")
    show.add_argument("code")
    programme_status = education_sub.add_parser("programme-status")
    programme_status.add_argument("code")
    programme_status.add_argument("status")
    programme_status.add_argument("--reason", required=True)
    programme_status.add_argument("--on")
    schedule = education_sub.add_parser("session-schedule")
    schedule.add_argument("code")
    schedule.add_argument("--exhibit", required=True)
    schedule.add_argument("--tank")
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--start-time", required=True)
    schedule.add_argument("--educator")
    schedule.add_argument("--safeguarding-lead")
    schedule.add_argument("--notes", default="")
    sessions = education_sub.add_parser("sessions")
    sessions.add_argument("--programme")
    sessions.add_argument("--status")
    sessions.add_argument("--educator")
    sessions.add_argument("--limit", type=int, default=100)
    session_show = education_sub.add_parser("session-show")
    session_show.add_argument("session_id", type=int)
    assign = education_sub.add_parser("session-assign")
    assign.add_argument("session_id", type=int)
    assign.add_argument("--educator")
    assign.add_argument("--safeguarding-lead")
    check_in = education_sub.add_parser("session-check-in")
    check_in.add_argument("session_id", type=int)
    check_in.add_argument("--on")
    complete = education_sub.add_parser("session-complete")
    complete.add_argument("session_id", type=int)
    complete.add_argument("--on")
    cancel = education_sub.add_parser("session-cancel")
    cancel.add_argument("session_id", type=int)
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    book = education_sub.add_parser("book")
    book.add_argument("session_id", type=int)
    book.add_argument("--group", required=True)
    book.add_argument("--children", type=int, default=0)
    book.add_argument("--adults", type=int, default=0)
    book.add_argument("--youngest-age", type=int)
    book.add_argument("--oldest-age", type=int)
    book.add_argument("--contact-email", default="")
    book.add_argument("--booked-on")
    book.add_argument("--no-waitlist", action="store_true")
    bookings = education_sub.add_parser("bookings")
    bookings.add_argument("--session", type=int)
    bookings.add_argument("--status")
    booking_cancel = education_sub.add_parser("booking-cancel")
    booking_cancel.add_argument("booking_id", type=int)
    booking_cancel.add_argument("--reason", required=True)
    booking_cancel.add_argument("--on")
    booking_check_in = education_sub.add_parser("booking-check-in")
    booking_check_in.add_argument("booking_id", type=int)
    attend = education_sub.add_parser("booking-attend")
    attend.add_argument("booking_id", type=int)
    attend.add_argument("--attended-children", type=int, required=True)
    attend.add_argument("--attended-adults", type=int, required=True)
    no_show = education_sub.add_parser("booking-no-show")
    no_show.add_argument("booking_id", type=int)
    feedback = education_sub.add_parser("feedback")
    feedback.add_argument("session_id", type=int)
    feedback.add_argument("--score", type=int, required=True)
    feedback.add_argument("--comment", default="")
    feedback.add_argument("--on")
    due = education_sub.add_parser("due")
    due.add_argument("--as-of")
    report = education_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "habitat":
        if args.action == "create":
            return _one(
                habitat.create_feature(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    kind=args.kind,
                    material=args.material,
                    footprint_m2=args.footprint_m2,
                    coverage_percent=args.coverage_percent,
                    inspection_interval_days=args.inspection_interval_days,
                    planned_on=args.planned_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                habitat.list_features(
                    store,
                    tank_code=args.tank,
                    kind=args.kind,
                    status=args.status,
                    flagged=args.flagged,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("coverage_percent", "COVERAGE"),
                    ("flagged", "FLAGGED"),
                    ("next_inspection_on", "NEXT_INSPECTION"),
                ],
            )
        if args.action == "show":
            return _one(habitat.get_feature(store, args.code, as_of=args.as_of))
        if args.action == "install":
            return _one(
                habitat.install_feature(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "quarantine":
            return _one(
                habitat.set_feature_quarantine(
                    store,
                    actor,
                    args.code,
                    quarantined=True,
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "release":
            return _one(
                habitat.set_feature_quarantine(
                    store,
                    actor,
                    args.code,
                    quarantined=False,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "inspect":
            return _one(
                habitat.inspect_feature(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    cover_percent=args.cover_percent,
                    algae_percent=args.algae_percent,
                    stability_score=args.stability_score,
                    condition_score=args.condition_score,
                    action_required=args.action_required,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "inspections":
            return _rows(
                habitat.list_inspections(
                    store, feature_code=args.feature, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("feature_code", "FEATURE"),
                    ("inspected_on", "ON"),
                    ("cover_percent", "COVER"),
                    ("algae_percent", "ALGAE"),
                    ("stability_score", "STABILITY"),
                    ("action_required", "ACTION"),
                ],
            )
        if args.action == "work-schedule":
            return _one(
                habitat.schedule_work(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    keeper_code=args.keeper,
                    scheduled_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "work-list":
            return _rows(
                habitat.list_work(
                    store,
                    feature_code=args.feature,
                    status=args.status,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("feature_code", "FEATURE"),
                    ("kind", "KIND"),
                    ("scheduled_on", "ON"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                ],
            )
        if args.action == "work-complete":
            return _one(
                habitat.complete_work(
                    store,
                    actor,
                    args.work_id,
                    keeper_code=args.keeper,
                    on=args.on,
                    new_coverage_percent=args.new_coverage_percent,
                    notes=args.notes,
                )
            )
        if args.action == "work-cancel":
            return _one(
                habitat.cancel_work(
                    store, actor, args.work_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "remove":
            return _one(
                habitat.remove_feature(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                habitat.due_habitat(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(habitat.habitat_report(store, as_of=args.as_of, days=args.days))
    if command == "education":
        if args.action == "programme-create":
            return _one(
                education.create_programme(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    audience=args.audience,
                    age_min=args.age_min,
                    age_max=args.age_max,
                    capacity=args.capacity,
                    duration_minutes=args.duration_minutes,
                    fee_cents=args.fee_cents,
                    max_children_per_adult=args.max_children_per_adult,
                    learning_outcomes=args.learning_outcomes,
                    notes=args.notes,
                )
            )
        if args.action == "programmes":
            return _rows(
                education.list_programmes(
                    store, audience=args.audience, status=args.status
                ),
                [
                    ("code", "CODE"),
                    ("audience", "AUDIENCE"),
                    ("age_min", "AGE_MIN"),
                    ("age_max", "AGE_MAX"),
                    ("capacity", "CAPACITY"),
                    ("fee_cents", "FEE_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "programme-show":
            return _one(education.get_programme(store, args.code))
        if args.action == "programme-status":
            return _one(
                education.set_programme_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "session-schedule":
            return _one(
                education.schedule_session(
                    store,
                    actor,
                    args.code,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    session_on=args.on,
                    start_time=args.start_time,
                    educator_code=args.educator,
                    safeguarding_lead_code=args.safeguarding_lead,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                education.list_sessions(
                    store,
                    programme_code=args.programme,
                    status=args.status,
                    educator_code=args.educator,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("programme_code", "PROGRAMME"),
                    ("session_on", "ON"),
                    ("start_time", "START"),
                    ("status", "STATUS"),
                    ("booked_party", "BOOKED"),
                    ("capacity", "CAPACITY"),
                    ("educator_code", "EDUCATOR"),
                ],
            )
        if args.action == "session-show":
            return _one(education.get_session(store, args.session_id))
        if args.action == "session-assign":
            return _one(
                education.assign_session_staff(
                    store,
                    actor,
                    args.session_id,
                    educator_code=args.educator,
                    safeguarding_lead_code=args.safeguarding_lead,
                )
            )
        if args.action == "session-check-in":
            return _one(
                education.check_in_session(store, actor, args.session_id, on=args.on)
            )
        if args.action == "session-complete":
            return _one(
                education.complete_session(store, actor, args.session_id, on=args.on)
            )
        if args.action == "session-cancel":
            return _one(
                education.cancel_session(
                    store,
                    actor,
                    args.session_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "book":
            return _one(
                education.book_group(
                    store,
                    actor,
                    args.session_id,
                    group_name=args.group,
                    children=args.children,
                    adults=args.adults,
                    youngest_age=args.youngest_age,
                    oldest_age=args.oldest_age,
                    contact_email=args.contact_email,
                    booked_on=args.booked_on,
                    allow_waitlist=not args.no_waitlist,
                )
            )
        if args.action == "bookings":
            return _rows(
                education.list_bookings(
                    store, session_id=args.session, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("session_id", "SESSION"),
                    ("group_name", "GROUP"),
                    ("children", "CHILDREN"),
                    ("adults", "ADULTS"),
                    ("status", "STATUS"),
                    ("fee_cents", "FEE_CENTS"),
                ],
            )
        if args.action == "booking-cancel":
            return _one(
                education.cancel_booking(
                    store,
                    actor,
                    args.booking_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "booking-check-in":
            return _one(education.check_in_booking(store, actor, args.booking_id))
        if args.action == "booking-attend":
            return _one(
                education.record_attendance(
                    store,
                    actor,
                    args.booking_id,
                    attended_children=args.attended_children,
                    attended_adults=args.attended_adults,
                )
            )
        if args.action == "booking-no-show":
            return _one(education.mark_no_show(store, actor, args.booking_id))
        if args.action == "feedback":
            return _one(
                education.record_feedback(
                    store,
                    actor,
                    args.session_id,
                    score=args.score,
                    comment=args.comment,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                education.due_education(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("session_id", "SESSION"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                education.education_report(store, as_of=args.as_of, days=args.days)
            )
    return None
