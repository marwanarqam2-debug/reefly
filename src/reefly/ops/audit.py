"""The audit trail, queryable by actor, action, entity and window."""

from __future__ import annotations

from datetime import date, timedelta

from reefly.errors import NotFoundError
from reefly.store import Row, Store
from reefly.values import parse_date, validate_int


def _window_bound(value: str, field: str, *, end: bool) -> str:
    text = value.strip()
    if len(text) == 10:
        day = parse_date(text, field)
        if end:
            return (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        return day
    # Full timestamp: validate the date part, keep the rest as given.
    parse_date(text[:10], field)
    return text


def list_audit(
    store: Store,
    *,
    actor: str | None = None,
    action: str | None = None,
    entity: str | None = None,
    code: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if actor:
        clauses.append("actor = ?")
        params.append(actor.strip())
    if action:
        clauses.append("action = ?")
        params.append(action.strip())
    if entity:
        clauses.append("entity = ?")
        params.append(entity.strip())
    if code:
        clauses.append("entity_code = ?")
        params.append(code.strip().upper())
    if since:
        clauses.append("at >= ?")
        params.append(_window_bound(since, "since", end=False))
    if until:
        bound = _window_bound(until, "until", end=True)
        clauses.append("at < ?" if len(until.strip()) == 10 else "at <= ?")
        params.append(bound)
    sql = "SELECT * FROM audit_log"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def get_audit(store: Store, audit_id: int) -> Row:
    audit_id = validate_int(audit_id, "audit_id", minimum=1)
    row = store.one("SELECT * FROM audit_log WHERE id = ?", (audit_id,))
    if row is None:
        raise NotFoundError(
            f"audit entry {audit_id} does not exist", code="audit_not_found"
        )
    return row


def audit_summary(store: Store) -> Row:
    def grouped(column: str) -> list[Row]:
        return store.all(
            f"SELECT {column} AS key, COUNT(*) AS entries FROM audit_log"  # noqa: S608
            f" GROUP BY {column} ORDER BY entries DESC, key"
        )

    bounds = store.one(
        "SELECT COUNT(*) AS total, MIN(at) AS first_at, MAX(at) AS last_at"
        " FROM audit_log"
    ) or {"total": 0, "first_at": None, "last_at": None}
    return {
        "total": int(bounds["total"]),
        "first_at": bounds["first_at"],
        "last_at": bounds["last_at"],
        "by_actor": grouped("actor"),
        "by_action": grouped("action"),
        "by_entity": grouped("entity"),
    }
