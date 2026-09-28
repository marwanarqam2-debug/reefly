"""SQLite store: connection, migrations, transactions, audit.

Conventions shared by every domain module:

* Mutations run inside :meth:`Store.mutate`, which takes
  ``BEGIN IMMEDIATE`` so concurrent writers serialise instead of
  interleaving half-finished changes.
* Every mutation writes an ``audit_log`` row naming the actor.
* The database file is created ``0600`` -- it holds operational records
  (animal health, sales, memberships) that are not world-readable.
* A write that must survive a rolled-back mutation (keeper PIN
  failed-attempt counting: the refusal itself rolls the caller's
  transaction back, and the attempt must still be recorded) is queued
  with :meth:`Store.defer_after_transaction` and flushed by
  :meth:`Store.mutate` immediately after the commit or rollback. It
  cannot be written inline on a second connection, because
  ``BEGIN IMMEDIATE`` already holds the database write lock.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from reefly.errors import StoreError
from reefly.observability import log_event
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
        # PIN presented for keeper-authenticated actions (the CLI sets
        # this from REEFLY_PIN); None means none was presented. Only
        # keepers who have enrolled a PIN are checked against it --
        # see keepers.require_active_keeper.
        self.keeper_pin: str | None = None
        self._deferred_writes: list[Callable[[], None]] = []
        # In-process overlay of keeper PIN attempt state not yet
        # flushed to keeper_credentials: keeper code ->
        # (credential set_at, failed_attempts, locked_until). Owned
        # semantically by keepers.py; it makes a lockout effective
        # immediately, even inside the transaction that triggered it.
        self.pin_attempt_state: dict[str, tuple[str, int, str | None]] = {}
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

    def defer_after_transaction(self, write: Callable[[], None]) -> None:
        """Queue ``write`` to run right after the open transaction ends.

        For bookkeeping that must persist even when the mutation that
        triggered it rolls back (PIN failed-attempt counting). The
        caller must only defer while a transaction is open; outside
        one, run the write directly.
        """
        self._deferred_writes.append(write)

    def _drain_deferred_writes(self) -> Exception | None:
        """Run queued deferred writes; return the first failure, if any."""
        queued, self._deferred_writes = self._deferred_writes, []
        failure: Exception | None = None
        for write in queued:
            try:
                write()
            except Exception as exc:  # noqa: BLE001 - reported to caller
                if failure is None:
                    failure = exc
        return failure

    @contextmanager
    def mutate(self, actor: str | None) -> Iterator[sqlite3.Connection]:
        """Run a mutation atomically; the actor is mandatory."""
        require_actor(actor)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException as exc:
            self.conn.execute("ROLLBACK")
            failure = self._drain_deferred_writes()
            if failure is not None:
                # Never mask the refusal that rolled the mutation back.
                add_note = getattr(exc, "add_note", None)  # Python 3.11+
                if add_note is not None:
                    add_note(f"deferred write after rollback failed: {failure}")
            raise
        else:
            self.conn.execute("COMMIT")
            failure = self._drain_deferred_writes()
            if failure is not None:
                raise StoreError(
                    f"mutation committed but a deferred write failed: {failure}",
                    code="deferred_write_failed",
                ) from failure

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
        log_event(
            logging.INFO,
            "mutation",
            actor=actor,
            action=action,
            entity=entity,
            entity_code=entity_code,
        )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
