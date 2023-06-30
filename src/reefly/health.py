"""Animal health records, treatments and medication dosing.

Health checks record condition, weight and findings per specimen and
schedule the next check. Treatments are courses: a medication, a dose
basis (per litre of tank water, per kilogram of animal, or a flat
amount), a frequency and a duration. The dose for a bath treatment is
computed from the tank volume at prescription time and stored, so later
tank changes never rewrite history. Doses are administered one by one;
a course completes automatically after its final dose, can be stopped
early with a reason, and overdue doses surface on the due list.
Medication stock is consumed per administration and expired medication
is refused, mirroring feed stock rules.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

CONDITIONS = ("excellent", "good", "fair", "poor", "critical")
CHECK_KINDS = ("routine", "vet", "intake", "follow-up", "necropsy-review")
DOSE_BASES = ("per-litre", "per-kg", "flat")
COURSE_STATUSES = ("active", "completed", "stopped")
# Default interval to the next routine check, by condition found.
NEXT_CHECK_DAYS = {
    "excellent": 180,
    "good": 90,
    "fair": 30,
    "poor": 7,
    "critical": 1,
}


def record_check(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    condition: str,
    kind: str = "routine",
    checked_on: str | None = None,
    weight_kg: float | None = None,
    length_cm: float | None = None,
    findings: str = "",
    next_check_days: int | None = None,
) -> Row:
    condition = validate_choice(condition, CONDITIONS, "condition")
    kind = validate_choice(kind, CHECK_KINDS, "kind")
    checked = parse_date(checked_on, "checked_on") if checked_on else today_iso()
    weight = (
        validate_float(weight_kg, "weight_kg", minimum=0.0001, maximum=100_000)
        if weight_kg is not None
        else None
    )
    length = (
        validate_float(length_cm, "length_cm", minimum=0.01, maximum=10_000)
        if length_cm is not None
        else None
    )
    findings = optional_text(findings, "findings", max_len=1000)
    interval = (
        validate_int(next_check_days, "next_check_days", minimum=1, maximum=3650)
        if next_check_days is not None
        else NEXT_CHECK_DAYS[condition]
    )
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] in ("deceased", "transferred-out", "released"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " no health check",
                code="specimen_not_resident",
            )
        last = store.scalar(
            "SELECT MAX(checked_on) FROM health_checks" " WHERE specimen_code = ?",
            (specimen["code"],),
        )
        if last and checked < str(last):
            raise ValidationError(
                f"checked_on {checked} is before the last check {last}",
                code="date_before_last",
            )
        next_due = (date.fromisoformat(checked) + timedelta(days=interval)).isoformat()
        cursor = conn.execute(
            "INSERT INTO health_checks (specimen_code, kind, condition,"
            " checked_on, checked_by, weight_kg, length_cm, findings,"
            " next_due_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                kind,
                condition,
                checked,
                actor,
                weight,
                length,
                findings,
                next_due,
                now_iso(),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "health_check",
            "specimen",
            str(specimen["code"]),
            f"{kind} check {condition} on {checked}; next due {next_due}",
        )
    row = store.one("SELECT * FROM health_checks WHERE id = ?", (check_id,)) or {}
    previous = store.one(
        "SELECT weight_kg FROM health_checks WHERE specimen_code = ?"
        " AND id < ? AND weight_kg IS NOT NULL ORDER BY id DESC LIMIT 1",
        (row["specimen_code"], check_id),
    )
    if weight is not None and previous and previous["weight_kg"]:
        row["weight_change_percent"] = round(
            100.0
            * (weight - float(previous["weight_kg"]))
            / float(previous["weight_kg"]),
            1,
        )
    return row


def list_checks(store: Store, specimen_code: str, *, limit: int = 50) -> list[Row]:
    specimen = get_specimen(store, specimen_code)
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    return store.all(
        "SELECT * FROM health_checks WHERE specimen_code = ?"
        " ORDER BY checked_on DESC, id DESC LIMIT ?",
        (specimen["code"], limit),
    )


def checks_due(store: Store, *, on: str | None = None) -> list[Row]:
    """Resident specimens whose next health check is due or overdue.

    A specimen with no check at all is due immediately -- unexamined
    animals are exactly the ones a keeper should look at first.
    """
    reference = date.fromisoformat(on or today_iso())
    rows = store.all(
        "SELECT sp.code AS specimen_code, sp.species_code, sp.tank_code,"
        " sp.status, (SELECT MAX(next_due_on) FROM health_checks hc"
        "   WHERE hc.specimen_code = sp.code) AS next_due_on,"
        " (SELECT condition FROM health_checks hc"
        "   WHERE hc.specimen_code = sp.code"
        "   ORDER BY checked_on DESC, id DESC LIMIT 1) AS last_condition"
        " FROM specimens sp"
        " WHERE sp.status IN ('resident', 'quarantine') ORDER BY sp.code"
    )
    due = []
    for row in rows:
        if row["next_due_on"] is None:
            row["days_overdue"] = None
            row["never_checked"] = True
            due.append(row)
        elif date.fromisoformat(str(row["next_due_on"])) <= reference:
            row["days_overdue"] = (
                reference - date.fromisoformat(str(row["next_due_on"]))
            ).days
            row["never_checked"] = False
            due.append(row)
    due.sort(key=lambda r: (not r["never_checked"], -(r["days_overdue"] or 0)))
    return due


def get_medication(store: Store, code: str) -> Row:
    code = validate_code(code, "medication code")
    row = store.one("SELECT * FROM medications WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"medication {code} does not exist", code="medication_not_found"
        )
    return row


def create_medication(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    unit: str = "ml",
    stock_amount: float = 0,
    reorder_amount: float = 0,
    expires_on: str | None = None,
    withdrawal_days: int = 0,
    notes: str = "",
) -> Row:
    code = validate_code(code, "medication code")
    name = validate_text(name, "name")
    unit = validate_choice(unit, ("ml", "g", "mg", "tablets"), "unit")
    stock_amount = validate_float(stock_amount, "stock_amount", minimum=0, maximum=1e9)
    reorder_amount = validate_float(
        reorder_amount, "reorder_amount", minimum=0, maximum=1e9
    )
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    withdrawal_days = validate_int(
        withdrawal_days, "withdrawal_days", minimum=0, maximum=3650
    )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM medications WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"medication {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO medications (code, name, unit, stock_amount,"
            " reorder_amount, expires_on, withdrawal_days, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                unit,
                stock_amount,
                reorder_amount,
                expires,
                withdrawal_days,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "medication",
            code,
            f"{name} stock {stock_amount:g}{unit}",
        )
    return get_medication(store, code)


def list_medications(store: Store) -> list[Row]:
    rows = store.all("SELECT * FROM medications ORDER BY code")
    today = date.today()
    for row in rows:
        row["low_stock"] = float(row["stock_amount"]) <= float(row["reorder_amount"])
        row["expired"] = bool(
            row["expires_on"] and date.fromisoformat(str(row["expires_on"])) < today
        )
    return rows


def restock_medication(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: float,
    expires_on: str | None = None,
) -> Row:
    amount = validate_float(amount, "amount", minimum=0.0001, maximum=1e9)
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    with store.mutate(actor) as conn:
        med = get_medication(store, code)
        conn.execute(
            "UPDATE medications SET stock_amount = stock_amount + ?,"
            " expires_on = COALESCE(?, expires_on), updated_at = ?"
            " WHERE code = ?",
            (amount, expires, now_iso(), med["code"]),
        )
        store.audit(
            conn,
            actor,
            "restock",
            "medication",
            str(med["code"]),
            f"+{amount:g}{med['unit']}",
        )
    return get_medication(store, code)


def compute_dose(
    store: Store,
    *,
    basis: str,
    dose_rate: float,
    tank_code: str | None = None,
    specimen_code: str | None = None,
) -> Row:
    """Dose amount for one administration under the given basis."""
    basis = validate_choice(basis, DOSE_BASES, "dose_basis")
    dose_rate = validate_float(dose_rate, "dose_rate", minimum=0.000001, maximum=1e7)
    if basis == "flat":
        return {"basis": basis, "dose_rate": dose_rate, "dose_amount": dose_rate}
    if basis == "per-litre":
        if not tank_code:
            raise ValidationError("per-litre dosing needs a tank", code="tank_required")
        tank = tanks_mod.get_tank(store, tank_code)
        volume = float(tank["volume_litres"])
        return {
            "basis": basis,
            "dose_rate": dose_rate,
            "tank_code": tank["code"],
            "volume_litres": volume,
            "dose_amount": round(dose_rate * volume, 4),
        }
    if not specimen_code:
        raise ValidationError(
            "per-kg dosing needs a specimen", code="specimen_required"
        )
    specimen = get_specimen(store, specimen_code)
    species = store.one(
        "SELECT bioload_kg FROM species WHERE code = ?",
        (specimen["species_code"],),
    )
    mass = float(species["bioload_kg"]) * int(specimen["quantity"]) if species else 0.0
    latest = store.one(
        "SELECT weight_kg FROM health_checks WHERE specimen_code = ?"
        " AND weight_kg IS NOT NULL ORDER BY checked_on DESC, id DESC"
        " LIMIT 1",
        (specimen["code"],),
    )
    if latest and latest["weight_kg"]:
        mass = float(latest["weight_kg"])
    return {
        "basis": basis,
        "dose_rate": dose_rate,
        "specimen_code": specimen["code"],
        "mass_kg": round(mass, 4),
        "dose_amount": round(dose_rate * mass, 4),
    }


def _course_row(store: Store, course_id: int) -> Row:
    row = store.one("SELECT * FROM treatment_courses WHERE id = ?", (course_id,))
    if row is None:
        raise NotFoundError(
            f"treatment course {course_id} does not exist",
            code="course_not_found",
        )
    row["doses_given"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM treatment_doses WHERE course_id = ?",
            (course_id,),
        )
        or 0
    )
    row["doses_remaining"] = int(row["total_doses"]) - row["doses_given"]
    return row


def prescribe(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    medication_code: str,
    dose_basis: str,
    dose_rate: float,
    interval_days: int = 1,
    total_doses: int = 1,
    starts_on: str | None = None,
    diagnosis: str = "",
    notes: str = "",
) -> Row:
    interval_days = validate_int(interval_days, "interval_days", minimum=1, maximum=90)
    total_doses = validate_int(total_doses, "total_doses", minimum=1, maximum=1000)
    starts = parse_date(starts_on, "starts_on") if starts_on else today_iso()
    diagnosis = optional_text(diagnosis, "diagnosis", max_len=500)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']}",
                code="specimen_not_resident",
            )
        med = get_medication(store, medication_code)
        if med["expires_on"] and str(med["expires_on"]) < starts:
            raise ConflictError(
                f"medication {med['code']} expired on {med['expires_on']}",
                code="medication_expired",
            )
        dose = compute_dose(
            store,
            basis=dose_basis,
            dose_rate=dose_rate,
            tank_code=specimen["tank_code"],
            specimen_code=specimen["code"],
        )
        dose_amount = float(dose["dose_amount"])
        if dose_amount <= 0:
            raise ValidationError("computed dose is zero", code="zero_dose")
        needed = dose_amount * total_doses
        if float(med["stock_amount"]) < needed:
            raise ConflictError(
                f"course needs {needed:g}{med['unit']} of {med['code']}"
                f" but stock is {float(med['stock_amount']):g}{med['unit']}",
                code="insufficient_stock",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO treatment_courses (specimen_code, tank_code,"
            " medication_code, diagnosis, dose_basis, dose_rate,"
            " dose_amount, interval_days, total_doses, status, starts_on,"
            " next_due_on, prescribed_by, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
            (
                specimen["code"],
                specimen["tank_code"],
                med["code"],
                diagnosis,
                dose_basis,
                dose_rate,
                dose_amount,
                interval_days,
                total_doses,
                starts,
                starts,
                actor,
                notes,
                stamp,
                stamp,
            ),
        )
        course_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "prescribe",
            "specimen",
            str(specimen["code"]),
            f"course #{course_id}: {med['code']} {dose_amount:g}"
            f"{med['unit']} x{total_doses} every {interval_days}d"
            + (f" for {diagnosis}" if diagnosis else ""),
        )
    return _course_row(store, course_id)


def list_courses(
    store: Store,
    *,
    specimen_code: str | None = None,
    status: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if specimen_code is not None:
        clauses.append("specimen_code = ?")
        params.append(str(get_specimen(store, specimen_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, COURSE_STATUSES, "status"))
    sql = "SELECT id FROM treatment_courses"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY next_due_on, id"
    return [_course_row(store, int(r["id"])) for r in store.all(sql, tuple(params))]


def administer(
    store: Store,
    actor: str,
    course_id: int,
    *,
    given_on: str | None = None,
    notes: str = "",
) -> Row:
    given = parse_date(given_on, "given_on") if given_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        course = _course_row(store, course_id)
        if course["status"] != "active":
            raise ConflictError(
                f"course {course_id} is {course['status']}",
                code="course_not_active",
            )
        med = get_medication(store, str(course["medication_code"]))
        # Cold chain: quarantined stored stock blocks the pool.
        from reefly import coldchain as coldchain_mod

        coldchain_mod.assert_medication_usable(store, str(med["code"]))
        if med["expires_on"] and str(med["expires_on"]) < given:
            raise ConflictError(
                f"medication {med['code']} expired on {med['expires_on']}",
                code="medication_expired",
            )
        amount = float(course["dose_amount"])
        if float(med["stock_amount"]) < amount:
            raise ConflictError(
                f"medication {med['code']} stock"
                f" {float(med['stock_amount']):g}{med['unit']} is below"
                f" one dose {amount:g}{med['unit']}",
                code="insufficient_stock",
            )
        last = store.scalar(
            "SELECT MAX(given_on) FROM treatment_doses WHERE course_id = ?",
            (course_id,),
        )
        if last and given < str(last):
            raise ValidationError(
                f"given_on {given} is before the last dose {last}",
                code="date_before_last",
            )
        conn.execute(
            "UPDATE medications SET stock_amount = stock_amount - ?,"
            " updated_at = ? WHERE code = ?",
            (amount, now_iso(), med["code"]),
        )
        cursor = conn.execute(
            "INSERT INTO treatment_doses (course_id, specimen_code,"
            " medication_code, amount, given_on, given_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                course_id,
                course["specimen_code"],
                med["code"],
                amount,
                given,
                actor,
                notes,
                now_iso(),
            ),
        )
        dose_id = int(cursor.lastrowid or 0)
        given_count = int(course["doses_given"]) + 1
        if given_count >= int(course["total_doses"]):
            withdrawal_until = (
                date.fromisoformat(given) + timedelta(days=int(med["withdrawal_days"]))
            ).isoformat()
            conn.execute(
                "UPDATE treatment_courses SET status = 'completed',"
                " completed_on = ?, withdrawal_until = ?, updated_at = ?"
                " WHERE id = ?",
                (given, withdrawal_until, now_iso(), course_id),
            )
            next_due = None
        else:
            withdrawal_until = None
            next_due = (
                date.fromisoformat(given) + timedelta(days=int(course["interval_days"]))
            ).isoformat()
            conn.execute(
                "UPDATE treatment_courses SET next_due_on = ?,"
                " updated_at = ? WHERE id = ?",
                (next_due, now_iso(), course_id),
            )
        store.audit(
            conn,
            actor,
            "dose",
            "specimen",
            str(course["specimen_code"]),
            f"course #{course_id} dose {given_count}/"
            f"{course['total_doses']}: {amount:g}{med['unit']}"
            f" {med['code']} on {given}",
        )
    row = store.one("SELECT * FROM treatment_doses WHERE id = ?", (dose_id,)) or {}
    course = _course_row(store, course_id)
    row["course_status"] = course["status"]
    row["doses_given"] = course["doses_given"]
    row["doses_remaining"] = course["doses_remaining"]
    row["next_due_on"] = next_due
    row["withdrawal_until"] = withdrawal_until
    return row


def stop_course(store: Store, actor: str, course_id: int, *, reason: str) -> Row:
    reason = optional_text(reason, "reason", max_len=500)
    if not reason:
        raise ValidationError(
            "stopping a course needs a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        course = _course_row(store, course_id)
        if course["status"] != "active":
            raise ConflictError(
                f"course {course_id} is {course['status']}",
                code="course_not_active",
            )
        conn.execute(
            "UPDATE treatment_courses SET status = 'stopped',"
            " stopped_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now_iso(), course_id),
        )
        store.audit(
            conn,
            actor,
            "course_stop",
            "specimen",
            str(course["specimen_code"]),
            f"course #{course_id} stopped: {reason}",
        )
    return _course_row(store, course_id)


def doses_due(store: Store, *, on: str | None = None) -> list[Row]:
    reference = date.fromisoformat(on or today_iso())
    rows = [
        _course_row(store, int(r["id"]))
        for r in store.all(
            "SELECT id FROM treatment_courses WHERE status = 'active'"
            " AND next_due_on <= ? ORDER BY next_due_on, id",
            (reference.isoformat(),),
        )
    ]
    for row in rows:
        row["days_overdue"] = (
            reference - date.fromisoformat(str(row["next_due_on"]))
        ).days
    return rows


def specimen_health_summary(store: Store, specimen_code: str) -> Row:
    specimen = get_specimen(store, specimen_code)
    checks = list_checks(store, specimen_code, limit=5)
    courses = list_courses(store, specimen_code=specimen_code)
    return {
        "specimen_code": specimen["code"],
        "species_code": specimen["species_code"],
        "tank_code": specimen["tank_code"],
        "status": specimen["status"],
        "last_condition": checks[0]["condition"] if checks else None,
        "last_checked_on": checks[0]["checked_on"] if checks else None,
        "next_check_due_on": checks[0]["next_due_on"] if checks else None,
        "recent_checks": checks,
        "active_courses": [c for c in courses if c["status"] == "active"],
        "completed_courses": sum(1 for c in courses if c["status"] == "completed"),
        "stopped_courses": sum(1 for c in courses if c["status"] == "stopped"),
    }
