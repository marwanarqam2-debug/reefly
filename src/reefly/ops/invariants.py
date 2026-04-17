"""Cross-entity invariant runner.

The check SQL lives in the ``checks_*`` modules, grouped by area;
this module concatenates them in their original order and runs them
exhaustively. Import runs the checks inside its transaction and
rolls back on any violation; the ``validate`` command runs them
read-only on a live database.
"""

from __future__ import annotations

import sqlite3

from reefly.ops import (
    checks_care,
    checks_core,
    checks_facility,
    checks_venue,
    checks_visitor,
)
from reefly.store import Store

_DOMAIN_CHECKS: tuple[tuple[str, str], ...] = (
    checks_core.CHECKS
    + checks_facility.CHECKS
    + checks_venue.CHECKS
    + checks_care.CHECKS
    + checks_visitor.CHECKS
)


def domain_violations(store: Store) -> list[str]:
    """Cross-entity invariant violations in the current database.

    Empty for any database the domain modules produced. Import runs
    this inside its transaction and rolls back on any violation;
    the ``validate`` command runs it read-only on a live database.
    """
    return _domain_violations(store.conn)


def _domain_violations(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[str]:
    """Every invariant violation, exhaustively.

    The checks used to cap each query at twenty rows, which made
    ``validate`` under-report exactly when a database was badly
    broken. The full list is the honest answer; callers that only
    display violations truncate for display, not for counting.
    """
    violations: list[str] = []
    for _label, sql in _DOMAIN_CHECKS:
        if limit is not None:
            rows = conn.execute(sql + " LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(sql).fetchall()
        violations.extend(str(row[0]) for row in rows)
    return violations
