"""Database initialisation and health commands."""

from __future__ import annotations

import argparse
from typing import cast

from reefly import doctor
from reefly.cli._common import Result, SubParsers
from reefly.render import key_values, table
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store


def register(sub: SubParsers) -> None:
    sub.add_parser("init", help="create/migrate the database")

    sub.add_parser("health", help="check database integrity and schema")

    doctor_cmd = sub.add_parser("doctor", help="full read-only operations health check")
    doctor_cmd.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    command = args.command
    if command == "init":
        payload = {
            "database": str(store.path),
            "schema_version": store.schema_version(),
        }
        return payload, key_values(list(payload.items()))
    if command == "health":
        integrity = store.scalar("PRAGMA integrity_check")
        fk = store.all("PRAGMA foreign_key_check")
        payload = {
            "integrity": integrity,
            "foreign_key_violations": len(fk),
            "schema_version": store.schema_version(),
            "latest_schema_version": LATEST_VERSION,
            "healthy": integrity == "ok" and not fk,
        }
        return payload, key_values(list(payload.items()))
    if command == "doctor":
        payload = doctor.run_doctor(store, as_of=args.as_of)
        head = key_values(
            [
                ("database", payload["database"]),
                ("as_of", payload["as_of"]),
                ("schema_version", payload["schema_version"]),
                ("latest_schema_version", payload["latest_schema_version"]),
                ("healthy", payload["healthy"]),
                ("overdue_total", payload["overdue_total"]),
            ]
        )
        body = table(
            cast("list[Row]", payload["checks"]),
            [("name", "CHECK"), ("status", "STATUS"), ("detail", "DETAIL")],
        )
        return payload, f"{head}\n{body}"
    return None
