"""Breeding and larval rearing.

A breeding group pairs resident specimens of one species in one tank
(a sexed male/female pair, or a mixed group for shoaling spawners).
Groups move conditioning -> paired -> resting after a spawn, and a
rest period must pass before the next spawning is accepted, so
broodstock are not pushed. Each spawning records egg count and
fertilisation, incubates for a stated number of days, and either
hatches into a larval cohort, fails, or is discarded with a reason.

Cohorts are counted, not named: stage advances egg -> larva -> fry
-> juvenile in order, mortality/culling/transfer events adjust the
count with a reason, and survival is always current over initial.
Graduating a juvenile cohort creates a real specimen group in a
destination tank through the same placement rules as any other
animal -- tank fit, incompatibility, bioload, minimum group size.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import specimens as specimens_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.species import get_species
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

GROUP_STATUSES = ("conditioning", "paired", "resting", "retired")
GROUP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "conditioning": ("paired", "retired"),
    "paired": ("conditioning", "resting", "retired"),
    "resting": ("conditioning", "paired", "retired"),
    "retired": (),
}
SPAWN_METHODS = ("natural", "induced", "strip-spawned", "unknown")
SPAWN_STATUSES = ("incubating", "hatched", "failed", "discarded")
COHORT_STAGES = ("egg", "larva", "fry", "juvenile", "graduated", "lost")
COUNT_EVENT_KINDS = ("mortality", "cull", "transfer-out", "recount", "graduation")


def get_group(store: Store, code: str) -> Row:
    code = validate_code(code, "breeding group code")
    row = store.one("SELECT * FROM breeding_groups WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"breeding group {code} does not exist", code="breeding_group_not_found"
        )
    return row


def _check_broodstock(
    store: Store,
    specimen_code: str,
    *,
    species_code: str,
    tank_code: str,
    sex: str | None,
) -> Row:
    specimen = specimens_mod.get_specimen(store, specimen_code)
    if specimen["species_code"] != species_code:
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['species_code']},"
            f" not {species_code}",
            code="species_mismatch",
        )
    if specimen["status"] != "resident":
        raise ConflictError(
            f"specimen {specimen['code']} is {specimen['status']};"
            " broodstock must be resident",
            code="specimen_not_resident",
        )
    if specimen["tank_code"] != tank_code:
        raise ConflictError(
            f"specimen {specimen['code']} lives in {specimen['tank_code']},"
            f" not {tank_code}",
            code="specimen_not_in_tank",
        )
    if sex is not None and specimen["sex"] not in (sex, "mixed"):
        raise ConflictError(
            f"specimen {specimen['code']} is recorded as {specimen['sex']},"
            f" cannot fill the {sex} role",
            code="sex_mismatch",
        )
    if specimen["life_stage"] not in ("subadult", "adult", "senior"):
        raise ConflictError(
            f"specimen {specimen['code']} is a {specimen['life_stage']};"
            " too young to breed",
            code="specimen_too_young",
        )
    return specimen


def create_group(
    store: Store,
    actor: str,
    *,
    code: str,
    species_code: str,
    tank_code: str,
    male_specimen_code: str | None = None,
    female_specimen_code: str | None = None,
    group_specimen_code: str | None = None,
    rest_days: int = 30,
    started_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "breeding group code")
    rest_days = validate_int(rest_days, "rest_days", minimum=0, maximum=3650)
    started = parse_date(started_on, "started_on") if started_on else today_iso()
    notes = optional_text(notes, "notes")
    pair = bool(male_specimen_code and female_specimen_code)
    if pair == bool(group_specimen_code):
        raise ValidationError(
            "give either --male and --female specimens or one --group specimen",
            code="broodstock_required",
        )
    if male_specimen_code and male_specimen_code == female_specimen_code:
        raise ValidationError("male and female must be different specimens")
    with store.mutate(actor) as conn:
        species = get_species(store, species_code)
        tank = get_tank(store, tank_code)
        if tank["status"] != "active":
            raise ConflictError(
                f"tank {tank['code']} is {tank['status']}; breeding needs"
                " an active tank",
                code="tank_not_active",
            )
        if conn.execute(
            "SELECT 1 FROM breeding_groups WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"breeding group {code} already exists", code="duplicate"
            )
        members: list[Row] = []
        if pair:
            members.append(
                _check_broodstock(
                    store,
                    str(male_specimen_code),
                    species_code=str(species["code"]),
                    tank_code=str(tank["code"]),
                    sex="male",
                )
            )
            members.append(
                _check_broodstock(
                    store,
                    str(female_specimen_code),
                    species_code=str(species["code"]),
                    tank_code=str(tank["code"]),
                    sex="female",
                )
            )
        else:
            members.append(
                _check_broodstock(
                    store,
                    str(group_specimen_code),
                    species_code=str(species["code"]),
                    tank_code=str(tank["code"]),
                    sex=None,
                )
            )
            if int(members[0]["quantity"]) < 2:
                raise ConflictError(
                    "a group spawning needs at least two animals",
                    code="group_too_small",
                )
        busy = conn.execute(
            "SELECT code FROM breeding_groups WHERE status != 'retired'"
            " AND (male_specimen_code IN (?, ?) OR female_specimen_code"
            " IN (?, ?) OR group_specimen_code IN (?, ?))",
            (
                male_specimen_code or "",
                female_specimen_code or "",
                male_specimen_code or "",
                female_specimen_code or "",
                group_specimen_code or "",
                group_specimen_code or "",
            ),
        ).fetchone()
        if busy:
            raise ConflictError(
                f"broodstock already belongs to active group {busy[0]}",
                code="broodstock_busy",
            )
        stamp = now_iso()
        conn.execute(
            "INSERT INTO breeding_groups (code, species_code, tank_code,"
            " male_specimen_code, female_specimen_code,"
            " group_specimen_code, status, rest_days, started_on,"
            " last_spawned_on, notes, created_at, updated_at) VALUES"
            " (?, ?, ?, ?, ?, ?, 'conditioning', ?, ?, NULL, ?, ?, ?)",
            (
                code,
                species["code"],
                tank["code"],
                members[0]["code"] if pair else None,
                members[1]["code"] if pair else None,
                members[0]["code"] if not pair else None,
                rest_days,
                started,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "breeding_group",
            code,
            f"{species['code']} in {tank['code']} from"
            f" {', '.join(str(m['code']) for m in members)};"
            f" rest {rest_days}d between spawns",
        )
    return group_summary(store, code)


def group_summary(store: Store, code: str, *, on: str | None = None) -> Row:
    row = get_group(store, code)
    reference = date.fromisoformat(on or today_iso())
    row["spawn_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM spawning_events WHERE group_code = ?",
            (row["code"],),
        )
        or 0
    )
    row["hatched_count"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM spawning_events WHERE group_code = ?"
            " AND status = 'hatched'",
            (row["code"],),
        )
        or 0
    )
    row["juveniles_produced"] = int(
        store.scalar(
            "SELECT COALESCE(SUM(c.current_count), 0) FROM cohorts c"
            " JOIN spawning_events s ON s.id = c.spawning_id"
            " WHERE s.group_code = ? AND c.stage IN ('juvenile', 'graduated')",
            (row["code"],),
        )
        or 0
    )
    if row["last_spawned_on"]:
        ready = date.fromisoformat(str(row["last_spawned_on"])) + timedelta(
            days=int(row["rest_days"])
        )
        row["rest_until"] = ready.isoformat()
        row["rest_days_remaining"] = max(0, (ready - reference).days)
    else:
        row["rest_until"] = None
        row["rest_days_remaining"] = 0
    return row


def list_groups(
    store: Store,
    *,
    status: str | None = None,
    species_code: str | None = None,
    tank_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, GROUP_STATUSES, "status"))
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(str(get_species(store, species_code)["code"]))
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    sql = "SELECT * FROM breeding_groups"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    return store.all(sql, tuple(params))


def set_group_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, GROUP_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    if status == "retired" and not reason:
        raise ValidationError("retiring a group needs a reason", code="reason_required")
    with store.mutate(actor) as conn:
        group = get_group(store, code)
        current = str(group["status"])
        if status == current:
            raise ConflictError(
                f"group {group['code']} is already {status}", code="no_change"
            )
        if status not in GROUP_TRANSITIONS[current]:
            raise ConflictError(
                f"group cannot go from {current} to {status}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE breeding_groups SET status = ?, updated_at = ?" " WHERE code = ?",
            (status, now_iso(), group["code"]),
        )
        store.audit(
            conn,
            actor,
            "status",
            "breeding_group",
            str(group["code"]),
            f"{current} -> {status}" + (f": {reason}" if reason else ""),
        )
    return group_summary(store, code)


# -- spawning -----------------------------------------------------------


def get_spawning(store: Store, spawning_id: int) -> Row:
    spawning_id = validate_int(spawning_id, "spawning_id", minimum=1)
    row = store.one(
        "SELECT s.*, g.species_code, g.tank_code FROM spawning_events s"
        " JOIN breeding_groups g ON g.code = s.group_code WHERE s.id = ?",
        (spawning_id,),
    )
    if row is None:
        raise NotFoundError(
            f"spawning event {spawning_id} does not exist",
            code="spawning_not_found",
        )
    return row


def record_spawning(
    store: Store,
    actor: str,
    group_code: str,
    *,
    spawned_on: str | None = None,
    method: str = "natural",
    egg_count: int | None = None,
    fertilisation_percent: float | None = None,
    incubation_days: int = 7,
    notes: str = "",
) -> Row:
    spawned = parse_date(spawned_on, "spawned_on") if spawned_on else today_iso()
    method = validate_choice(method, SPAWN_METHODS, "method")
    if egg_count is not None:
        egg_count = validate_int(egg_count, "egg_count", minimum=0, maximum=10_000_000)
    if fertilisation_percent is not None:
        fertilisation_percent = validate_float(
            fertilisation_percent,
            "fertilisation_percent",
            minimum=0,
            maximum=100,
        )
    incubation_days = validate_int(
        incubation_days, "incubation_days", minimum=0, maximum=365
    )
    notes = optional_text(notes, "notes")
    expected = (
        date.fromisoformat(spawned) + timedelta(days=incubation_days)
    ).isoformat()
    with store.mutate(actor) as conn:
        group = get_group(store, group_code)
        if group["status"] != "paired":
            raise ConflictError(
                f"group {group['code']} is {group['status']}; only paired"
                " groups spawn",
                code="group_not_paired",
            )
        if group["last_spawned_on"]:
            ready = date.fromisoformat(str(group["last_spawned_on"])) + timedelta(
                days=int(group["rest_days"])
            )
            if date.fromisoformat(spawned) < ready:
                raise ConflictError(
                    f"group {group['code']} is resting until"
                    f" {ready.isoformat()} after spawning on"
                    f" {group['last_spawned_on']}",
                    code="group_resting",
                )
        cursor = conn.execute(
            "INSERT INTO spawning_events (group_code, spawned_on, method,"
            " egg_count, fertilisation_percent, incubation_days,"
            " expected_hatch_on, status, hatched_on, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'incubating', NULL,"
            " ?, ?, ?)",
            (
                group["code"],
                spawned,
                method,
                egg_count,
                fertilisation_percent,
                incubation_days,
                expected,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        spawning_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE breeding_groups SET status = 'resting',"
            " last_spawned_on = ?, updated_at = ? WHERE code = ?",
            (spawned, now_iso(), group["code"]),
        )
        store.audit(
            conn,
            actor,
            "spawn",
            "breeding_group",
            str(group["code"]),
            f"spawning {spawning_id} on {spawned} ({method})"
            + (f" ~{egg_count} eggs" if egg_count is not None else "")
            + f"; hatch expected {expected}; group resting",
        )
    return get_spawning(store, spawning_id)


def list_spawnings(
    store: Store,
    *,
    group_code: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if group_code is not None:
        clauses.append("s.group_code = ?")
        params.append(str(get_group(store, group_code)["code"]))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SPAWN_STATUSES, "status"))
    sql = (
        "SELECT s.*, g.species_code FROM spawning_events s"
        " JOIN breeding_groups g ON g.code = s.group_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY s.spawned_on DESC, s.id DESC LIMIT ?"
    params.append(limit)
    return store.all(sql, tuple(params))


def fail_spawning(
    store: Store,
    actor: str,
    spawning_id: int,
    *,
    status: str = "failed",
    reason: str = "",
) -> Row:
    status = validate_choice(status, ("failed", "discarded"), "status")
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        spawning = get_spawning(store, spawning_id)
        if spawning["status"] != "incubating":
            raise ConflictError(
                f"spawning {spawning_id} is {spawning['status']}",
                code="spawning_closed",
            )
        conn.execute(
            "UPDATE spawning_events SET status = ?, notes = ?,"
            " updated_at = ? WHERE id = ?",
            (status, reason, now_iso(), spawning_id),
        )
        store.audit(
            conn,
            actor,
            status,
            "spawning",
            str(spawning_id),
            f"{status}: {reason}",
        )
    return get_spawning(store, spawning_id)


def hatch_spawning(
    store: Store,
    actor: str,
    spawning_id: int,
    *,
    larval_tank_code: str,
    initial_count: int,
    hatched_on: str | None = None,
    notes: str = "",
) -> Row:
    """Hatch an incubating spawning into a counted larval cohort."""
    initial_count = validate_int(
        initial_count, "initial_count", minimum=1, maximum=10_000_000
    )
    hatched = parse_date(hatched_on, "hatched_on") if hatched_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        spawning = get_spawning(store, spawning_id)
        if spawning["status"] != "incubating":
            raise ConflictError(
                f"spawning {spawning_id} is {spawning['status']}",
                code="spawning_closed",
            )
        if hatched < str(spawning["spawned_on"]):
            raise ValidationError(
                "hatched_on cannot be before the spawning date",
                code="invalid_window",
            )
        if spawning["egg_count"] is not None and initial_count > int(
            spawning["egg_count"]
        ):
            raise ConflictError(
                f"cannot hatch {initial_count} larvae from"
                f" {spawning['egg_count']} eggs",
                code="hatch_exceeds_eggs",
            )
        tank = get_tank(store, larval_tank_code)
        if tank["status"] not in ("active", "quarantine"):
            raise ConflictError(
                f"larval tank {tank['code']} is {tank['status']}",
                code="tank_not_receiving",
            )
        species = get_species(store, str(spawning["species_code"]))
        if species["salinity_class"] != tank["salinity_class"]:
            raise ConflictError(
                f"{species['code']} is {species['salinity_class']} but tank"
                f" {tank['code']} is {tank['salinity_class']}",
                code="tank_fit",
            )
        conn.execute(
            "UPDATE spawning_events SET status = 'hatched', hatched_on = ?,"
            " updated_at = ? WHERE id = ?",
            (hatched, now_iso(), spawning_id),
        )
        cursor = conn.execute(
            "INSERT INTO cohorts (spawning_id, species_code, tank_code,"
            " stage, initial_count, current_count, hatched_on,"
            " stage_changed_on, graduated_specimen_code, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, 'larva', ?, ?, ?,"
            " ?, NULL, ?, ?, ?)",
            (
                spawning_id,
                species["code"],
                tank["code"],
                initial_count,
                initial_count,
                hatched,
                hatched,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        cohort_id = int(cursor.lastrowid or 0)
        hatch_rate = (
            percent(initial_count, int(spawning["egg_count"]))
            if spawning["egg_count"]
            else None
        )
        store.audit(
            conn,
            actor,
            "hatch",
            "spawning",
            str(spawning_id),
            f"hatched {initial_count} larvae into {tank['code']} on"
            f" {hatched} as cohort {cohort_id}"
            + (f" ({hatch_rate}% of eggs)" if hatch_rate is not None else ""),
        )
    row = cohort_summary(store, cohort_id)
    row["hatch_rate_percent"] = hatch_rate
    return row


# -- cohorts ------------------------------------------------------------


def get_cohort(store: Store, cohort_id: int) -> Row:
    cohort_id = validate_int(cohort_id, "cohort_id", minimum=1)
    row = store.one("SELECT * FROM cohorts WHERE id = ?", (cohort_id,))
    if row is None:
        raise NotFoundError(
            f"cohort {cohort_id} does not exist", code="cohort_not_found"
        )
    return row


def cohort_summary(store: Store, cohort_id: int, *, on: str | None = None) -> Row:
    row = get_cohort(store, cohort_id)
    reference = date.fromisoformat(on or today_iso())
    row["survival_percent"] = percent(
        int(row["current_count"]), int(row["initial_count"])
    )
    row["age_days"] = (reference - date.fromisoformat(str(row["hatched_on"]))).days
    row["days_in_stage"] = (
        reference - date.fromisoformat(str(row["stage_changed_on"]))
    ).days
    row["events"] = store.all(
        "SELECT * FROM cohort_events WHERE cohort_id = ? ORDER BY id",
        (cohort_id,),
    )
    return row


def list_cohorts(
    store: Store,
    *,
    stage: str | None = None,
    species_code: str | None = None,
    tank_code: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[str] = []
    if stage is not None:
        clauses.append("stage = ?")
        params.append(validate_choice(stage, COHORT_STAGES, "stage"))
    if species_code is not None:
        clauses.append("species_code = ?")
        params.append(str(get_species(store, species_code)["code"]))
    if tank_code is not None:
        clauses.append("tank_code = ?")
        params.append(str(get_tank(store, tank_code)["code"]))
    sql = "SELECT * FROM cohorts"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY hatched_on, id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["survival_percent"] = percent(
            int(row["current_count"]), int(row["initial_count"])
        )
    return rows


def advance_cohort(
    store: Store,
    actor: str,
    cohort_id: int,
    *,
    stage: str,
    on: str | None = None,
    notes: str = "",
) -> Row:
    """Move a cohort one stage forward (larva -> fry -> juvenile)."""
    stage = validate_choice(stage, COHORT_STAGES, "stage")
    changed = parse_date(on, "on") if on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        cohort = get_cohort(store, cohort_id)
        current = str(cohort["stage"])
        if current in ("graduated", "lost"):
            raise ConflictError(
                f"cohort {cohort_id} is {current}", code="cohort_closed"
            )
        order = ("egg", "larva", "fry", "juvenile")
        if stage not in order or order.index(stage) != order.index(current) + 1:
            raise ConflictError(
                f"cohort stages advance in order; {current} cannot become" f" {stage}",
                code="invalid_transition",
            )
        if int(cohort["current_count"]) < 1:
            raise ConflictError("an empty cohort cannot advance", code="cohort_empty")
        conn.execute(
            "UPDATE cohorts SET stage = ?, stage_changed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (stage, changed, now_iso(), cohort_id),
        )
        conn.execute(
            "INSERT INTO cohort_events (cohort_id, kind, quantity,"
            " count_after, event_on, actor, reason, created_at) VALUES"
            " (?, 'stage', 0, ?, ?, ?, ?, ?)",
            (
                cohort_id,
                cohort["current_count"],
                changed,
                actor,
                f"{current} -> {stage}" + (f": {notes}" if notes else ""),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "stage",
            "cohort",
            str(cohort_id),
            f"{current} -> {stage} on {changed} with"
            f" {cohort['current_count']} animals"
            f" ({percent(int(cohort['current_count']), int(cohort['initial_count']))}%"
            " survival)",
        )
    return cohort_summary(store, cohort_id, on=changed)


def adjust_cohort_count(
    store: Store,
    actor: str,
    cohort_id: int,
    *,
    kind: str,
    quantity: int,
    on: str | None = None,
    reason: str = "",
) -> Row:
    """Record mortality/cull/transfer-out, or a recount correction.

    ``recount`` sets the count to ``quantity`` (a fresh census);
    the other kinds subtract ``quantity``. Reaching zero marks the
    cohort lost unless it already graduated.
    """
    kind = validate_choice(kind, COUNT_EVENT_KINDS, "kind")
    if kind == "graduation":
        raise ValidationError(
            "use graduate to move juveniles into a specimen group",
            code="use_graduate",
        )
    quantity = validate_int(quantity, "quantity", minimum=0, maximum=10_000_000)
    event_on = parse_date(on, "on") if on else today_iso()
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        cohort = get_cohort(store, cohort_id)
        if cohort["stage"] in ("graduated", "lost"):
            raise ConflictError(
                f"cohort {cohort_id} is {cohort['stage']}",
                code="cohort_closed",
            )
        current = int(cohort["current_count"])
        if kind == "recount":
            if quantity > int(cohort["initial_count"]):
                raise ConflictError(
                    f"recount {quantity} exceeds the cohort's initial"
                    f" {cohort['initial_count']}",
                    code="count_exceeded",
                )
            new_count = quantity
            delta = new_count - current
        else:
            if quantity < 1:
                raise ValidationError(f"{kind} quantity must be at least 1")
            if quantity > current:
                raise ConflictError(
                    f"cannot record {quantity} {kind} from a cohort of" f" {current}",
                    code="count_exceeded",
                )
            new_count = current - quantity
            delta = -quantity
        stage = "lost" if new_count == 0 else str(cohort["stage"])
        conn.execute(
            "UPDATE cohorts SET current_count = ?, stage = ?,"
            " updated_at = ? WHERE id = ?",
            (new_count, stage, now_iso(), cohort_id),
        )
        conn.execute(
            "INSERT INTO cohort_events (cohort_id, kind, quantity,"
            " count_after, event_on, actor, reason, created_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?)",
            (cohort_id, kind, delta, new_count, event_on, actor, reason, now_iso()),
        )
        store.audit(
            conn,
            actor,
            kind,
            "cohort",
            str(cohort_id),
            f"{kind} {delta:+d} on {event_on}: {current} -> {new_count}"
            f" ({percent(new_count, int(cohort['initial_count']))}%"
            f" survival): {reason}",
        )
    return cohort_summary(store, cohort_id, on=event_on)


def graduate_cohort(
    store: Store,
    actor: str,
    cohort_id: int,
    *,
    specimen_code: str,
    destination_tank_code: str,
    quantity: int | None = None,
    on: str | None = None,
) -> Row:
    """Move juveniles into a named specimen group in a display tank.

    Placement runs the full specimen rules (tank fit, resident
    incompatibility, bioload, minimum group size) inside this
    transaction; the cohort count drops by the graduated quantity
    and the cohort closes once empty.
    """
    specimen_code = validate_code(specimen_code, "specimen code")
    graduated_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        cohort = get_cohort(store, cohort_id)
        if cohort["stage"] != "juvenile":
            raise ConflictError(
                f"cohort {cohort_id} is at {cohort['stage']}; only"
                " juveniles graduate",
                code="cohort_not_juvenile",
            )
        moving = (
            validate_int(quantity, "quantity", minimum=1, maximum=10_000_000)
            if quantity is not None
            else int(cohort["current_count"])
        )
        if moving > int(cohort["current_count"]):
            raise ConflictError(
                f"cohort holds {cohort['current_count']}, cannot graduate" f" {moving}",
                code="count_exceeded",
            )
        species = get_species(store, str(cohort["species_code"]))
        tank = get_tank(store, destination_tank_code)
        if conn.execute(
            "SELECT 1 FROM specimens WHERE code = ?", (specimen_code,)
        ).fetchone():
            raise ConflictError(
                f"specimen {specimen_code} already exists", code="duplicate"
            )
        specimens_mod.check_placement(store, species, tank, moving)
        stamp = now_iso()
        conn.execute(
            "INSERT INTO specimens (code, species_code, tank_code, name,"
            " quantity, sex, life_stage, status, acquired_on, source,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, '', ?,"
            " 'mixed', 'juvenile', 'resident', ?, ?, ?, ?, ?)",
            (
                specimen_code,
                species["code"],
                tank["code"],
                moving,
                graduated_on,
                f"bred in-house, cohort {cohort_id}",
                f"graduated from cohort {cohort_id} on {graduated_on}",
                stamp,
                stamp,
            ),
        )
        remaining = int(cohort["current_count"]) - moving
        stage = "graduated" if remaining == 0 else "juvenile"
        conn.execute(
            "UPDATE cohorts SET current_count = ?, stage = ?,"
            " graduated_specimen_code = ?, stage_changed_on = ?,"
            " updated_at = ? WHERE id = ?",
            (remaining, stage, specimen_code, graduated_on, now_iso(), cohort_id),
        )
        conn.execute(
            "INSERT INTO cohort_events (cohort_id, kind, quantity,"
            " count_after, event_on, actor, reason, created_at) VALUES"
            " (?, 'graduation', ?, ?, ?, ?, ?, ?)",
            (
                cohort_id,
                -moving,
                remaining,
                graduated_on,
                actor,
                f"graduated as {specimen_code} into {tank['code']}",
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "graduate",
            "cohort",
            str(cohort_id),
            f"{moving} juveniles graduated as {specimen_code} into"
            f" {tank['code']} on {graduated_on}; {remaining} remain",
        )
        store.audit(
            conn,
            actor,
            "create",
            "specimen",
            specimen_code,
            f"{moving} x {species['code']} bred in-house (cohort"
            f" {cohort_id}) into {tank['code']}",
        )
    row = cohort_summary(store, cohort_id, on=graduated_on)
    row["specimen"] = specimens_mod.get_specimen(store, specimen_code)
    row["graduated_quantity"] = moving
    return row


def overdue_hatches(store: Store, *, on: str | None = None) -> list[Row]:
    reference = date.fromisoformat(on or today_iso())
    rows = store.all(
        "SELECT s.*, g.species_code FROM spawning_events s"
        " JOIN breeding_groups g ON g.code = s.group_code"
        " WHERE s.status = 'incubating' AND s.expected_hatch_on < ?"
        " ORDER BY s.expected_hatch_on",
        (reference.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (
            reference - date.fromisoformat(str(row["expected_hatch_on"]))
        ).days
    return rows


def breeding_report(store: Store, *, on: str | None = None) -> Row:
    reference = on or today_iso()
    parse_date(reference, "on")
    by_species: dict[str, Row] = {}
    for row in store.all(
        "SELECT g.species_code AS species, COUNT(*) AS spawns,"
        " SUM(CASE WHEN s.status = 'hatched' THEN 1 ELSE 0 END) AS hatched,"
        " SUM(CASE WHEN s.status = 'failed' THEN 1 ELSE 0 END) AS failed,"
        " COALESCE(SUM(s.egg_count), 0) AS eggs"
        " FROM spawning_events s JOIN breeding_groups g"
        " ON g.code = s.group_code GROUP BY g.species_code"
        " ORDER BY g.species_code"
    ):
        entry: Row = dict(row)
        entry["hatch_success_percent"] = percent(
            int(row["hatched"]), int(row["spawns"])
        )
        by_species[str(row["species"])] = entry
    cohorts_by_stage = {
        str(r["stage"]): {
            "cohorts": int(r["cohorts"]),
            "animals": int(r["animals"] or 0),
        }
        for r in store.all(
            "SELECT stage, COUNT(*) AS cohorts,"
            " SUM(current_count) AS animals FROM cohorts GROUP BY stage"
        )
    }
    survival = store.one(
        "SELECT COALESCE(SUM(initial_count), 0) AS initial,"
        " COALESCE(SUM(current_count), 0) AS current FROM cohorts"
        " WHERE stage IN ('juvenile', 'graduated')"
    ) or {"initial": 0, "current": 0}
    return {
        "as_of": reference,
        "groups_by_status": {
            str(r["status"]): int(r["n"])
            for r in store.all(
                "SELECT status, COUNT(*) AS n FROM breeding_groups" " GROUP BY status"
            )
        },
        "by_species": by_species,
        "cohorts_by_stage": cohorts_by_stage,
        "juvenile_survival_percent": percent(
            int(survival["current"]), int(survival["initial"])
        ),
        "overdue_hatches": len(overdue_hatches(store, on=reference)),
    }
