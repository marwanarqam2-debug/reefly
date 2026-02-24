"""Keys and access-control commands."""

from __future__ import annotations

import argparse

from reefly import keys
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
    cmd = sub.add_parser("keys", help="access zones, locks and key issues")
    cmd_sub = cmd.add_subparsers(dest="action", required=True)
    zone = cmd_sub.add_parser("zone-create")
    zone.add_argument("code")
    zone.add_argument("--name", required=True)
    zone.add_argument("--sensitivity", choices=keys.SENSITIVITIES, default="staff")
    zone.add_argument("--exhibit")
    zone.add_argument("--description", default="")
    zones = cmd_sub.add_parser("zones")
    zones.add_argument("--status")
    zone_show = cmd_sub.add_parser("zone-show")
    zone_show.add_argument("code")
    zone_status = cmd_sub.add_parser("zone-status")
    zone_status.add_argument("code")
    zone_status.add_argument("new_status", choices=keys.ZONE_STATUSES)
    zone_status.add_argument("--reason", default="")
    lock = cmd_sub.add_parser("lock-create")
    lock.add_argument("code")
    lock.add_argument("--zone", required=True)
    lock.add_argument("--location", required=True)
    lock.add_argument("--kind", choices=keys.LOCK_KINDS, default="mechanical")
    lock.add_argument("--installed-on")
    lock.add_argument("--rekey-interval-days", type=int, default=1095)
    lock.add_argument("--notes", default="")
    locks = cmd_sub.add_parser("locks")
    locks.add_argument("--zone")
    locks.add_argument("--status")
    locks.add_argument("--as-of")
    lock_show = cmd_sub.add_parser("lock-show")
    lock_show.add_argument("code")
    lock_show.add_argument("--as-of")
    lock_status = cmd_sub.add_parser("lock-status")
    lock_status.add_argument("code")
    lock_status.add_argument("new_status", choices=keys.LOCK_STATUSES)
    lock_status.add_argument("--reason", default="")
    key = cmd_sub.add_parser("key-create")
    key.add_argument("code")
    key.add_argument("--level", choices=keys.KEY_LEVELS, default="change")
    key.add_argument("--lock")
    key.add_argument("--zone")
    key.add_argument("--serial", default="")
    key.add_argument("--cabinet-location", default="key cabinet")
    key.add_argument("--cut-on")
    key.add_argument("--notes", default="")
    key_list = cmd_sub.add_parser("list")
    key_list.add_argument("--lock")
    key_list.add_argument("--zone")
    key_list.add_argument("--status")
    key_list.add_argument("--level")
    key_show = cmd_sub.add_parser("show")
    key_show.add_argument("code")
    issue = cmd_sub.add_parser("issue")
    issue.add_argument("key_code")
    issue.add_argument("--keeper", required=True)
    issue.add_argument("--due-on", required=True)
    issue.add_argument("--issued-on")
    issue.add_argument("--purpose", default="")
    issues = cmd_sub.add_parser("issues")
    issues.add_argument("--key")
    issues.add_argument("--keeper")
    issues.add_argument("--status")
    issues.add_argument("--as-of")
    ret = cmd_sub.add_parser("return")
    ret.add_argument("key_code")
    ret.add_argument("--returned-on")
    ret.add_argument("--condition", choices=keys.RETURN_CONDITIONS, default="ok")
    ret.add_argument("--notes", default="")
    lost = cmd_sub.add_parser("report-lost")
    lost.add_argument("key_code")
    lost.add_argument("--reported-on")
    lost.add_argument("--reported-by", default="")
    lost.add_argument("--notes", default="")
    destroy = cmd_sub.add_parser("destroy")
    destroy.add_argument("key_code")
    destroy.add_argument("--reason", required=True)
    destroy.add_argument("--on")
    rekey = cmd_sub.add_parser("rekey-open")
    rekey.add_argument("lock_code")
    rekey.add_argument("--reason", choices=keys.REKEY_REASONS, default="scheduled")
    rekey.add_argument("--opened-on")
    rekey.add_argument("--notes", default="")
    rekeys = cmd_sub.add_parser("rekeys")
    rekeys.add_argument("--lock")
    rekeys.add_argument("--status")
    rekeys.add_argument("--as-of")
    complete = cmd_sub.add_parser("rekey-complete")
    complete.add_argument("job_id", type=int)
    complete.add_argument("--completed-by", required=True)
    complete.add_argument("--completed-on")
    complete.add_argument("--cost")
    complete.add_argument("--notes", default="")
    cancel = cmd_sub.add_parser("rekey-cancel")
    cancel.add_argument("job_id", type=int)
    cancel.add_argument("--reason", required=True)
    audit = cmd_sub.add_parser("audit")
    audit.add_argument("--auditor", required=True)
    audit.add_argument("--found", default="", help="comma-separated key codes")
    audit.add_argument("--zone")
    audit.add_argument("--audited-on")
    audit.add_argument("--notes", default="")
    audits = cmd_sub.add_parser("audits")
    audits.add_argument("--zone")
    audits.add_argument("--limit", type=int, default=50)
    due = cmd_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cmd_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    if args.command != "keys":
        return None
    if args.action == "zone-create":
        return _one(
            keys.create_zone(
                store,
                actor,
                code=args.code,
                name=args.name,
                sensitivity=args.sensitivity,
                exhibit_code=args.exhibit,
                description=args.description,
            )
        )
    if args.action == "zones":
        return _rows(
            keys.list_zones(store, status=args.status),
            [
                ("code", "CODE"),
                ("name", "NAME"),
                ("sensitivity", "SENSITIVITY"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "zone-show":
        return _one(keys.get_zone(store, args.code))
    if args.action == "zone-status":
        return _one(
            keys.set_zone_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "lock-create":
        return _one(
            keys.create_lock(
                store,
                actor,
                code=args.code,
                zone_code=args.zone,
                location=args.location,
                kind=args.kind,
                installed_on=args.installed_on,
                rekey_interval_days=args.rekey_interval_days,
                notes=args.notes,
            )
        )
    if args.action == "locks":
        return _rows(
            keys.list_locks(
                store,
                zone_code=args.zone,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("code", "CODE"),
                ("zone_code", "ZONE"),
                ("location", "LOCATION"),
                ("status", "STATUS"),
                ("rekey_due_on", "REKEY_DUE"),
            ],
        )
    if args.action == "lock-show":
        return _one(keys.get_lock(store, args.code, as_of=args.as_of))
    if args.action == "lock-status":
        return _one(
            keys.set_lock_status(
                store,
                actor,
                args.code,
                status=args.new_status,
                reason=args.reason,
            )
        )
    if args.action == "key-create":
        return _one(
            keys.create_key(
                store,
                actor,
                code=args.code,
                level=args.level,
                lock_code=args.lock,
                zone_code=args.zone,
                serial=args.serial,
                cabinet_location=args.cabinet_location,
                cut_on=args.cut_on,
                notes=args.notes,
            )
        )
    if args.action == "list":
        return _rows(
            keys.list_keys(
                store,
                lock_code=args.lock,
                zone_code=args.zone,
                status=args.status,
                level=args.level,
            ),
            [
                ("code", "CODE"),
                ("level", "LEVEL"),
                ("zone_code_resolved", "ZONE"),
                ("status", "STATUS"),
                ("cabinet_location", "CABINET"),
            ],
        )
    if args.action == "show":
        return _one(keys.get_key(store, args.code))
    if args.action == "issue":
        return _one(
            keys.issue_key(
                store,
                actor,
                args.key_code,
                keeper_code=args.keeper,
                due_on=args.due_on,
                issued_on=args.issued_on,
                purpose=args.purpose,
            )
        )
    if args.action == "issues":
        return _rows(
            keys.list_issues(
                store,
                key_code=args.key,
                keeper_code=args.keeper,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("id", "ID"),
                ("key_code", "KEY"),
                ("keeper_code", "KEEPER"),
                ("due_on", "DUE"),
                ("days_overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "return":
        return _one(
            keys.return_key(
                store,
                actor,
                args.key_code,
                returned_on=args.returned_on,
                condition=args.condition,
                notes=args.notes,
            )
        )
    if args.action == "report-lost":
        return _one(
            keys.report_key_lost(
                store,
                actor,
                args.key_code,
                reported_on=args.reported_on,
                reported_by=args.reported_by,
                notes=args.notes,
            )
        )
    if args.action == "destroy":
        return _one(
            keys.destroy_key(
                store, actor, args.key_code, reason=args.reason, on=args.on
            )
        )
    if args.action == "rekey-open":
        return _one(
            keys.open_rekey(
                store,
                actor,
                args.lock_code,
                reason=args.reason,
                opened_on=args.opened_on,
                notes=args.notes,
            )
        )
    if args.action == "rekeys":
        return _rows(
            keys.list_rekeys(
                store,
                lock_code=args.lock,
                status=args.status,
                as_of=args.as_of,
            ),
            [
                ("id", "ID"),
                ("lock_code", "LOCK"),
                ("reason", "REASON"),
                ("due_on", "DUE"),
                ("days_overdue", "OVERDUE"),
                ("status", "STATUS"),
            ],
        )
    if args.action == "rekey-complete":
        return _one(
            keys.complete_rekey(
                store,
                actor,
                args.job_id,
                completed_by=args.completed_by,
                completed_on=args.completed_on,
                cost=args.cost,
                notes=args.notes,
            )
        )
    if args.action == "rekey-cancel":
        return _one(keys.cancel_rekey(store, actor, args.job_id, reason=args.reason))
    if args.action == "audit":
        return _one(
            keys.record_audit(
                store,
                actor,
                auditor=args.auditor,
                found_key_codes=args.found,
                zone_code=args.zone,
                audited_on=args.audited_on,
                notes=args.notes,
            )
        )
    if args.action == "audits":
        return _rows(
            keys.list_audits(store, zone_code=args.zone, limit=args.limit),
            [
                ("id", "ID"),
                ("zone_code", "ZONE"),
                ("audited_on", "ON"),
                ("verdict", "VERDICT"),
                ("missing_keys", "MISSING"),
            ],
        )
    if args.action == "due":
        return _one(keys.keys_due(store, as_of=args.as_of))
    if args.action == "report":
        return _one(keys.keys_report(store, as_of=args.as_of))
    return None
