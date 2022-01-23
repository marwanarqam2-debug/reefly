"""Exhibits (galleries): the visitor-facing areas that hold tanks."""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

STATUSES = ("open", "closed", "maintenance")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("closed", "maintenance"),
    "closed": ("open", "maintenance"),
    "maintenance": ("open", "closed"),
}


def get_exhibit(store: Store, code: str) -> Row:
    code = validate_code(code, "exhibit code")
    row = store.one("SELECT * FROM exhibits WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"exhibit {code} does not exist", code="exhibit_not_found")
    return row


def create_exhibit(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    theme: str = "",
    visitor_capacity: int = 0,
    opened_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "exhibit code")
    name = validate_text(name, "name")
    theme = optional_text(theme, "theme", max_len=120)
    visitor_capacity = validate_int(
        visitor_capacity, "visitor_capacity", minimum=0, maximum=100_000
    )
    opened = parse_date(opened_on, "opened_on") if opened_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM exhibits WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"exhibit {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO exhibits (code, name, theme, status, visitor_capacity,"
            " opened_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?)",
            (code, name, theme, visitor_capacity, opened, notes, stamp, stamp),
        )
        store.audit(conn, actor, "create", "exhibit", code, name)
    return get_exhibit(store, code)


def list_exhibits(store: Store, *, status: str | None = None) -> list[Row]:
    sql = (
        "SELECT e.*, COUNT(t.code) AS tank_count,"
        " COALESCE(SUM(t.volume_litres), 0) AS total_volume_litres"
        " FROM exhibits e LEFT JOIN tanks t ON t.exhibit_code = e.code"
    )
    params: tuple[str, ...] = ()
    if status is not None:
        status = validate_choice(status, STATUSES, "status")
        sql += " WHERE e.status = ?"
        params = (status,)
    sql += " GROUP BY e.code ORDER BY e.code"
    return store.all(sql, params)


def set_exhibit_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = get_exhibit(store, code)
        current = str(row["status"])
        if status == current:
            raise ConflictError(
                f"exhibit {row['code']} is already {status}", code="no_change"
            )
        if status not in TRANSITIONS[current]:
            raise ConflictError(
                f"exhibit cannot go from {current} to {status}",
                code="invalid_transition",
            )
        if status in ("closed", "maintenance"):
            active = conn.execute(
                "SELECT COUNT(*) FROM tanks WHERE exhibit_code = ?"
                " AND status = 'active'",
                (row["code"],),
            ).fetchone()[0]
            if active and status == "closed":
                raise ConflictError(
                    f"exhibit {row['code']} still has {active} active tank(s);"
                    " move or decommission them before closing",
                    code="exhibit_has_active_tanks",
                )
        conn.execute(
            "UPDATE exhibits SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), row["code"]),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "exhibit", str(row["code"]), detail)
    return get_exhibit(store, code)


def exhibit_summary(store: Store, code: str) -> Row:
    row = get_exhibit(store, code)
    tanks = store.all(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(volume_litres),0) AS litres"
        " FROM tanks WHERE exhibit_code = ? GROUP BY status",
        (row["code"],),
    )
    row["tanks_by_status"] = {str(t["status"]): int(t["n"]) for t in tanks}
    row["tank_count"] = sum(int(t["n"]) for t in tanks)
    row["total_volume_litres"] = sum(float(t["litres"]) for t in tanks)
    return row
