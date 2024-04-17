"""Digest, backup/export/import, validation and audit commands."""

from __future__ import annotations

import argparse

from reefly import (
    digest,
    ops,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.render import key_values, to_json
from reefly.store import Store


def register(sub: SubParsers) -> None:
    digest_cmd = sub.add_parser("digest", help="operations digest")
    digest_cmd.add_argument("--date")
    digest_cmd.add_argument("--top", type=int, default=5)
    digest_sub = digest_cmd.add_subparsers(dest="action", required=False)
    today = digest_sub.add_parser("today")
    today.add_argument("--date")
    today.add_argument("--top", type=int, default=5)
    week = digest_sub.add_parser("week")
    week.add_argument("--days", type=int, default=7)
    week.add_argument("--to")

    backup = sub.add_parser("backup", help="database backup and restore")
    backup_sub = backup.add_subparsers(dest="action", required=True)
    create = backup_sub.add_parser("create")
    create.add_argument("path")
    create.add_argument("--force", action="store_true")
    verify = backup_sub.add_parser("verify")
    verify.add_argument("path")
    restore = backup_sub.add_parser("restore")
    restore.add_argument("path")
    restore.add_argument("--to", required=True)
    restore.add_argument("--force", action="store_true")

    export = sub.add_parser("export", help="export data as JSON")
    export.add_argument("--table")
    export.add_argument("--output")
    export.add_argument("--force", action="store_true")

    import_cmd = sub.add_parser("import", help="import a JSON export")
    import_cmd.add_argument("path")
    import_cmd.add_argument("--force", action="store_true")
    import_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the import (values, foreign keys, domain"
        " invariants) without touching the database",
    )

    sub.add_parser("validate", help="check cross-entity domain invariants")

    audit = sub.add_parser("audit", help="audit trail")
    audit.add_argument("--entity")
    audit.add_argument("--code")
    audit.add_argument("--limit", type=int, default=50)
    audit_sub = audit.add_subparsers(dest="action", required=False)
    listing = audit_sub.add_parser("list")
    listing.add_argument("--actor", dest="actor_filter")
    listing.add_argument("--action", dest="audit_action")
    listing.add_argument("--entity")
    listing.add_argument("--code")
    listing.add_argument("--since")
    listing.add_argument("--until")
    listing.add_argument("--limit", type=int, default=50)
    show = audit_sub.add_parser("show")
    show.add_argument("audit_id", type=int)
    audit_sub.add_parser("summary")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "digest":
        if getattr(args, "action", None) == "week":
            payload = digest.range_digest(store, end=args.to, days=args.days)
            return payload, digest.render_range(payload)
        payload = digest.daily_digest(store, on=args.date, top=args.top)
        return payload, digest.render_daily(payload)
    if command == "backup":
        if args.action == "create":
            return _one(ops.create_backup(store, actor, args.path, force=args.force))
        if args.action == "verify":
            return _one(ops.verify_backup(args.path))
        if args.action == "restore":
            return _one(
                ops.restore_backup(store, actor, args.path, args.to, force=args.force)
            )
    if command == "export":
        if args.output:
            return _one(
                ops.write_export(store, args.output, table=args.table, force=args.force)
            )
        payload = ops.export_data(store, table=args.table)
        return payload, to_json(payload)
    if command == "import":
        return _one(
            ops.import_file(
                store, actor, args.path, force=args.force, dry_run=args.dry_run
            )
        )
    if command == "validate":
        violations = ops.domain_violations(store)
        payload = {
            "valid": not violations,
            "violation_count": len(violations),
            "violations": violations,
            "schema_version": store.schema_version(),
        }
        return payload, key_values(list(payload.items()))
    if command == "audit":
        if getattr(args, "action", None) == "show":
            return _one(ops.get_audit(store, args.audit_id))
        if getattr(args, "action", None) == "summary":
            return _one(ops.audit_summary(store))
        rows = ops.list_audit(
            store,
            actor=getattr(args, "actor_filter", None),
            action=getattr(args, "audit_action", None),
            entity=args.entity,
            code=args.code,
            since=getattr(args, "since", None),
            until=getattr(args, "until", None),
            limit=args.limit,
        )
        return _rows(
            rows,
            [
                ("id", "ID"),
                ("at", "AT"),
                ("actor", "ACTOR"),
                ("action", "ACTION"),
                ("entity", "ENTITY"),
                ("entity_code", "CODE"),
                ("detail", "DETAIL"),
            ],
        )
    return None
