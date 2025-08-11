"""Thermal stress and bleaching-response commands."""

from __future__ import annotations

import argparse

from reefly import thermal
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("thermal", help="thermal stress and bleaching")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    profile = cmd_sub.add_parser("profile-set")
    profile.add_argument("--tank", required=True)
    profile.add_argument("--threshold-c", type=float)
    profile.add_argument("--sensitivity", default="standard")
    profile.add_argument("--replace", action="store_true")
    profile.add_argument("--notes", default="")
    profiles = cmd_sub.add_parser("profiles")
    profiles.add_argument("--tank")
    profiles.add_argument("--status")
    observe = cmd_sub.add_parser("observe")
    observe.add_argument("--tank", required=True)
    observe.add_argument("--max-temp-c", type=float, required=True)
    observe.add_argument("--min-temp-c", type=float)
    observe.add_argument("--observed-on")
    observe.add_argument("--source", default="logger")
    observe.add_argument("--notes", default="")
    observations = cmd_sub.add_parser("observations")
    observations.add_argument("--tank")
    observations.add_argument("--limit", type=int, default=100)
    events = cmd_sub.add_parser("events")
    events.add_argument("--tank")
    events.add_argument("--status")
    show = cmd_sub.add_parser("event-show")
    show.add_argument("event_id", type=int)
    plan = cmd_sub.add_parser("action-plan")
    plan.add_argument("event_id", type=int)
    plan.add_argument("--kind", required=True)
    plan.add_argument("--destination-tank")
    plan.add_argument("--planned-on")
    plan.add_argument("--notes", default="")
    actions = cmd_sub.add_parser("actions")
    actions.add_argument("--event-id", type=int)
    actions.add_argument("--status")
    done = cmd_sub.add_parser("action-done")
    done.add_argument("action_id", type=int)
    done.add_argument("--on")
    skip = cmd_sub.add_parser("action-skip")
    skip.add_argument("action_id", type=int)
    skip.add_argument("--reason", required=True)
    skip.add_argument("--on")
    survey = cmd_sub.add_parser("survey")
    survey.add_argument("event_id", type=int)
    survey.add_argument("--colonies-surveyed", type=int, required=True)
    survey.add_argument("--colonies-paled", type=int, default=0)
    survey.add_argument("--colonies-bleached", type=int, default=0)
    survey.add_argument("--surveyed-on")
    survey.add_argument("--notes", default="")
    close = cmd_sub.add_parser("close")
    close.add_argument("event_id", type=int)
    close.add_argument("--closed-on")
    close.add_argument("--reason", default="")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "thermal":
        return None
    if args.action == "profile-set":
        return _one(
            thermal.set_profile(
                store,
                actor,
                tank_code=args.tank,
                threshold_c=args.threshold_c,
                sensitivity=args.sensitivity,
                replace=args.replace,
                notes=args.notes,
            )
        )
    if args.action == "profiles":
        return _rows(
            thermal.list_profiles(store, tank_code=args.tank, status=args.status),
            [
                ("id", "ID"),
                ("tank_code", "TANK"),
                ("threshold_c", "THRESHOLD_C"),
                ("threshold_basis", "BASIS"),
                ("sensitivity", "SENSITIVITY"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "observe":
        return _one(
            thermal.record_observation(
                store,
                actor,
                tank_code=args.tank,
                max_temp_c=args.max_temp_c,
                min_temp_c=args.min_temp_c,
                observed_on=args.observed_on,
                source=args.source,
                notes=args.notes,
            )
        )
    if args.action == "observations":
        return _rows(
            thermal.list_observations(store, tank_code=args.tank, limit=args.limit),
            [
                ("id", "ID"),
                ("tank_code", "TANK"),
                ("observed_on", "ON"),
                ("max_temp_c", "MAX_C"),
                ("hotspot_c", "HOTSPOT_C"),
                ("source", "SOURCE"),
            ],
        )
    if args.action == "events":
        return _rows(
            thermal.list_events(store, tank_code=args.tank, status=args.status),
            [
                ("id", "ID"),
                ("tank_code", "TANK"),
                ("status", "STATUS"),
                ("opened_on", "OPENED"),
                ("peak_dhw", "PEAK_DHW"),
                ("peak_level", "PEAK_LEVEL"),
                ("current_dhw", "DHW"),
            ],
        )
    if args.action == "event-show":
        return _one(thermal.get_event(store, args.event_id))
    if args.action == "action-plan":
        return _one(
            thermal.plan_action(
                store,
                actor,
                args.event_id,
                kind=args.kind,
                destination_tank_code=args.destination_tank,
                planned_on=args.planned_on,
                notes=args.notes,
            )
        )
    if args.action == "actions":
        return _rows(
            thermal.list_actions(store, event_id=args.event_id, status=args.status),
            [
                ("id", "ID"),
                ("event_id", "EVENT"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("due_on", "DUE"),
                ("destination_tank_code", "DESTINATION"),
            ],
        )
    if args.action == "action-done":
        return _one(thermal.complete_action(store, actor, args.action_id, on=args.on))
    if args.action == "action-skip":
        return _one(
            thermal.skip_action(
                store, actor, args.action_id, reason=args.reason, on=args.on
            )
        )
    if args.action == "survey":
        return _one(
            thermal.record_survey(
                store,
                actor,
                args.event_id,
                colonies_surveyed=args.colonies_surveyed,
                colonies_paled=args.colonies_paled,
                colonies_bleached=args.colonies_bleached,
                surveyed_on=args.surveyed_on,
                notes=args.notes,
            )
        )
    if args.action == "close":
        return _one(
            thermal.close_event(
                store,
                actor,
                args.event_id,
                closed_on=args.closed_on,
                reason=args.reason,
            )
        )
    if args.action == "due":
        return _one(thermal.thermal_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(thermal.thermal_report(store, as_of=args.as_of))
    return None
