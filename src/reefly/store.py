"""SQLite store: connection, migrations, transactions, audit.

Conventions shared by every domain module:

* Mutations run inside :meth:`Store.mutate`, which takes
  ``BEGIN IMMEDIATE`` so concurrent writers serialise instead of
  interleaving half-finished changes.
* Every mutation writes an ``audit_log`` row naming the actor.
* The database file is created ``0600`` -- it holds operational records
  (animal health, sales, memberships) that are not world-readable.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from reefly.errors import StoreError
from reefly.schema import LATEST_VERSION, MIGRATIONS
from reefly.values import now_iso, require_actor

Row = dict[str, Any]

_T = TypeVar("_T")


def require_row(row: _T | None, what: str = "record") -> _T:
    """Return ``row`` or raise a typed error.

    Replaces ``assert row is not None`` for control flow: asserts vanish
    under ``python -O``, which would turn a missing just-written row
    into a confusing ``TypeError`` far from its cause. A row that was
    just inserted, updated, or produced by an aggregate query must
    exist; if it does not, the store is inconsistent and that is a
    :class:`~reefly.errors.StoreError`, not a programming assertion.
    """
    if row is None:
        raise StoreError(
            f"expected {what} to exist but it is missing",
            code="missing_row",
        )
    return row


def _restrict(path: Path) -> None:
    """Make a freshly created database file ``0600``, or refuse it.

    The file holds operational records that are not world-readable,
    so a chmod failure must never pass silently: if the mode cannot
    be set -- or does not verify as ``0600`` afterwards -- opening
    the store fails with a typed error instead of leaving a
    world-readable database behind. POSIX modes are not meaningful
    on Windows, where chmod only toggles the read-only bit, so the
    verification is skipped there.
    """
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        raise StoreError(
            f"cannot restrict permissions on database {path} to 0600: {exc}",
            code="db_permissions",
        ) from exc
    if os.name == "nt":
        return
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError as exc:
        raise StoreError(
            f"cannot verify permissions on database {path}: {exc}",
            code="db_permissions",
        ) from exc
    if mode != 0o600:
        raise StoreError(
            f"database {path} is {mode:04o} after chmod, expected 0600;"
            " refusing to use a database other users can read",
            code="db_permissions",
        )


class Store:
    """A migrated SQLite database handle."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            existed = self.path.exists()
        else:
            existed = True
        try:
            self.conn = sqlite3.connect(str(path), isolation_level=None)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open database {path}: {exc}") from exc
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        if not existed:
            try:
                _restrict(self.path)
            except BaseException:
                self.conn.close()
                raise
        self._migrate()

    # -- schema ---------------------------------------------------------

    def schema_version(self) -> int:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='schema_version'"
        ).fetchone()
        if row is None:
            return 0
        value = self.conn.execute("SELECT version FROM schema_version").fetchone()
        return int(value[0]) if value else 0

    def _migrate(self) -> None:
        try:
            current = self.schema_version()
        except sqlite3.DatabaseError as exc:
            raise StoreError(f"database is corrupt or not SQLite: {exc}") from exc
        if current > LATEST_VERSION:
            raise StoreError(
                f"database schema version {current} is newer than this "
                f"reefly supports ({LATEST_VERSION}); upgrade reefly",
                code="schema_too_new",
            )
        if current == LATEST_VERSION:
            return
        # executescript implicitly commits any open transaction first, so
        # the transaction lives inside the script itself.
        script = ["BEGIN IMMEDIATE;"]
        script.append(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);"
        )
        for version, sql in MIGRATIONS:
            if version > current:
                script.append(sql)
        script.append("DELETE FROM schema_version;")
        script.append(
            # LATEST_VERSION is an int constant from schema.py, never user input.
            f"INSERT INTO schema_version (version) VALUES ({LATEST_VERSION});"  # noqa: S608
        )
        script.append("COMMIT;")
        try:
            self.conn.executescript("\n".join(script))
        except sqlite3.Error as exc:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise StoreError(f"migration failed: {exc}") from exc

    # -- queries ----------------------------------------------------------

    def all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Row]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> Row | None:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def scalar(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row is not None else None

    def table_exists(self, name: str) -> bool:
        return (
            self.scalar(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (name,),
            )
            is not None
        )

    # -- mutations --------------------------------------------------------

    @contextmanager
    def mutate(self, actor: str | None) -> Iterator[sqlite3.Connection]:
        """Run a mutation atomically; the actor is mandatory."""
        require_actor(actor)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def audit(
        self,
        conn: sqlite3.Connection,
        actor: str,
        action: str,
        entity: str,
        entity_code: str,
        detail: str = "",
    ) -> None:
        conn.execute(
            "INSERT INTO audit_log (at, actor, action, entity, entity_code,"
            " detail) VALUES (?, ?, ?, ?, ?, ?)",
            (now_iso(), actor, action, entity, entity_code, detail),
        )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
