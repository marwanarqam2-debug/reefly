"""Parking and visitor-arrival commands."""

from __future__ import annotations

import argparse

from reefly import parking
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser(
        "parking", help="car park zones, bays, sessions, EV charging, permits"
    )
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    zone = cmd_sub.add_parser("zone-create")
    zone.add_argument("code")
    zone.add_argument("--name", required=True)
    zone.add_argument("--kind", choices=parking.ZONE_KINDS, default="main")
    zone.add_argument("--max-stay-minutes", type=int, default=480)
    zone.add_argument("--overstay-charge-per-hour")
    zone.add_argument("--ev-price-per-kwh")
    zone.add_argument("--notes", default="")
    cmd_sub.add_parser("zones")
    zone_show = cmd_sub.add_parser("zone-show")
    zone_show.add_argument("code")
    zone_status = cmd_sub.add_parser("zone-status")
    zone_status.add_argument("code")
    zone_status.add_argument("new_status", choices=parking.ZONE_STATUSES)
    bay = cmd_sub.add_parser("bay-create")
    bay.add_argument("code")
    bay.add_argument("--zone", required=True)
    bay.add_argument("--kind", choices=parking.BAY_KINDS, default="standard")
    bay.add_argument("--charger-kw", type=float)
    bay.add_argument("--notes", default="")
    bays = cmd_sub.add_parser("bays")
    bays.add_argument("--zone")
    bays.add_argument("--kind")
    bay_status = cmd_sub.add_parser("bay-status")
    bay_status.add_argument("code")
    bay_status.add_argument("new_status", choices=parking.BAY_STATUSES)
    permit = cmd_sub.add_parser("permit-create")
    permit.add_argument("code")
    permit.add_argument("--holder", required=True)
    permit.add_argument("--kind", choices=parking.PERMIT_KINDS, required=True)
    permit.add_argument("--registration", required=True)
    permit.add_argument("--issued-on")
    permit.add_argument("--expires-on", required=True)
    permit.add_argument("--fee")
    permit.add_argument("--notes", default="")
    permits = cmd_sub.add_parser("permits")
    permits.add_argument("--status")
    permits.add_argument("--as-of")
    revoke = cmd_sub.add_parser("permit-revoke")
    revoke.add_argument("code")
    revoke.add_argument("--reason", required=True)
    park = cmd_sub.add_parser("park")
    park.add_argument("bay_code")
    park.add_argument("--registration", required=True)
    park.add_argument("--parked-on")
    park.add_argument("--parked-at", default="09:00")
    park.add_argument("--blue-badge", action="store_true")
    park.add_argument(
        "--vehicle-kind", choices=("car", "coach", "motorcycle", "van"), default="car"
    )
    park.add_argument("--notes", default="")
    sessions = cmd_sub.add_parser("sessions")
    sessions.add_argument("--status")
    sessions.add_argument("--as-of")
    sessions.add_argument("--at")
    depart = cmd_sub.add_parser("depart")
    depart.add_argument("session_id", type=int)
    depart.add_argument("--departed-on")
    depart.add_argument("--departed-at", default="17:00")
    charge_start = cmd_sub.add_parser("charge-start")
    charge_start.add_argument("session_id", type=int)
    charge_start.add_argument("--started-on")
    charge_start.add_argument("--started-at", default="09:05")
    charge_finish = cmd_sub.add_parser("charge-finish")
    charge_finish.add_argument("charging_id", type=int)
    charge_finish.add_argument("--kwh", type=float, required=True)
    charge_finish.add_argument("--finished-on")
    charge_finish.add_argument("--finished-at", default="13:00")
    charging = cmd_sub.add_parser("charging")
    charging.add_argument("--status")
    coach = cmd_sub.add_parser("coach-book")
    coach.add_argument("code")
    coach.add_argument("--operator", required=True)
    coach.add_argument("--visit-on", required=True)
    coach.add_argument("--arrival-at", default="10:00")
    coach.add_argument("--passengers", type=int, default=0)
    coach.add_argument("--contact", default="")
    coach.add_argument("--notes", default="")
    coaches = cmd_sub.add_parser("coach-bookings")
    coaches.add_argument("--visit-on")
    coaches.add_argument("--status")
    coach_status = cmd_sub.add_parser("coach-status")
    coach_status.add_argument("code")
    coach_status.add_argument("new_status", choices=parking.COACH_BOOKING_STATUSES)
    coach_status.add_argument("--session-id", type=int)
    incident = cmd_sub.add_parser("incident")
    incident.add_argument("bay_code")
    incident.add_argument("--kind", choices=parking.INCIDENT_KINDS, required=True)
    incident.add_argument("--registration", required=True)
    incident.add_argument("--observed-on")
    incident.add_argument("--observed-by", default="")
    incident.add_argument("--notes", default="")
    incidents = cmd_sub.add_parser("incidents")
    incidents.add_argument("--status")
    resolve = cmd_sub.add_parser("incident-resolve")
    resolve.add_argument("incident_id", type=int)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--resolved-on")
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--at")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "parking":
        return None
    if args.action == "zone-create":
        return _one(
            parking.create_zone(
                store,
                actor,
                code=args.code,
                name=args.name,
                kind=args.kind,
                max_stay_minutes=args.max_stay_minutes,
                overstay_charge_per_hour=args.overstay_charge_per_hour,
                ev_price_per_kwh=args.ev_price_per_kwh,
                notes=args.notes,
            )
        )
    if args.action == "zones":
        return _rows(
            parking.list_zones(store),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("kind", "KIND"),
                ("bays_occupied", "OCCUPIED"),
                ("bays_in_service", "BAYS"),
                ("occupancy_percent", "OCCUPANCY_%"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "zone-show":
        return _one(parking.get_zone(store, args.code))
    if args.action == "zone-status":
        return _one(
            parking.set_zone_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "bay-create":
        return _one(
            parking.create_bay(
                store,
                actor,
                code=args.code,
                zone_code=args.zone,
                kind=args.kind,
                charger_kw=args.charger_kw,
                notes=args.notes,
            )
        )
    if args.action == "bays":
        return _rows(
            parking.list_bays(store, zone_code=args.zone, kind=args.kind),
            [
                ("code", "CODE"),
                ("zone_code", "ZONE"),
                ("kind", "KIND"),
                ("status", "STATUS"),
                ("occupied_by", "OCCUPIED_BY"),
            ],
        )
    if args.action == "bay-status":
        return _one(
            parking.set_bay_status(store, actor, args.code, status=args.new_status)
        )
    if args.action == "permit-create":
        return _one(
            parking.create_permit(
                store,
                actor,
                code=args.code,
                holder=args.holder,
                kind=args.kind,
                registration=args.registration,
                issued_on=args.issued_on,
                expires_on=args.expires_on,
                fee=args.fee,
                notes=args.notes,
            )
        )
    if args.action == "permits":
        return _rows(
            parking.list_permits(store, status=args.status, as_of=args.as_of),
            [
                ("code", "CODE"),
                ("holder", "HOLDER"),
                ("kind", "KIND"),
                ("registration", "REG"),
                ("expires_on", "EXPIRES"),
                ("valid", "VALID"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "permit-revoke":
        return _one(parking.revoke_permit(store, actor, args.code, reason=args.reason))
    if args.action == "park":
        return _one(
            parking.park(
                store,
                actor,
                bay_code=args.bay_code,
                registration=args.registration,
                parked_on=args.parked_on,
                parked_at=args.parked_at,
                blue_badge=args.blue_badge,
                vehicle_kind=args.vehicle_kind,
                notes=args.notes,
            )
        )
    if args.action == "sessions":
        return _rows(
            parking.list_sessions(
                store, status=args.status, as_of=args.as_of, at=args.at
            ),
            [
                ("id", "ID"),
                ("bay_code", "BAY"),
                ("registration", "REG"),
                ("parked_on", "PARKED"),
                ("allowed_minutes", "ALLOWED"),
                ("overstay_minutes_now", "OVERSTAY"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "depart":
        return _one(
            parking.depart(
                store,
                actor,
                args.session_id,
                departed_on=args.departed_on,
                departed_at=args.departed_at,
            )
        )
    if args.action == "charge-start":
        return _one(
            parking.start_charging(
                store,
                actor,
                session_id=args.session_id,
                started_on=args.started_on,
                started_at=args.started_at,
            )
        )
    if args.action == "charge-finish":
        return _one(
            parking.finish_charging(
                store,
                actor,
                args.charging_id,
                kwh=args.kwh,
                finished_on=args.finished_on,
                finished_at=args.finished_at,
            )
        )
    if args.action == "charging":
        return _rows(
            parking.list_charging(store, status=args.status),
            [
                ("id", "ID"),
                ("bay_code", "BAY"),
                ("kwh", "KWH"),
                ("cost_cents", "COST_CENTS"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "coach-book":
        return _one(
            parking.create_coach_booking(
                store,
                actor,
                code=args.code,
                operator=args.operator,
                visit_on=args.visit_on,
                arrival_at=args.arrival_at,
                passengers=args.passengers,
                contact=args.contact,
                notes=args.notes,
            )
        )
    if args.action == "coach-bookings":
        return _rows(
            parking.list_coach_bookings(
                store, visit_on=args.visit_on, status=args.status
            ),
            [
                ("code", "CODE"),
                ("operator", "OPERATOR"),
                ("visit_on", "VISIT"),
                ("passengers", "PAX"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "coach-status":
        return _one(
            parking.set_coach_booking_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                session_id=args.session_id,
            )
        )
    if args.action == "incident":
        return _one(
            parking.record_incident(
                store,
                actor,
                bay_code=args.bay_code,
                kind=args.kind,
                registration=args.registration,
                observed_on=args.observed_on,
                observed_by=args.observed_by,
                notes=args.notes,
            )
        )
    if args.action == "incidents":
        return _rows(
            parking.list_incidents(store, status=args.status),
            [
                ("id", "ID"),
                ("bay_code", "BAY"),
                ("kind", "KIND"),
                ("registration", "REG"),
                ("repeat_count", "REPEAT"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "incident-resolve":
        return _one(
            parking.resolve_incident(
                store,
                actor,
                args.incident_id,
                resolution=args.resolution,
                resolved_on=args.resolved_on,
            )
        )
    if args.action == "due":
        return _one(parking.parking_due(store, as_of=args.as_of, at=args.at))
    if args.action == "report":
        return _one(parking.parking_report(store, as_of=args.as_of))
    return None
