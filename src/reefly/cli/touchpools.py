"""Touch pool commands."""

from __future__ import annotations

import argparse

from reefly import touchpools
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "touchpool", help="touch pool sessions, handling caps, incidents"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    pool = cmd_sub.add_parser("pool-create")
    pool.add_argument("code")
    pool.add_argument("--name", required=True)
    pool.add_argument("--exhibit", required=True)
    pool.add_argument("--capacity", type=int, required=True)
    pool.add_argument("--max-session-minutes", type=int, default=45)
    pool.add_argument("--rest-minutes-between", type=int, default=30)
    pool.add_argument("--notes", default="")
    pools = cmd_sub.add_parser("pools")
    pools.add_argument("--status")
    pool_status = cmd_sub.add_parser("pool-status")
    pool_status.add_argument("code")
    pool_status.add_argument("new_status", choices=touchpools.POOL_STATUSES)
    stock = cmd_sub.add_parser("stock")
    stock.add_argument("pool_code")
    stock.add_argument("species_code")
    stock.add_argument("--max-handling-minutes-per-day", type=int, default=180)
    stock.add_argument("--rest-days-per-week", type=int, default=2)
    unstock = cmd_sub.add_parser("unstock")
    unstock.add_argument("pool_code")
    unstock.add_argument("species_code")
    schedule = cmd_sub.add_parser("schedule")
    schedule.add_argument("pool_code")
    schedule.add_argument("--session-on")
    schedule.add_argument("--start-at", default="10:00")
    schedule.add_argument("--duration-minutes", type=int, default=30)
    schedule.add_argument("--visitors", type=int, required=True)
    schedule.add_argument("--staff", type=int, required=True)
    schedule.add_argument("--notes", default="")
    sessions = cmd_sub.add_parser("sessions")
    sessions.add_argument("--pool")
    sessions.add_argument("--status")
    sessions.add_argument("--on")
    open_cmd = cmd_sub.add_parser("open")
    open_cmd.add_argument("session_id", type=int)
    open_cmd.add_argument("--handwash-attested-by", required=True)
    open_cmd.add_argument("--water-checked-at", required=True)
    open_cmd.add_argument("--water-temp-c", type=float, required=True)
    close = cmd_sub.add_parser("close")
    close.add_argument("session_id", type=int)
    close.add_argument("--ended-at", required=True)
    cancel = cmd_sub.add_parser("cancel")
    cancel.add_argument("session_id", type=int)
    cancel.add_argument("--reason", required=True)
    incident = cmd_sub.add_parser("incident")
    incident.add_argument("session_id", type=int)
    incident.add_argument("--kind", choices=touchpools.INCIDENT_KINDS, required=True)
    incident.add_argument(
        "--severity", choices=touchpools.INCIDENT_SEVERITIES, required=True
    )
    incident.add_argument("--description", required=True)
    incident.add_argument("--first-aid-by", required=True)
    incident.add_argument("--reported-at")
    incident.add_argument("--follow-up", action="store_true")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--status")
    incidents.add_argument("--severity")
    resolve = cmd_sub.add_parser("incident-resolve")
    resolve.add_argument("incident_id", type=int)
    resolve.add_argument("--resolved-by", required=True)
    resolve.add_argument("--resolved-on")
    resolve.add_argument("--resolution", default="")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--at")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "touchpool":
        return None
    if args.action == "pool-create":
        return _one(
            touchpools.create_pool(
                store,
                actor,
                code=args.code,
                name=args.name,
                exhibit_code=args.exhibit,
                capacity=args.capacity,
                max_session_minutes=args.max_session_minutes,
                rest_minutes_between=args.rest_minutes_between,
                notes=args.notes,
            )
        )
    if args.action == "pools":
        return _rows(
            touchpools.list_pools(store, status=args.status),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("exhibit_code", "EXHIBIT"),
                ("capacity", "CAPACITY"),
                ("species_count", "SPECIES"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "pool-status":
        return _one(
            touchpools.set_pool_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "stock":
        return _one(
            touchpools.stock_species(
                store,
                actor,
                pool_code=args.pool_code,
                species_code=args.species_code,
                max_handling_minutes_per_day=args.max_handling_minutes_per_day,
                rest_days_per_week=args.rest_days_per_week,
            )
        )
    if args.action == "unstock":
        return _one(
            touchpools.unstock_species(
                store, actor, pool_code=args.pool_code, species_code=args.species_code
            )
        )
    if args.action == "schedule":
        return _one(
            touchpools.schedule_session(
                store,
                actor,
                pool_code=args.pool_code,
                session_on=args.session_on,
                start_at=args.start_at,
                duration_minutes=args.duration_minutes,
                visitor_count=args.visitors,
                staff_count=args.staff,
                notes=args.notes,
            )
        )
    if args.action == "sessions":
        return _rows(
            touchpools.list_sessions(
                store, pool_code=args.pool, status=args.status, on=args.on
            ),
            [
                ("id", "ID"),
                ("pool_code", "POOL"),
                ("session_on", "ON"),
                ("start_at", "START"),
                ("planned_end_at", "END"),
                ("visitor_count", "VISITORS"),
                ("staff_count", "STAFF"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "open":
        return _one(
            touchpools.open_session(
                store,
                actor,
                args.session_id,
                handwash_attested_by=args.handwash_attested_by,
                water_checked_at=args.water_checked_at,
                water_temp_c=args.water_temp_c,
            )
        )
    if args.action == "close":
        return _one(
            touchpools.close_session(
                store, actor, args.session_id, ended_at=args.ended_at
            )
        )
    if args.action == "cancel":
        return _one(
            touchpools.cancel_session(store, actor, args.session_id, reason=args.reason)
        )
    if args.action == "incident":
        return _one(
            touchpools.log_incident(
                store,
                actor,
                args.session_id,
                kind=args.kind,
                severity=args.severity,
                description=args.description,
                first_aid_by=args.first_aid_by,
                reported_at=args.reported_at,
                follow_up=args.follow_up,
            )
        )
    if args.action == "incidents":
        return _rows(
            touchpools.list_incidents(
                store, status=args.status, severity=args.severity
            ),
            [
                ("id", "ID"),
                ("session_id", "SESSION"),
                ("kind", "KIND"),
                ("severity", "SEVERITY"),
                ("reported_on", "REPORTED"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "incident-resolve":
        return _one(
            touchpools.resolve_incident(
                store,
                actor,
                args.incident_id,
                resolved_by=args.resolved_by,
                resolved_on=args.resolved_on,
                resolution=args.resolution,
            )
        )
    if args.action == "due":
        return _one(touchpools.touchpool_due(store, as_of=args.as_of, at=args.at))
    if args.action == "report":
        return _one(touchpools.touchpool_report(store, as_of=args.as_of))
    return None
