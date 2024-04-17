"""Database initialisation and health commands."""

from __future__ import annotations

import argparse

from reefly.cli._common import Result, SubParsers
from reefly.render import key_values
from reefly.schema import LATEST_VERSION
from reefly.store import Store


def register(sub: SubParsers) -> None:
    sub.add_parser("init", help="create/migrate the database")

    sub.add_parser("health", help="check database integrity and schema")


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
    return None
