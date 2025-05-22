"""Growth curves and condition assessment.

Health checks record a weight and a length; nothing said whether
either was *right* for the animal's age. A juvenile growing at half
the expected rate and an adult quietly gaining condition both look
fine as isolated numbers. This module holds the expectation:

* A species growth profile carries the von Bertalanffy parameters
  (asymptotic length L-inf, growth coefficient K, theoretical age
  at zero length t0) and the length-weight relationship
  W = a * L^b. One active profile per species; replacing it
  retires the old one, and assessments always use the active
  profile, so correcting the science re-judges the history.
* Each specimen may carry an age basis -- a known hatch/birth date
  or an estimate -- without which no age-based judgement is made.
  Correcting the basis needs a reason and is audited.
* Measurements are raw facts (length and/or weight, method, date),
  recorded directly or synced idempotently from health checks that
  captured them. Assessment is computed on read: predicted length
  at age, length ratio, expected weight at measured length,
  condition ratio, and flags -- stunted (well under predicted
  length), slow growth (increment far under the curve's over a
  meaningful interval), over- or under-condition, and apparent
  shrinkage, which is a measurement error until proven otherwise.
* The due list works by life stage: juveniles are measured
  monthly, adults twice a year, because that is where growth
  information actually changes decisions.
"""

from __future__ import annotations

import math

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.species import get_species
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_float,
    validate_int,
)

PROFILE_STATUSES = ("active", "retired")
AGE_BASES = ("known", "estimated")
METHODS = ("tape", "calipers", "photo", "scale", "estimate")
#: Days between expected measurements by life stage.
MEASURE_INTERVAL_DAYS = {
    "egg": 7,
    "larva": 7,
    "juvenile": 30,
    "subadult": 90,
    "adult": 180,
    "senior": 90,
}
STUNTED_RATIO = 0.85
OVERCONDITION_RATIO = 1.20
UNDERCONDITION_RATIO = 0.80
SLOW_GROWTH_FRACTION = 0.5
SLOW_GROWTH_MIN_DAYS = 90
SHRINKAGE_FRACTION = 0.02


def predicted_length_cm(profile: Row, age_days: int) -> float:
    """Von Bertalanffy length at age."""
    age_years = age_days / 365.25
    linf = float(profile["linf_cm"])
    k = float(profile["k_per_year"])
    t0 = float(profile["t0_years"])
    return linf * (1 - math.exp(-k * (age_years - t0)))


def expected_weight_kg(profile: Row, length_cm: float) -> float:
    """Length-weight relationship W(g) = a * L(cm)^b, returned in kg."""
    grams = float(profile["lw_a"]) * length_cm ** float(profile["lw_b"])
    return float(grams) / 1000.0


def _profile_row(store: Store, profile_id: int) -> Row:
    profile_id = validate_int(profile_id, "profile_id", minimum=1)
    row = store.one("SELECT * FROM growth_profiles WHERE id = ?", (profile_id,))
    if row is None:
        raise NotFoundError(
            f"growth profile {profile_id} does not exist",
            code="profile_not_found",
        )
    return row


def active_profile(store: Store, species_code: str) -> Row | None:
    return store.one(
        "SELECT * FROM growth_profiles WHERE species_code = ?" " AND status = 'active'",
        (species_code,),
    )


def create_profile(
    store: Store,
    actor: str,
    *,
    species_code: str,
    linf_cm: float,
    k_per_year: float,
    lw_a: float,
    lw_b: float,
    t0_years: float = 0.0,
    source: str = "",
    replace: bool = False,
) -> Row:
    linf_cm = validate_float(linf_cm, "linf_cm", minimum=0.1, maximum=3000)
    k_per_year = validate_float(k_per_year, "k_per_year", minimum=0.001, maximum=5)
    t0_years = validate_float(t0_years, "t0_years", minimum=-5, maximum=5)
    lw_a = validate_float(lw_a, "lw_a", minimum=0.0001, maximum=1)
    lw_b = validate_float(lw_b, "lw_b", minimum=2.0, maximum=4.0)
    source = optional_text(source, "source", max_len=300)
    with store.mutate(actor) as conn:
        species = get_species(store, species_code)
        adult = float(species["adult_size_cm"])
        if linf_cm < adult * 0.8:
            raise ValidationError(
                f"L-inf {linf_cm} cm is far under the species adult"
                f" size {adult} cm; the asymptote cannot sit below"
                " the animals already in the building",
                code="linf_below_adult_size",
            )
        existing = active_profile(store, str(species["code"]))
        if existing is not None and not replace:
            raise ConflictError(
                f"{species['code']} already has active growth"
                f" profile {existing['id']}; pass replace to retire"
                " it in favour of this one",
                code="profile_already_active",
            )
        if existing is not None:
            conn.execute(
                "UPDATE growth_profiles SET status = 'retired',"
                " updated_at = ? WHERE id = ?",
                (now_iso(), existing["id"]),
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO growth_profiles (species_code, linf_cm,"
            " k_per_year, t0_years, lw_a, lw_b, status, source,"
            " created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                species["code"],
                linf_cm,
                k_per_year,
                t0_years,
                lw_a,
                lw_b,
                source,
                actor,
                stamp,
                stamp,
            ),
        )
        profile_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "growth_profile",
            "growth_profile",
            str(profile_id),
            f"{species['code']} L-inf {linf_cm} K {k_per_year}"
            + (f" replacing {existing['id']}" if existing else ""),
        )
    return _profile_row(store, profile_id)


def list_profiles(
    store: Store, *, species_code: str | None = None, status: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(str(get_species(store, species_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PROFILE_STATUSES, "status"))
    sql = "SELECT * FROM growth_profiles"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY species_code, id DESC"
    return store.all(sql, tuple(params))


def retire_profile(store: Store, actor: str, profile_id: int) -> Row:
    with store.mutate(actor) as conn:
        profile = _profile_row(store, profile_id)
        if profile["status"] != "active":
            raise ConflictError(
                f"growth profile {profile_id} is already retired",
                code="profile_not_active",
            )
        conn.execute(
            "UPDATE growth_profiles SET status = 'retired',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), profile_id),
        )
        store.audit(
            conn,
            actor,
            "growth_profile_retire",
            "growth_profile",
            str(profile_id),
            str(profile["species_code"]),
        )
    return _profile_row(store, profile_id)


def set_age_basis(
    store: Store,
    actor: str,
    specimen_code: str,
    *,
    hatch_on: str,
    basis: str = "known",
    reason: str = "",
) -> Row:
    hatch_on = parse_date(hatch_on, "hatch_on")
    basis = validate_choice(basis, AGE_BASES, "basis")
    reason = optional_text(reason, "reason", max_len=300)
    if hatch_on > today_iso():
        raise ValidationError(
            "a hatch/birth date cannot be in the future",
            code="hatch_in_future",
        )
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if hatch_on > str(specimen["acquired_on"]):
            raise ValidationError(
                f"hatch date {hatch_on} is after acquisition"
                f" {specimen['acquired_on']}",
                code="hatch_after_acquisition",
            )
        existing = store.one(
            "SELECT * FROM specimen_age_basis WHERE specimen_code = ?",
            (specimen["code"],),
        )
        if existing is not None and not reason:
            raise ConflictError(
                f"{specimen['code']} already has an age basis"
                f" ({existing['hatch_on']}, {existing['basis']});"
                " correcting it needs a reason",
                code="age_basis_exists",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO specimen_age_basis (specimen_code, hatch_on,"
            " basis, set_by, reason, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (specimen_code) DO UPDATE SET"
            " hatch_on = excluded.hatch_on, basis = excluded.basis,"
            " set_by = excluded.set_by, reason = excluded.reason,"
            " updated_at = excluded.updated_at",
            (specimen["code"], hatch_on, basis, actor, reason, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "growth_age_basis",
            "specimen",
            str(specimen["code"]),
            f"hatch {hatch_on} ({basis})" + (f": {reason}" if reason else ""),
        )
    return get_age_basis(store, specimen_code) or {}


def get_age_basis(store: Store, specimen_code: str) -> Row | None:
    specimen = get_specimen(store, specimen_code)
    return store.one(
        "SELECT * FROM specimen_age_basis WHERE specimen_code = ?",
        (specimen["code"],),
    )


def record_measurement(
    store: Store,
    actor: str,
    *,
    specimen_code: str,
    length_cm: float | None = None,
    weight_kg: float | None = None,
    measured_on: str | None = None,
    method: str = "tape",
    notes: str = "",
) -> Row:
    if length_cm is None and weight_kg is None:
        raise ValidationError(
            "a measurement needs a length, a weight, or both",
            code="measurement_empty",
        )
    if length_cm is not None:
        length_cm = validate_float(length_cm, "length_cm", minimum=0.1, maximum=3000)
    if weight_kg is not None:
        weight_kg = validate_float(
            weight_kg, "weight_kg", minimum=0.0001, maximum=100_000
        )
    method = validate_choice(method, METHODS, "method")
    day = date_or_today(measured_on, "measured_on")
    if day > today_iso():
        raise ValidationError(
            "a measurement cannot be dated in the future",
            code="measured_in_future",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        specimen = get_specimen(store, specimen_code)
        if specimen["status"] not in ("resident", "quarantine"):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']};"
                " growth is measured on live animals in the building",
                code="specimen_not_present",
            )
        if day < str(specimen["acquired_on"]):
            raise ValidationError(
                f"measurement {day} predates acquisition" f" {specimen['acquired_on']}",
                code="measured_before_acquisition",
            )
        cursor = conn.execute(
            "INSERT INTO growth_measurements (specimen_code,"
            " measured_on, length_cm, weight_kg, method,"
            " health_check_id, recorded_by, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            (
                specimen["code"],
                day,
                length_cm,
                weight_kg,
                method,
                actor,
                notes,
                now_iso(),
            ),
        )
        measurement_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "growth_measurement",
            "specimen",
            str(specimen["code"]),
            f"{length_cm} cm / {weight_kg} kg on {day}",
        )
    return _assess_one(store, measurement_id)


def sync_health_checks(store: Store, actor: str) -> Row:
    """Materialise measurements from health checks; idempotent."""
    created = 0
    with store.mutate(actor) as conn:
        rows = store.all(
            "SELECT hc.* FROM health_checks hc"
            " JOIN specimens sp ON sp.code = hc.specimen_code"
            " WHERE (hc.length_cm IS NOT NULL"
            "        OR hc.weight_kg IS NOT NULL)"
            " AND NOT EXISTS (SELECT 1 FROM growth_measurements gm"
            "   WHERE gm.health_check_id = hc.id)"
            " ORDER BY hc.id"
        )
        for row in rows:
            conn.execute(
                "INSERT INTO growth_measurements (specimen_code,"
                " measured_on, length_cm, weight_kg, method,"
                " health_check_id, recorded_by, notes, created_at)"
                " VALUES (?, ?, ?, ?, 'scale', ?, ?,"
                " 'from health check', ?)",
                (
                    row["specimen_code"],
                    row["checked_on"],
                    row["length_cm"],
                    row["weight_kg"],
                    row["id"],
                    actor,
                    now_iso(),
                ),
            )
            created += 1
        if created:
            store.audit(
                conn,
                actor,
                "growth_sync",
                "growth_measurement",
                "health_checks",
                f"synced {created} measurements",
            )
    return {"created": created}


def _assess_row(
    profile: Row | None,
    hatch_on: str | None,
    row: Row,
    previous: Row | None,
) -> Row:
    row = dict(row)
    flags: list[str] = []
    row["age_days"] = (
        days_between(hatch_on, str(row["measured_on"])) if hatch_on else None
    )
    row["predicted_length_cm"] = None
    row["length_ratio"] = None
    row["expected_weight_kg"] = None
    row["condition_ratio"] = None
    if profile is not None:
        if hatch_on and row["length_cm"] is not None:
            predicted = predicted_length_cm(profile, int(row["age_days"]))
            row["predicted_length_cm"] = round(predicted, 2)
            if predicted > 0:
                ratio = float(row["length_cm"]) / predicted
                row["length_ratio"] = round(ratio, 3)
                if ratio < STUNTED_RATIO:
                    flags.append("stunted")
            if previous is not None and previous["length_cm"] is not None and hatch_on:
                span = days_between(
                    str(previous["measured_on"]), str(row["measured_on"])
                )
                if span >= SLOW_GROWTH_MIN_DAYS:
                    expected_gain = predicted - predicted_length_cm(
                        profile,
                        days_between(hatch_on, str(previous["measured_on"])),
                    )
                    actual_gain = float(row["length_cm"]) - float(previous["length_cm"])
                    if (
                        expected_gain > 0.5
                        and actual_gain < expected_gain * SLOW_GROWTH_FRACTION
                    ):
                        flags.append("slow-growth")
        if row["length_cm"] is not None and row["weight_kg"] is not None:
            expected_w = expected_weight_kg(profile, float(row["length_cm"]))
            row["expected_weight_kg"] = round(expected_w, 4)
            ratio = float(row["weight_kg"]) / expected_w
            row["condition_ratio"] = round(ratio, 3)
            if ratio > OVERCONDITION_RATIO:
                flags.append("overcondition")
            elif ratio < UNDERCONDITION_RATIO:
                flags.append("undercondition")
    if (
        previous is not None
        and previous["length_cm"] is not None
        and row["length_cm"] is not None
        and float(row["length_cm"])
        < float(previous["length_cm"]) * (1 - SHRINKAGE_FRACTION)
    ):
        flags.append("shrinkage")
    row["flags"] = flags
    return row


def _assess_one(store: Store, measurement_id: int) -> Row:
    row = store.one(
        "SELECT * FROM growth_measurements WHERE id = ?",
        (measurement_id,),
    )
    if row is None:  # pragma: no cover - just inserted
        raise NotFoundError(
            f"measurement {measurement_id} does not exist",
            code="measurement_not_found",
        )
    specimen = get_specimen(store, str(row["specimen_code"]))
    profile = active_profile(store, str(specimen["species_code"]))
    basis = get_age_basis(store, str(row["specimen_code"]))
    previous = store.one(
        "SELECT * FROM growth_measurements WHERE specimen_code = ?"
        " AND (measured_on < ? OR (measured_on = ? AND id < ?))"
        " ORDER BY measured_on DESC, id DESC LIMIT 1",
        (
            row["specimen_code"],
            row["measured_on"],
            row["measured_on"],
            measurement_id,
        ),
    )
    return _assess_row(profile, basis["hatch_on"] if basis else None, row, previous)


def specimen_growth(store: Store, specimen_code: str) -> Row:
    specimen = get_specimen(store, specimen_code)
    profile = active_profile(store, str(specimen["species_code"]))
    basis = get_age_basis(store, specimen_code)
    rows = store.all(
        "SELECT * FROM growth_measurements WHERE specimen_code = ?"
        " ORDER BY measured_on, id",
        (specimen["code"],),
    )
    assessed: list[Row] = []
    previous: Row | None = None
    for row in rows:
        assessed.append(
            _assess_row(
                profile,
                basis["hatch_on"] if basis else None,
                row,
                previous,
            )
        )
        previous = row
    latest = assessed[-1] if assessed else None
    return {
        "specimen_code": specimen["code"],
        "species_code": specimen["species_code"],
        "life_stage": specimen["life_stage"],
        "status": specimen["status"],
        "has_profile": profile is not None,
        "profile_id": profile["id"] if profile else None,
        "hatch_on": basis["hatch_on"] if basis else None,
        "age_basis": basis["basis"] if basis else None,
        "measurements": assessed,
        "latest_flags": latest["flags"] if latest else [],
        "flagged_measurements": sum(1 for m in assessed if m["flags"]),
    }


def growth_due(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Live specimens past their life-stage measurement interval."""
    day = date_or_today(as_of, "as_of")
    rows = store.all(
        "SELECT sp.code AS specimen_code, sp.species_code,"
        " sp.tank_code, sp.life_stage,"
        " MAX(gm.measured_on) AS last_measured_on,"
        " EXISTS (SELECT 1 FROM growth_profiles gp"
        "   WHERE gp.species_code = sp.species_code"
        "   AND gp.status = 'active') AS has_profile,"
        " EXISTS (SELECT 1 FROM specimen_age_basis ab"
        "   WHERE ab.specimen_code = sp.code) AS has_age_basis"
        " FROM specimens sp"
        " LEFT JOIN growth_measurements gm"
        "   ON gm.specimen_code = sp.code"
        " WHERE sp.status IN ('resident', 'quarantine')"
        " GROUP BY sp.code ORDER BY sp.code"
    )
    due: list[Row] = []
    for row in rows:
        interval = MEASURE_INTERVAL_DAYS.get(str(row["life_stage"]), 180)
        last = row["last_measured_on"]
        if last is None:
            overdue = None
            is_due = True
        else:
            overdue = days_between(add_days(str(last), interval), day)
            is_due = overdue >= 0
        if not is_due:
            continue
        row["interval_days"] = interval
        row["days_overdue"] = overdue
        row["has_profile"] = bool(row["has_profile"])
        row["has_age_basis"] = bool(row["has_age_basis"])
        due.append(row)
    due.sort(
        key=lambda r: (
            r["days_overdue"] is not None,
            -(r["days_overdue"] or 0),
            str(r["specimen_code"]),
        )
    )
    return due


def growth_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    profiles = store.scalar(
        "SELECT COUNT(*) FROM growth_profiles WHERE status = 'active'"
    )
    measurements = store.scalar("SELECT COUNT(*) FROM growth_measurements")
    specimens = store.all(
        "SELECT code FROM specimens"
        " WHERE status IN ('resident', 'quarantine') ORDER BY code"
    )
    flagged: list[Row] = []
    assessed_count = 0
    for specimen in specimens:
        growth = specimen_growth(store, str(specimen["code"]))
        if growth["measurements"]:
            assessed_count += 1
        if growth["latest_flags"]:
            flagged.append(
                {
                    "specimen_code": growth["specimen_code"],
                    "species_code": growth["species_code"],
                    "flags": growth["latest_flags"],
                }
            )
    due = growth_due(store, as_of=day)
    return {
        "as_of": day,
        "active_profiles": int(profiles or 0),
        "measurements": int(measurements or 0),
        "specimens_measured": assessed_count,
        "specimens_flagged": len(flagged),
        "flagged_percent": (
            percent(len(flagged), assessed_count) if assessed_count else None
        ),
        "due_now": len(due),
        "flagged": flagged,
    }
