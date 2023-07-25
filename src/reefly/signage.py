"""Signage: interpretive panels, accuracy review and condition issues.

A sign is a claim the aquarium makes in public, so it is governed
like one:

* Signs move draft -> in-review -> approved -> installed. Approval
  needs at least one language edition and an approver who is not the
  author; a species panel whose printed claims (conservation status,
  diet, adult size) disagree with the species profile cannot be
  approved until the claims or the profile are corrected -- the
  accuracy check compares them mechanically instead of trusting
  proofreading.
* Installed signs are reviewed on an interval. A review records the
  outcome and any claim mismatches found; ``inaccurate`` opens a
  wrong-info issue on the spot and pulls the next review in to
  thirty days, ``needs-update`` caps it at ninety.
* Condition is reported as issues (damaged, missing, faded,
  QR-broken, wrong-info, obstructed). Damaged and missing reports
  move the sign itself to that state, so coverage reporting never
  counts a panel that is not on the wall; resolving the issue is
  what puts it back. A broken QR code opens one deduplicated issue
  and marks the sign until a check passes again.
* Coverage is derived from the collection: resident species and
  occupied tanks without an installed panel, overdue reviews, open
  issues by severity, language editions across the estate, and the
  replacement-cost exposure of damaged and missing signs.
"""

from __future__ import annotations

import re

from reefly import exhibits as exhibits_mod
from reefly import keepers
from reefly import species as species_mod
from reefly import tanks as tanks_mod
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store, require_row
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_date,
    percent,
    require_not_before,
    validate_choice,
    validate_code,
    validate_float,
    validate_int,
    validate_text,
)

SIGN_KINDS = (
    "species-panel",
    "exhibit-panel",
    "wayfinding",
    "safety",
    "interactive",
    "donor",
)
SIGN_STATUSES = (
    "draft",
    "in-review",
    "approved",
    "installed",
    "damaged",
    "missing",
    "retired",
)
# Damaged/missing are reached only through an issue report, and left
# only by resolving it, so the wall state and the issue list agree.
WORKFLOW_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("in-review", "retired"),
    "in-review": ("draft", "approved", "retired"),
    "approved": ("installed", "draft", "retired"),
    "installed": ("retired",),
    "damaged": ("retired",),
    "missing": ("retired",),
    "retired": (),
}
REVIEW_OUTCOMES = ("accurate", "needs-update", "inaccurate")
ISSUE_KINDS = (
    "damaged",
    "missing",
    "faded",
    "qr-broken",
    "wrong-info",
    "obstructed",
)
ISSUE_SEVERITIES = ("low", "medium", "high")
ISSUE_STATUSES = ("open", "in-progress", "resolved")
CONSERVATION_STATUSES = (
    "least-concern",
    "near-threatened",
    "vulnerable",
    "endangered",
    "critically-endangered",
    "extinct-in-wild",
    "data-deficient",
)
DIETS = ("herbivore", "carnivore", "omnivore", "planktivore", "detritivore")
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[a-z]{2})?$")
# Printed adult size may round, but not by more than this share.
SIZE_TOLERANCE = 0.2
INACCURATE_REVIEW_DAYS = 30
NEEDS_UPDATE_REVIEW_DAYS = 90


def _require_active_keeper(store: Store, code: str, what: str) -> Row:
    keeper = keepers.get_keeper(store, code)
    if keeper["status"] != "active":
        raise ConflictError(
            f"keeper {keeper['code']} is {keeper['status']} and cannot {what}",
            code="keeper_not_active",
        )
    return keeper


def _sign_row(store: Store, code: str) -> Row:
    code = validate_code(code, "sign code")
    row = store.one("SELECT * FROM signs WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"sign {code} does not exist", code="sign_not_found")
    return row


def claim_mismatches(store: Store, sign: Row) -> list[str]:
    """Printed claims that disagree with the linked species profile."""
    if not sign["species_code"]:
        return []
    profile = species_mod.get_species(store, str(sign["species_code"]))
    mismatches: list[str] = []
    claimed_status = sign["claimed_conservation_status"]
    if claimed_status and claimed_status != profile["conservation_status"]:
        mismatches.append(
            f"conservation status printed as {claimed_status} but"
            f" profile says {profile['conservation_status']}"
        )
    claimed_diet = sign["claimed_diet"]
    if claimed_diet and claimed_diet != profile["diet"]:
        mismatches.append(
            f"diet printed as {claimed_diet} but profile says" f" {profile['diet']}"
        )
    claimed_size = sign["claimed_adult_size_cm"]
    if claimed_size is not None:
        actual = float(profile["adult_size_cm"])
        if abs(float(claimed_size) - actual) > actual * SIZE_TOLERANCE:
            mismatches.append(
                f"adult size printed as {float(claimed_size):g} cm but"
                f" profile says {actual:g} cm"
            )
    return mismatches


def _enrich_sign(store: Store, sign: Row, as_of: str) -> Row:
    sign["languages"] = [
        row["language"]
        for row in store.all(
            "SELECT language FROM sign_languages WHERE sign_code = ?"
            " ORDER BY language",
            (sign["code"],),
        )
    ]
    sign["claim_mismatches"] = claim_mismatches(store, sign)
    sign["claims_accurate"] = not sign["claim_mismatches"]
    sign["review_overdue"] = bool(
        sign["status"] in ("installed", "damaged")
        and sign["next_review_due_on"]
        and str(sign["next_review_due_on"]) < as_of
    )
    sign["open_issues"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM sign_issues WHERE sign_code = ?"
            " AND status != 'resolved'",
            (sign["code"],),
        )
        or 0
    )
    return sign


def create_sign(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    kind: str,
    author_code: str,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    species_code: str | None = None,
    material: str = "",
    review_interval_days: int = 365,
    claimed_conservation_status: str | None = None,
    claimed_diet: str | None = None,
    claimed_adult_size_cm: float | None = None,
    qr_url: str = "",
    replacement_cost_cents: int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "sign code")
    title = validate_text(title, "title")
    kind = validate_choice(kind, SIGN_KINDS, "kind")
    author = _require_active_keeper(store, author_code, "author signs")
    exhibit = exhibits_mod.get_exhibit(store, exhibit_code) if exhibit_code else None
    tank = tanks_mod.get_tank(store, tank_code) if tank_code else None
    species_row = species_mod.get_species(store, species_code) if species_code else None
    if kind == "species-panel" and species_row is None:
        raise ValidationError(
            "a species-panel must link the species it describes",
            code="species_required",
        )
    if kind in ("wayfinding", "safety") and exhibit is None and tank is None:
        raise ValidationError(
            f"a {kind} sign must be placed in an exhibit or at a tank",
            code="placement_required",
        )
    if tank is not None and exhibit is not None:
        if tank["exhibit_code"] != exhibit["code"]:
            raise ConflictError(
                f"tank {tank['code']} is in exhibit"
                f" {tank['exhibit_code']}, not {exhibit['code']}",
                code="tank_not_in_exhibit",
            )
    if tank is not None and exhibit is None:
        exhibit = exhibits_mod.get_exhibit(store, str(tank["exhibit_code"]))
    material = optional_text(material, "material", max_len=100)
    review_interval_days = validate_int(
        review_interval_days,
        "review_interval_days",
        minimum=30,
        maximum=1825,
    )
    if claimed_conservation_status is not None:
        claimed_conservation_status = validate_choice(
            claimed_conservation_status,
            CONSERVATION_STATUSES,
            "claimed_conservation_status",
        )
    if claimed_diet is not None:
        claimed_diet = validate_choice(claimed_diet, DIETS, "claimed_diet")
    if claimed_adult_size_cm is not None:
        claimed_adult_size_cm = validate_float(
            claimed_adult_size_cm,
            "claimed_adult_size_cm",
            minimum=0.1,
            maximum=5000.0,
        )
    if (
        claimed_conservation_status or claimed_diet or claimed_adult_size_cm
    ) and species_row is None:
        raise ValidationError(
            "printed species claims need a linked species to check against",
            code="species_required",
        )
    qr_url = optional_text(qr_url, "qr_url", max_len=500)
    if qr_url and not qr_url.startswith(("https://", "http://")):
        raise ValidationError("qr_url must be an http(s) URL", code="invalid_url")
    if replacement_cost_cents is not None:
        replacement_cost_cents = validate_int(
            replacement_cost_cents, "replacement_cost_cents", minimum=0
        )
    notes = optional_text(notes, "notes")
    if store.one("SELECT code FROM signs WHERE code = ?", (code,)):
        raise ConflictError(f"sign {code} already exists", code="already_exists")
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO signs (code, title, kind, exhibit_code,"
            " tank_code, species_code, author_code, material,"
            " review_interval_days, claimed_conservation_status,"
            " claimed_diet, claimed_adult_size_cm, qr_url,"
            " replacement_cost_cents, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                kind,
                exhibit["code"] if exhibit else None,
                tank["code"] if tank else None,
                species_row["code"] if species_row else None,
                author["code"],
                material,
                review_interval_days,
                claimed_conservation_status,
                claimed_diet,
                claimed_adult_size_cm,
                qr_url,
                replacement_cost_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "sign.create",
            "sign",
            code,
            f"{kind} by {author['code']}",
        )
    return get_sign(store, code)


def get_sign(store: Store, code: str, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    return _enrich_sign(store, _sign_row(store, code), day)


def list_signs(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    exhibit_code: str | None = None,
    tank_code: str | None = None,
    species_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SIGN_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, SIGN_KINDS, "kind"))
    if exhibit_code is not None:
        exhibit = exhibits_mod.get_exhibit(store, exhibit_code)
        clauses.append("exhibit_code = ?")
        params.append(exhibit["code"])
    if tank_code is not None:
        tank = tanks_mod.get_tank(store, tank_code)
        clauses.append("tank_code = ?")
        params.append(tank["code"])
    if species_code is not None:
        species_row = species_mod.get_species(store, species_code)
        clauses.append("species_code = ?")
        params.append(species_row["code"])
    sql = "SELECT * FROM signs"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY exhibit_code, tank_code, code"
    return [_enrich_sign(store, row, day) for row in store.all(sql, tuple(params))]


def update_claims(
    store: Store,
    actor: str,
    code: str,
    *,
    claimed_conservation_status: str | None = None,
    claimed_diet: str | None = None,
    claimed_adult_size_cm: float | None = None,
) -> Row:
    """Correct printed claims while the sign is still a draft."""
    sign = _sign_row(store, code)
    if sign["status"] not in ("draft", "in-review"):
        raise ConflictError(
            f"claims on a {sign['status']} sign are printed; retire and"
            " replace it instead of editing history",
            code="claims_printed",
        )
    if not sign["species_code"]:
        raise ValidationError(
            "sign has no linked species to claim about",
            code="species_required",
        )
    if claimed_conservation_status is not None:
        claimed_conservation_status = validate_choice(
            claimed_conservation_status,
            CONSERVATION_STATUSES,
            "claimed_conservation_status",
        )
    if claimed_diet is not None:
        claimed_diet = validate_choice(claimed_diet, DIETS, "claimed_diet")
    if claimed_adult_size_cm is not None:
        claimed_adult_size_cm = validate_float(
            claimed_adult_size_cm,
            "claimed_adult_size_cm",
            minimum=0.1,
            maximum=5000.0,
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE signs SET"
            " claimed_conservation_status ="
            "   COALESCE(?, claimed_conservation_status),"
            " claimed_diet = COALESCE(?, claimed_diet),"
            " claimed_adult_size_cm ="
            "   COALESCE(?, claimed_adult_size_cm),"
            " updated_at = ? WHERE code = ?",
            (
                claimed_conservation_status,
                claimed_diet,
                claimed_adult_size_cm,
                now_iso(),
                sign["code"],
            ),
        )
        store.audit(conn, actor, "sign.claims", "sign", str(sign["code"]))
    return get_sign(store, str(sign["code"]))


def add_language(
    store: Store,
    actor: str,
    code: str,
    *,
    language: str,
    translator: str = "",
    reviewed_on: str | None = None,
) -> Row:
    sign = _sign_row(store, code)
    if sign["status"] == "retired":
        raise ConflictError(f"sign {sign['code']} is retired", code="sign_retired")
    language = language.strip().lower()
    if not LANGUAGE_RE.match(language):
        raise ValidationError(
            f"language must be a code like 'en' or 'ar-eg'; got" f" {language!r}",
            code="invalid_language",
        )
    translator = optional_text(translator, "translator", max_len=100)
    reviewed = parse_date(reviewed_on, "reviewed_on") if reviewed_on else None
    if store.one(
        "SELECT language FROM sign_languages WHERE sign_code = ?" " AND language = ?",
        (sign["code"], language),
    ):
        raise ConflictError(
            f"sign {sign['code']} already has a {language} edition",
            code="already_exists",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "INSERT INTO sign_languages (sign_code, language, translator,"
            " reviewed_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (sign["code"], language, translator, reviewed, now_iso()),
        )
        store.audit(
            conn,
            actor,
            "sign.language_add",
            "sign",
            str(sign["code"]),
            language,
        )
    return get_sign(store, str(sign["code"]))


def remove_language(store: Store, actor: str, code: str, *, language: str) -> Row:
    sign = _sign_row(store, code)
    language = language.strip().lower()
    editions = store.all(
        "SELECT language FROM sign_languages WHERE sign_code = ?",
        (sign["code"],),
    )
    if language not in [row["language"] for row in editions]:
        raise NotFoundError(
            f"sign {sign['code']} has no {language} edition",
            code="language_not_found",
        )
    if sign["status"] in ("approved", "installed", "damaged") and len(editions) == 1:
        raise ConflictError(
            "an approved or installed sign must keep at least one" " language edition",
            code="last_language",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "DELETE FROM sign_languages WHERE sign_code = ?" " AND language = ?",
            (sign["code"], language),
        )
        store.audit(
            conn,
            actor,
            "sign.language_remove",
            "sign",
            str(sign["code"]),
            language,
        )
    return get_sign(store, str(sign["code"]))


def set_sign_status(
    store: Store,
    actor: str,
    code: str,
    new_status: str,
    *,
    keeper_code: str | None = None,
    on: str | None = None,
    reason: str = "",
) -> Row:
    sign = _sign_row(store, code)
    new_status = validate_choice(new_status, SIGN_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=200)
    current = str(sign["status"])
    if new_status in ("damaged", "missing"):
        raise ConflictError(
            f"a sign becomes {new_status} by reporting an issue, not by"
            " a status change",
            code="invalid_transition",
        )
    if new_status not in WORKFLOW_TRANSITIONS[current]:
        raise ConflictError(
            f"sign cannot move {current} -> {new_status}",
            code="invalid_transition",
        )
    day = date_or_today(on, "on")
    if new_status == "approved":
        if keeper_code is None:
            raise ValidationError(
                "approval needs a named approver (--keeper)",
                code="keeper_required",
            )
        approver = _require_active_keeper(store, keeper_code, "approve signs")
        if approver["code"] == sign["author_code"]:
            raise ConflictError(
                "the author cannot approve their own sign",
                code="separation_of_duties",
            )
        editions = store.scalar(
            "SELECT COUNT(*) FROM sign_languages WHERE sign_code = ?",
            (sign["code"],),
        )
        if not editions:
            raise ConflictError(
                "a sign needs at least one language edition before" " approval",
                code="language_required",
            )
        mismatches = claim_mismatches(store, sign)
        if mismatches:
            raise ConflictError(
                "printed claims disagree with the species profile: "
                + "; ".join(mismatches),
                code="claims_inaccurate",
            )
    if new_status == "retired" and not reason:
        raise ValidationError(
            "retiring a sign requires a reason", code="reason_required"
        )
    with store.mutate(actor) as conn:
        if new_status == "installed":
            conn.execute(
                "UPDATE signs SET status = 'installed', installed_on = ?,"
                " last_reviewed_on = ?, next_review_due_on = ?,"
                " status_reason = ?, updated_at = ? WHERE code = ?",
                (
                    day,
                    day,
                    add_days(day, int(sign["review_interval_days"])),
                    reason,
                    now_iso(),
                    sign["code"],
                ),
            )
        else:
            conn.execute(
                "UPDATE signs SET status = ?, status_reason = ?,"
                " updated_at = ? WHERE code = ?",
                (new_status, reason, now_iso(), sign["code"]),
            )
        store.audit(
            conn,
            actor,
            "sign.status",
            "sign",
            str(sign["code"]),
            f"{current} -> {new_status} {reason}",
        )
    return get_sign(store, str(sign["code"]), as_of=day)


# -- reviews ------------------------------------------------------------------------


def review_sign(
    store: Store,
    actor: str,
    code: str,
    *,
    reviewer_code: str,
    outcome: str,
    reviewed_on: str | None = None,
    findings: str = "",
) -> Row:
    sign = _sign_row(store, code)
    if sign["status"] not in ("installed", "damaged"):
        raise ConflictError(
            f"only an installed sign can be reviewed; {sign['code']} is"
            f" {sign['status']}",
            code="invalid_transition",
        )
    reviewer = _require_active_keeper(store, reviewer_code, "review signs")
    outcome = validate_choice(outcome, REVIEW_OUTCOMES, "outcome")
    day = date_or_today(reviewed_on, "reviewed_on")
    require_not_before(day, str(sign["installed_on"]), "reviewed_on", "installed_on")
    if sign["last_reviewed_on"]:
        require_not_before(
            day,
            str(sign["last_reviewed_on"]),
            "reviewed_on",
            "last_reviewed_on",
        )
    findings = optional_text(findings, "findings", max_len=1000)
    mismatches = claim_mismatches(store, sign)
    if mismatches and outcome == "accurate":
        raise ConflictError(
            "claims disagree with the species profile ("
            + "; ".join(mismatches)
            + "); the outcome cannot be accurate",
            code="claims_inaccurate",
        )
    if outcome == "accurate":
        interval = int(sign["review_interval_days"])
    elif outcome == "needs-update":
        interval = min(int(sign["review_interval_days"]), NEEDS_UPDATE_REVIEW_DAYS)
    else:
        interval = INACCURATE_REVIEW_DAYS
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO sign_reviews (sign_code, reviewer_code,"
            " reviewed_on, outcome, findings, mismatches, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                sign["code"],
                reviewer["code"],
                day,
                outcome,
                findings,
                "; ".join(mismatches),
                now_iso(),
            ),
        )
        review_id = int(require_row(cursor.lastrowid, "review id"))
        conn.execute(
            "UPDATE signs SET last_reviewed_on = ?,"
            " next_review_due_on = ?, updated_at = ? WHERE code = ?",
            (day, add_days(day, interval), now_iso(), sign["code"]),
        )
        if outcome == "inaccurate":
            conn.execute(
                "INSERT INTO sign_issues (sign_code, reported_by,"
                " reported_on, kind, severity, description, created_at,"
                " updated_at) VALUES (?, ?, ?, 'wrong-info', 'high', ?,"
                " ?, ?)",
                (
                    sign["code"],
                    reviewer["code"],
                    day,
                    findings or "; ".join(mismatches) or "inaccurate review",
                    now_iso(),
                    now_iso(),
                ),
            )
        store.audit(
            conn,
            actor,
            "sign.review",
            "sign",
            str(sign["code"]),
            f"{outcome} by {reviewer['code']}",
        )
    return get_review(store, review_id)


def get_review(store: Store, review_id: int) -> Row:
    row = store.one(
        "SELECT * FROM sign_reviews WHERE id = ?",
        (validate_int(review_id, "review_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"sign review {review_id} does not exist",
            code="sign_review_not_found",
        )
    row["mismatch_list"] = row["mismatches"].split("; ") if row["mismatches"] else []
    return row


def list_reviews(
    store: Store, *, sign_code: str | None = None, limit: int = 50
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=500)
    sql = "SELECT * FROM sign_reviews"
    params: list[object] = []
    if sign_code is not None:
        sign = _sign_row(store, sign_code)
        sql += " WHERE sign_code = ?"
        params.append(sign["code"])
    sql += " ORDER BY reviewed_on DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["mismatch_list"] = (
            row["mismatches"].split("; ") if row["mismatches"] else []
        )
    return rows


# -- issues and QR checks -------------------------------------------------------------


def report_issue(
    store: Store,
    actor: str,
    code: str,
    *,
    kind: str,
    reporter_code: str,
    reported_on: str | None = None,
    severity: str = "medium",
    description: str = "",
) -> Row:
    sign = _sign_row(store, code)
    if sign["status"] not in ("installed", "damaged", "missing"):
        raise ConflictError(
            f"condition issues apply to installed signs; {sign['code']}"
            f" is {sign['status']}",
            code="invalid_transition",
        )
    kind = validate_choice(kind, ISSUE_KINDS, "kind")
    severity = validate_choice(severity, ISSUE_SEVERITIES, "severity")
    reporter = _require_active_keeper(store, reporter_code, "report sign issues")
    day = date_or_today(reported_on, "reported_on")
    require_not_before(day, str(sign["installed_on"]), "reported_on", "installed_on")
    description = optional_text(description, "description", max_len=1000)
    if kind == "qr-broken" and not sign["qr_url"]:
        raise ValidationError(
            f"sign {sign['code']} has no QR code to be broken",
            code="no_qr_code",
        )
    if kind in ("damaged", "missing") and sign["status"] == kind:
        raise ConflictError(
            f"sign {sign['code']} is already reported {kind}",
            code="already_reported",
        )
    if kind == "qr-broken":
        open_qr = store.one(
            "SELECT id FROM sign_issues WHERE sign_code = ?"
            " AND kind = 'qr-broken' AND status != 'resolved'",
            (sign["code"],),
        )
        if open_qr is not None:
            raise ConflictError(
                f"sign {sign['code']} already has an open QR issue"
                f" ({open_qr['id']})",
                code="already_reported",
            )
    with store.mutate(actor) as conn:
        cursor = conn.execute(
            "INSERT INTO sign_issues (sign_code, reported_by,"
            " reported_on, kind, severity, description, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sign["code"],
                reporter["code"],
                day,
                kind,
                severity,
                description,
                now_iso(),
                now_iso(),
            ),
        )
        issue_id = int(require_row(cursor.lastrowid, "issue id"))
        if kind in ("damaged", "missing"):
            conn.execute(
                "UPDATE signs SET status = ?, status_reason = ?,"
                " updated_at = ? WHERE code = ?",
                (kind, description, now_iso(), sign["code"]),
            )
        if kind == "qr-broken":
            conn.execute(
                "UPDATE signs SET qr_status = 'broken',"
                " qr_last_checked_on = ?, updated_at = ? WHERE code = ?",
                (day, now_iso(), sign["code"]),
            )
        store.audit(
            conn,
            actor,
            "sign.issue_report",
            "sign",
            str(sign["code"]),
            f"{kind} ({severity}) by {reporter['code']}",
        )
    return get_issue(store, issue_id, as_of=day)


def get_issue(store: Store, issue_id: int, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    row = store.one(
        "SELECT i.*, s.status AS sign_status FROM sign_issues i"
        " JOIN signs s ON s.code = i.sign_code WHERE i.id = ?",
        (validate_int(issue_id, "issue_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"sign issue {issue_id} does not exist",
            code="sign_issue_not_found",
        )
    row["age_days"] = days_between(str(row["reported_on"]), day)
    return row


def list_issues(
    store: Store,
    *,
    sign_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    severity: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    day = date_or_today(as_of, "as_of")
    clauses: list[str] = []
    params: list[object] = []
    if sign_code is not None:
        sign = _sign_row(store, sign_code)
        clauses.append("i.sign_code = ?")
        params.append(sign["code"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(validate_choice(status, ISSUE_STATUSES, "status"))
    if kind is not None:
        clauses.append("i.kind = ?")
        params.append(validate_choice(kind, ISSUE_KINDS, "kind"))
    if severity is not None:
        clauses.append("i.severity = ?")
        params.append(validate_choice(severity, ISSUE_SEVERITIES, "severity"))
    sql = (
        "SELECT i.*, s.status AS sign_status FROM sign_issues i"
        " JOIN signs s ON s.code = i.sign_code"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY (i.status = 'resolved'), i.severity DESC, i.reported_on"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["age_days"] = days_between(str(row["reported_on"]), day)
    return rows


def start_issue(store: Store, actor: str, issue_id: int) -> Row:
    issue = get_issue(store, issue_id)
    if issue["status"] != "open":
        raise ConflictError(
            f"issue {issue_id} is {issue['status']}, not open",
            code="invalid_transition",
        )
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE sign_issues SET status = 'in-progress',"
            " updated_at = ? WHERE id = ?",
            (now_iso(), issue_id),
        )
        store.audit(
            conn,
            actor,
            "sign.issue_start",
            "sign",
            str(issue["sign_code"]),
            f"issue {issue_id}",
        )
    return get_issue(store, issue_id)


def resolve_issue(
    store: Store,
    actor: str,
    issue_id: int,
    *,
    keeper_code: str,
    resolution: str,
    resolved_on: str | None = None,
    cost_cents: int | None = None,
) -> Row:
    issue = get_issue(store, issue_id)
    if issue["status"] == "resolved":
        raise ConflictError(
            f"issue {issue_id} is already resolved",
            code="invalid_transition",
        )
    keeper = _require_active_keeper(store, keeper_code, "resolve sign issues")
    resolution = validate_text(resolution, "resolution", max_len=1000)
    day = date_or_today(resolved_on, "resolved_on")
    require_not_before(day, str(issue["reported_on"]), "resolved_on", "reported_on")
    if cost_cents is not None:
        cost_cents = validate_int(cost_cents, "cost_cents", minimum=0)
    sign = _sign_row(store, str(issue["sign_code"]))
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE sign_issues SET status = 'resolved',"
            " resolved_by = ?, resolved_on = ?, resolution = ?,"
            " cost_cents = ?, updated_at = ? WHERE id = ?",
            (keeper["code"], day, resolution, cost_cents, now_iso(), issue_id),
        )
        # The sign goes back on the wall only when no other open
        # damaged/missing issue still describes it.
        if issue["kind"] in ("damaged", "missing") and sign["status"] in (
            "damaged",
            "missing",
        ):
            remaining = conn.execute(
                "SELECT COUNT(*) FROM sign_issues WHERE sign_code = ?"
                " AND kind IN ('damaged', 'missing')"
                " AND status != 'resolved'",
                (sign["code"],),
            ).fetchone()[0]
            if not remaining:
                conn.execute(
                    "UPDATE signs SET status = 'installed',"
                    " status_reason = '', updated_at = ? WHERE code = ?",
                    (now_iso(), sign["code"]),
                )
        if issue["kind"] == "qr-broken":
            conn.execute(
                "UPDATE signs SET qr_status = 'ok',"
                " qr_last_checked_on = ?, updated_at = ? WHERE code = ?",
                (day, now_iso(), sign["code"]),
            )
        store.audit(
            conn,
            actor,
            "sign.issue_resolve",
            "sign",
            str(sign["code"]),
            f"issue {issue_id}: {resolution}",
        )
    return get_issue(store, issue_id, as_of=day)


def check_qr(
    store: Store,
    actor: str,
    code: str,
    *,
    keeper_code: str,
    ok: bool,
    checked_on: str | None = None,
) -> Row:
    sign = _sign_row(store, code)
    if not sign["qr_url"]:
        raise ValidationError(
            f"sign {sign['code']} has no QR code to check",
            code="no_qr_code",
        )
    keeper = _require_active_keeper(store, keeper_code, "check QR codes")
    day = date_or_today(checked_on, "checked_on")
    if sign["qr_last_checked_on"]:
        require_not_before(
            day,
            str(sign["qr_last_checked_on"]),
            "checked_on",
            "qr_last_checked_on",
        )
    if not ok:
        # Route through the issue machinery so state stays consistent;
        # an already-open QR issue just refreshes the check date.
        open_qr = store.one(
            "SELECT id FROM sign_issues WHERE sign_code = ?"
            " AND kind = 'qr-broken' AND status != 'resolved'",
            (sign["code"],),
        )
        if open_qr is None and sign["status"] in (
            "installed",
            "damaged",
            "missing",
        ):
            report_issue(
                store,
                actor,
                str(sign["code"]),
                kind="qr-broken",
                reporter_code=str(keeper["code"]),
                reported_on=day,
                severity="medium",
                description="QR check failed",
            )
            return get_sign(store, str(sign["code"]), as_of=day)
    with store.mutate(actor) as conn:
        conn.execute(
            "UPDATE signs SET qr_status = ?, qr_last_checked_on = ?,"
            " updated_at = ? WHERE code = ?",
            ("ok" if ok else "broken", day, now_iso(), sign["code"]),
        )
        store.audit(
            conn,
            actor,
            "sign.qr_check",
            "sign",
            str(sign["code"]),
            f"{'ok' if ok else 'broken'} by {keeper['code']}",
        )
    return get_sign(store, str(sign["code"]), as_of=day)


# -- due list and coverage report -----------------------------------------------------


def due_signs(store: Store, *, as_of: str | None = None) -> list[Row]:
    """Overdue reviews, stale QR checks and high-severity issues."""
    day = date_or_today(as_of, "as_of")
    rows: list[Row] = []
    for sign in list_signs(store, as_of=day):
        reasons = []
        if sign["review_overdue"]:
            reasons.append(f"review overdue since {sign['next_review_due_on']}")
        if sign["status"] == "installed" and sign["qr_url"]:
            last = sign["qr_last_checked_on"] or sign["installed_on"]
            if last and add_days(str(last), 90) < day:
                reasons.append(f"QR not checked since {last}")
            if sign["qr_status"] == "broken":
                reasons.append("QR code is broken")
        if sign["claim_mismatches"]:
            reasons.append(
                "claims disagree with profile: " + "; ".join(sign["claim_mismatches"])
            )
        if reasons:
            rows.append(
                {
                    "code": sign["code"],
                    "kind": sign["kind"],
                    "status": sign["status"],
                    "exhibit_code": sign["exhibit_code"],
                    "next_review_due_on": sign["next_review_due_on"],
                    "reason": "; ".join(reasons),
                }
            )
    return rows


def signage_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_status = {
        row["status"]: int(row["n"])
        for row in store.all("SELECT status, COUNT(*) AS n FROM signs GROUP BY status")
    }
    resident_species = store.all(
        "SELECT DISTINCT sp.species_code, s.common_name"
        " FROM specimens sp JOIN species s ON s.code = sp.species_code"
        " WHERE sp.status = 'resident' ORDER BY sp.species_code"
    )
    unsigned_species = [
        row
        for row in resident_species
        if not store.one(
            "SELECT code FROM signs WHERE species_code = ?"
            " AND kind = 'species-panel' AND status = 'installed'",
            (row["species_code"],),
        )
    ]
    occupied_tanks = store.all(
        "SELECT DISTINCT t.code AS tank_code, t.exhibit_code"
        " FROM tanks t JOIN specimens sp ON sp.tank_code = t.code"
        " AND sp.status = 'resident' ORDER BY t.code"
    )
    unsigned_tanks = [
        row
        for row in occupied_tanks
        if not store.one(
            "SELECT code FROM signs WHERE tank_code = ?" " AND status = 'installed'",
            (row["tank_code"],),
        )
    ]
    languages = store.all(
        "SELECT language, COUNT(*) AS signs FROM sign_languages"
        " GROUP BY language ORDER BY signs DESC, language"
    )
    exposure = int(
        store.scalar(
            "SELECT COALESCE(SUM(replacement_cost_cents), 0) FROM signs"
            " WHERE status IN ('damaged', 'missing')"
        )
        or 0
    )
    installed = by_status.get("installed", 0)
    return {
        "as_of": day,
        "signs_by_status": by_status,
        "installed_signs": installed,
        "review_overdue": int(
            store.scalar(
                "SELECT COUNT(*) FROM signs WHERE status IN"
                " ('installed', 'damaged')"
                " AND next_review_due_on < ?",
                (day,),
            )
            or 0
        ),
        "open_issues": int(
            store.scalar(
                "SELECT COUNT(*) FROM sign_issues" " WHERE status != 'resolved'"
            )
            or 0
        ),
        "high_severity_issues": int(
            store.scalar(
                "SELECT COUNT(*) FROM sign_issues"
                " WHERE status != 'resolved' AND severity = 'high'"
            )
            or 0
        ),
        "broken_qr": int(
            store.scalar(
                "SELECT COUNT(*) FROM signs WHERE qr_status = 'broken'"
                " AND status != 'retired'"
            )
            or 0
        ),
        "resident_species": len(resident_species),
        "species_coverage_percent": percent(
            len(resident_species) - len(unsigned_species),
            len(resident_species),
        ),
        "unsigned_species": unsigned_species,
        "occupied_tanks": len(occupied_tanks),
        "tank_coverage_percent": percent(
            len(occupied_tanks) - len(unsigned_tanks), len(occupied_tanks)
        ),
        "unsigned_tanks": unsigned_tanks,
        "languages": languages,
        "replacement_exposure_cents": exposure,
        "issue_cost_cents": int(
            store.scalar(
                "SELECT COALESCE(SUM(cost_cents), 0) FROM sign_issues"
                " WHERE status = 'resolved'"
            )
            or 0
        ),
    }
