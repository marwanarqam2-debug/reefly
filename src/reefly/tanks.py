"""Tanks and life-support systems: volume, salinity class, capacity.

A tank's salinity class and temperature band are the contract every
resident species is checked against; its bioload capacity caps the total
animal mass it may hold. Status changes follow a small state machine --
a decommissioned tank is final.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError
from reefly.exhibits import get_exhibit
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_range,
    validate_text,
)

SALINITY_CLASSES = ("fresh", "brackish", "marine")
STATUSES = ("active", "quarantine", "maintenance", "decommissioned")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("quarantine", "maintenance", "decommissioned"),
    "quarantine": ("active", "maintenance", "decommissioned"),
    "maintenance": ("active", "quarantine", "decommissioned"),
    "decommissioned": (),
}
# Plausible temperature bands per salinity class, used as sanity rails so
# a typo (e.g. 250 C) cannot silently poison later species checks.
TEMP_RAILS = {"fresh": (0.0, 35.0), "brackish": (0.0, 35.0), "marine": (0.0, 35.0)}


def get_tank(store: Store, code: str) -> Row:
    code = validate_code(code, "tank code")
    row = store.one("SELECT * FROM tanks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"tank {code} does not exist", code="tank_not_found")
    return row


def create_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    exhibit_code: str,
    name: str,
    volume_litres: float,
    salinity_class: str,
    temp_min_c: float,
    temp_max_c: float,
    bioload_capacity_kg: float,
    status: str = "active",
    commissioned_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "tank code")
    name = validate_text(name, "name")
    volume_litres = validate_float(
        volume_litres, "volume_litres", minimum=1, maximum=100_000_000
    )
    salinity_class = validate_choice(salinity_class, SALINITY_CLASSES, "salinity_class")
    low, high = TEMP_RAILS[salinity_class]
    temp_min_c = validate_float(temp_min_c, "temp_min_c", minimum=low, maximum=high)
    temp_max_c = validate_float(temp_max_c, "temp_max_c", minimum=low, maximum=high)
    validate_range(temp_min_c, temp_max_c, "temperature")
    bioload_capacity_kg = validate_float(
        bioload_capacity_kg, "bioload_capacity_kg", minimum=0.01, maximum=1_000_000
    )
    status = validate_choice(status, STATUSES, "status")
    if status == "decommissioned":
        raise ConflictError(
            "a tank cannot be created decommissioned", code="invalid_status"
        )
    commissioned = (
        parse_date(commissioned_on, "commissioned_on")
        if commissioned_on
        else today_iso()
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = get_exhibit(store, exhibit_code)
        if exhibit["status"] == "closed":
            raise ConflictError(
                f"exhibit {exhibit['code']} is closed; tanks cannot be added",
                code="exhibit_closed",
            )
        if conn.execute("SELECT 1 FROM tanks WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"tank {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO tanks (code, exhibit_code, name, volume_litres,"
            " salinity_class, temp_min_c, temp_max_c, bioload_capacity_kg,"
            " status, commissioned_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                exhibit["code"],
                name,
                volume_litres,
                salinity_class,
                temp_min_c,
                temp_max_c,
                bioload_capacity_kg,
                status,
                commissioned,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "tank",
            code,
            f"{salinity_class} {volume_litres:g}L in {exhibit['code']}",
        )
    return get_tank(store, code)


def list_tanks(
    store: Store,
    *,
    exhibit_code: str | None = None,
    status: str | None = None,
    salinity_class: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, STATUSES, "status"))
    if salinity_class is not None:
        clauses.append("salinity_class = ?")
        params.append(
            validate_choice(salinity_class, SALINITY_CLASSES, "salinity_class")
        )
    sql = "SELECT * FROM tanks"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def resident_bioload_kg(store: Store, tank_code: str) -> float:
    """Current animal mass in a tank (0 until specimens exist)."""
    if not store.table_exists("specimens"):
        return 0.0
    value = store.scalar(
        "SELECT COALESCE(SUM(s.bioload_kg * sp.quantity), 0)"
        " FROM specimens sp JOIN species s ON s.code = sp.species_code"
        " WHERE sp.tank_code = ? AND sp.status IN ('resident', 'quarantine')",
        (tank_code,),
    )
    return float(value or 0.0)


def resident_count(store: Store, tank_code: str) -> int:
    if not store.table_exists("specimens"):
        return 0
    value = store.scalar(
        "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
        " WHERE tank_code = ? AND status IN ('resident', 'quarantine')",
        (tank_code,),
    )
    return int(value or 0)


def tank_summary(store: Store, code: str) -> Row:
    row = get_tank(store, code)
    load = resident_bioload_kg(store, str(row["code"]))
    row["resident_count"] = resident_count(store, str(row["code"]))
    row["bioload_kg"] = round(load, 3)
    row["bioload_percent"] = percent(load, float(row["bioload_capacity_kg"]))
    row["bioload_headroom_kg"] = round(float(row["bioload_capacity_kg"]) - load, 3)
    return row


def set_tank_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        row = get_tank(store, code)
        current = str(row["status"])
        if status == current:
            raise ConflictError(
                f"tank {row['code']} is already {status}", code="no_change"
            )
        if status not in TRANSITIONS[current]:
            raise ConflictError(
                f"tank cannot go from {current} to {status}; decommissioned "
                "is final",
                code="invalid_transition",
            )
        if status in ("maintenance", "decommissioned"):
            residents = resident_count(store, str(row["code"]))
            if residents:
                raise ConflictError(
                    f"tank {row['code']} still holds {residents} resident(s);"
                    " transfer them out first",
                    code="tank_occupied",
                )
        conn.execute(
            "UPDATE tanks SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), row["code"]),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "tank", str(row["code"]), detail)
    return get_tank(store, code)
