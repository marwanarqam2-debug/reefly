"""Table metadata shared by backup, export/import and invariants.

Domain tables are ordered parents-first (foreign-key-safe) by
topological sort over ``PRAGMA foreign_key_list``; export inserts and
forced-import wipes both depend on that order. The export constants
live here too so every ops submodule reads one definition.
"""

from __future__ import annotations

import re
import sqlite3

EXPORT_FORMAT = "reefly-export"
EXPORT_FORMAT_VERSION = 1
# Tables that never leave the database in an export and are never
# accepted on import. Keeper PIN hashes are credential material: an
# export is meant to be copied around, and a hash in it would invite
# offline guessing. Whole-file backups do contain them (they contain
# everything) and are 0600 for exactly this kind of reason; keepers
# re-enrol their PIN after an import.
NON_EXPORTABLE_TABLES = frozenset({"keeper_credentials"})
# Same shape visitors.py accepts for member/donor emails.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# -- table metadata -------------------------------------------------------


def domain_tables(conn: sqlite3.Connection) -> list[str]:
    """All domain tables in foreign-key-safe (parents first) order."""
    names = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' AND name != 'schema_version'"
        )
    ]
    parents: dict[str, set[str]] = {}
    for name in names:
        refs = {
            str(row[2])
            for row in conn.execute(f"PRAGMA foreign_key_list({name})")  # noqa: S608
        }
        parents[name] = {ref for ref in refs if ref in names and ref != name}
    ordered: list[str] = []
    remaining = set(names)
    while remaining:
        ready = sorted(name for name in remaining if not (parents[name] & remaining))
        if not ready:  # pragma: no cover - schema has no FK cycles
            ready = [sorted(remaining)[0]]
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [
        str(row[1])
        for row in conn.execute(f"PRAGMA table_info({table})")  # noqa: S608
    ]


def _row_counts(conn: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    return {
        table: int(
            conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
        )
        for table in tables
    }
