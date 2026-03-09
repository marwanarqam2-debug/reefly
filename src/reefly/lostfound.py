"""Lost property: found items, lost reports, claims and disposition.

Every aquarium accumulates umbrellas, phones and somebody's
grandmother's brooch. Lost property is a custody problem with a
fraud problem inside it, so the module is built around both:

* **Custody by category.** A found item is logged with where and
  when it was found, a public description and a *withheld*
  distinguishing detail that never appears in listings. Retention
  runs by category -- perishables a day, medication a week,
  clothing and keys a month, cash and electronics ninety days,
  jewellery six months. Valuables (cash, jewellery, electronics,
  documents, cards, or anything worth $100+) must be stored in the
  safe, not the umbrella bin.
* **Matching is scored, not eyeballed.** A lost report is matched
  against stored items of the same category found on or after the
  loss: shared description words, the same exhibit and nearby dates
  all score, and linking a match refuses an item found before the
  loss or of another category outright.
* **Release needs proof.** A claimant must state the withheld
  detail (or, for cash, the exact amount; for documents, show ID).
  A refused claim is recorded, and after three refusals the item
  is locked: release then needs a senior keeper or manager to
  approve, because repeated guessing is what theft looks like.
* **Disposition follows the category, after retention.** Documents
  and cards go back to their issuer or are destroyed, never binned;
  medication is destroyed; perishables are disposed of; cash is
  donated only with a witness; nothing valuable leaves before its
  retention date.
"""

from __future__ import annotations

import re

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.keepers import require_active_keeper
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    median,
    now_iso,
    optional_text,
    parse_money_cents,
    today_iso,
    validate_choice,
    validate_code,
    validate_text,
)

CATEGORIES = (
    "electronics",
    "documents",
    "cards",
    "cash",
    "clothing",
    "jewellery",
    "keys",
    "medication",
    "perishable",
    "other",
)
ITEM_STATUSES = (
    "stored",
    "claimed",
    "disposed",
    "donated",
    "returned-to-issuer",
    "destroyed",
)
REPORT_STATUSES = ("open", "matched", "closed", "expired")
DISPOSITIONS = ("disposed", "donated", "returned-to-issuer", "destroyed")
RETENTION_DAYS = {
    "perishable": 1,
    "medication": 7,
    "clothing": 30,
    "keys": 30,
    "documents": 30,
    "cards": 30,
    "other": 60,
    "cash": 90,
    "electronics": 90,
    "jewellery": 180,
}
VALUABLE_CATEGORIES = ("cash", "jewellery", "electronics", "documents", "cards")
VALUABLE_VALUE_CENTS = 10_000
SAFE_LOCATION = "safe"
MAX_REFUSED_CLAIMS = 3
REPORT_STALE_DAYS = 30
_STOPWORDS = frozenset(
    {"the", "a", "an", "and", "with", "in", "on", "of", "my", "black"}
)


def is_valuable(category: str, value_cents: int) -> bool:
    return category in VALUABLE_CATEGORIES or value_cents >= VALUABLE_VALUE_CENTS


def _tokens(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z0-9]+", text.lower())
        if len(word) > 2 and word not in _STOPWORDS
    }


def match_score(report: Row, item: Row) -> int:
    """Score a stored item against a lost report; 0 means no match."""
    if report["category"] != item["category"]:
        return 0
    gap = days_between(str(report["lost_on"]), str(item["found_on"]))
    if gap < 0 or gap > REPORT_STALE_DAYS:
        return 0
    score = 10
    shared = _tokens(str(report["description"])) & _tokens(str(item["description"]))
    score += 5 * len(shared)
    if (
        report["exhibit_code"]
        and item["exhibit_code"]
        and report["exhibit_code"] == item["exhibit_code"]
    ):
        score += 10
    if gap == 0:
        score += 10
    elif gap <= 2:
        score += 5
    return score


def _item_row(store: Store, code: str) -> Row:
    code = validate_code(code, "item code")
    row = store.one("SELECT * FROM found_items WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"found item {code} does not exist", code="item_not_found")
    return row


def _report_row(store: Store, code: str) -> Row:
    code = validate_code(code, "report code")
    row = store.one("SELECT * FROM lost_reports WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"lost report {code} does not exist", code="report_not_found"
        )
    return row


def _check_exhibit(store: Store, exhibit_code: str | None) -> str | None:
    if not exhibit_code:
        return None
    exhibit_code = validate_code(exhibit_code, "exhibit code")
    if not store.one("SELECT code FROM exhibits WHERE code = ?", (exhibit_code,)):
        raise NotFoundError(
            f"exhibit {exhibit_code} does not exist",
            code="exhibit_not_found",
        )
    return exhibit_code


def log_found(
    store: Store,
    actor: str,
    *,
    code: str,
    category: str,
    description: str,
    distinguishing_detail: str = "",
    found_on: str | None = None,
    found_location: str = "",
    exhibit_code: str | None = None,
    found_by: str = "",
    storage_location: str = "lost-property store",
    estimated_value: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "item code")
    category = validate_choice(category, CATEGORIES, "category")
    description = validate_text(description, "description")
    detail = optional_text(distinguishing_detail, "distinguishing_detail")
    day = date_or_today(found_on, "found_on")
    found_location = optional_text(found_location, "found_location")
    found_by = optional_text(found_by, "found_by", max_len=100)
    storage_location = validate_text(storage_location, "storage_location")
    value_cents = (
        parse_money_cents(str(estimated_value), "estimated_value")
        if estimated_value is not None
        else 0
    )
    if value_cents < 0:
        raise ValidationError(
            "estimated value cannot be negative", code="invalid_money"
        )
    if category == "cash" and value_cents <= 0:
        raise ValidationError(
            "found cash must record the amount; it is the proof a"
            " claimant has to state",
            code="cash_amount_required",
        )
    valuable = is_valuable(category, value_cents)
    if valuable and storage_location.lower() != SAFE_LOCATION:
        raise ValidationError(
            f"a valuable {category} item must be stored in the safe,"
            f" not {storage_location!r}",
            code="safe_storage_required",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = _check_exhibit(store, exhibit_code)
        if conn.execute(
            "SELECT code FROM found_items WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"found item {code} already exists", code="item_exists")
        retention_until = add_days(day, RETENTION_DAYS[category])
        conn.execute(
            "INSERT INTO found_items (code, category, description,"
            " distinguishing_detail, found_on, found_location,"
            " exhibit_code, found_by, storage_location, status,"
            " retention_until, estimated_value_cents, valuable,"
            " disposition, disposition_on, disposition_witness,"
            " notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, 'stored', ?, ?, ?, NULL, NULL, '', ?, ?, ?)",
            (
                code,
                category,
                description,
                detail,
                day,
                found_location,
                exhibit,
                found_by,
                storage_location,
                retention_until,
                value_cents,
                int(valuable),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "item_found",
            "found_item",
            code,
            f"{category} found at {found_location or 'unknown'}"
            f" stored in {storage_location}"
            f" until {retention_until}",
        )
    return get_item(store, code)


def _decorate_item(store: Store, row: Row, *, as_of: str | None = None) -> Row:
    row = dict(row)
    day = as_of or today_iso()
    row["retention_expired"] = (
        row["status"] == "stored" and str(row["retention_until"]) < day
    )
    row["refused_claims"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM item_claims WHERE item_code = ?"
            " AND outcome = 'refused'",
            (row["code"],),
        )
        or 0
    )
    row["claim_locked"] = (
        row["status"] == "stored" and int(row["refused_claims"]) >= MAX_REFUSED_CLAIMS
    )
    return row


def get_item(store: Store, code: str, *, as_of: str | None = None) -> Row:
    item = _decorate_item(store, _item_row(store, code), as_of=as_of)
    item["claims"] = list_claims(store, item_code=code)
    item["matched_reports"] = store.all(
        "SELECT code, reporter_name, status FROM lost_reports"
        " WHERE matched_item_code = ? ORDER BY code",
        (item["code"],),
    )
    return item


def list_items(
    store: Store,
    *,
    category: str | None = None,
    status: str | None = None,
    exhibit_code: str | None = None,
    as_of: str | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, CATEGORIES, "category"))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, ITEM_STATUSES, "status"))
    if exhibit_code is not None:
        clauses.append("exhibit_code = ?")
        params.append(validate_code(exhibit_code, "exhibit code"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM found_items{where}"  # noqa: S608
        " ORDER BY found_on, code",
        tuple(params),
    )
    return [_decorate_item(store, row, as_of=as_of) for row in rows]


def report_lost(
    store: Store,
    actor: str,
    *,
    code: str,
    category: str,
    description: str,
    reporter_name: str,
    lost_on: str | None = None,
    last_seen_location: str = "",
    exhibit_code: str | None = None,
    contact: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "report code")
    category = validate_choice(category, CATEGORIES, "category")
    description = validate_text(description, "description")
    reporter_name = validate_text(reporter_name, "reporter_name")
    day = date_or_today(lost_on, "lost_on")
    last_seen_location = optional_text(last_seen_location, "last_seen_location")
    contact = optional_text(contact, "contact", max_len=200)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        exhibit = _check_exhibit(store, exhibit_code)
        if conn.execute(
            "SELECT code FROM lost_reports WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"lost report {code} already exists", code="report_exists"
            )
        conn.execute(
            "INSERT INTO lost_reports (code, category, description,"
            " reporter_name, contact, lost_on, last_seen_location,"
            " exhibit_code, status, matched_item_code, notes,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?,"
            " 'open', NULL, ?, ?, ?)",
            (
                code,
                category,
                description,
                reporter_name,
                contact,
                day,
                last_seen_location,
                exhibit,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "item_reported_lost",
            "lost_report",
            code,
            f"{category} reported lost by {reporter_name}",
        )
    return get_report(store, code)


def get_report(store: Store, code: str) -> Row:
    report = dict(_report_row(store, code))
    report["suggested_matches"] = suggest_matches(store, code)
    return report


def list_reports(store: Store, *, status: str | None = None) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM lost_reports WHERE status = ?" " ORDER BY lost_on, code",
            (validate_choice(status, REPORT_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM lost_reports ORDER BY lost_on, code")
    return [dict(row) for row in rows]


def suggest_matches(store: Store, report_code: str) -> list[Row]:
    report = _report_row(store, report_code)
    scored: list[Row] = []
    for item in list_items(store, status="stored"):
        score = match_score(report, item)
        if score > 0:
            entry = {
                "item_code": item["code"],
                "score": score,
                "description": item["description"],
                "found_on": item["found_on"],
                "found_location": item["found_location"],
            }
            scored.append(entry)
    scored.sort(key=lambda entry: (-int(entry["score"]), str(entry["item_code"])))
    return scored


def link_match(store: Store, actor: str, report_code: str, *, item_code: str) -> Row:
    with store.mutate(actor) as conn:
        report = _report_row(store, report_code)
        item = _item_row(store, item_code)
        if report["status"] not in ("open", "matched"):
            raise ConflictError(
                f"report {report['code']} is {report['status']}",
                code="report_not_open",
            )
        if item["status"] != "stored":
            raise ConflictError(
                f"item {item['code']} is {item['status']}; only a stored"
                " item can be matched",
                code="item_not_stored",
            )
        if item["category"] != report["category"]:
            raise ValidationError(
                f"a {report['category']} report cannot match a"
                f" {item['category']} item",
                code="category_mismatch",
            )
        if str(item["found_on"]) < str(report["lost_on"]):
            raise ValidationError(
                "the item was found before it was reported lost",
                code="found_before_lost",
            )
        other = conn.execute(
            "SELECT code FROM lost_reports WHERE matched_item_code = ?"
            " AND status = 'matched' AND code != ?",
            (item["code"], report["code"]),
        ).fetchone()
        if other:
            raise ConflictError(
                f"item {item['code']} is already matched to report" f" {other['code']}",
                code="item_already_matched",
            )
        conn.execute(
            "UPDATE lost_reports SET status = 'matched',"
            " matched_item_code = ?, updated_at = ? WHERE code = ?",
            (item["code"], now_iso(), report["code"]),
        )
        store.audit(
            conn,
            actor,
            "lost_matched",
            "lost_report",
            str(report["code"]),
            f"matched to item {item['code']}" f" (score {match_score(report, item)})",
        )
    return get_report(store, report_code)


def close_report(
    store: Store,
    actor: str,
    report_code: str,
    *,
    reason: str,
    expired: bool = False,
) -> Row:
    reason = validate_text(reason, "reason")
    with store.mutate(actor) as conn:
        report = _report_row(store, report_code)
        if report["status"] in ("closed", "expired"):
            raise ConflictError(
                f"report {report['code']} is already {report['status']}",
                code="report_not_open",
            )
        new_status = "expired" if expired else "closed"
        conn.execute(
            "UPDATE lost_reports SET status = ?, notes = ?,"
            " updated_at = ? WHERE code = ?",
            (new_status, reason, now_iso(), report["code"]),
        )
        store.audit(
            conn,
            actor,
            "lost_report_closed",
            "lost_report",
            str(report["code"]),
            f"{new_status}: {reason}",
        )
    return get_report(store, report_code)


def _proof_ok(item: Row, stated_detail: str, id_shown: bool) -> bool:
    category = str(item["category"])
    if category in ("documents", "cards") and id_shown:
        return True
    detail = str(item["distinguishing_detail"]).strip().lower()
    stated = stated_detail.strip().lower()
    if detail and stated:
        if detail in stated or stated in detail:
            return True
        # A claimant paraphrases; half the withheld detail's
        # significant words is proof, a guess is not.
        detail_tokens = _tokens(detail)
        if detail_tokens:
            shared = detail_tokens & _tokens(stated)
            return len(shared) * 2 >= len(detail_tokens)
    # No withheld detail was recorded: low-value items release on a
    # matching description statement, valuables never do.
    return bool(stated) and not bool(item["valuable"])


def claim_item(
    store: Store,
    actor: str,
    item_code: str,
    *,
    claimant_name: str,
    stated_detail: str = "",
    stated_amount: str | int | None = None,
    id_shown: bool = False,
    claimed_on: str | None = None,
    approved_by: str | None = None,
    notes: str = "",
) -> Row:
    claimant_name = validate_text(claimant_name, "claimant_name")
    stated_detail = optional_text(stated_detail, "stated_detail")
    day = date_or_today(claimed_on, "claimed_on")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        item = _item_row(store, item_code)
        if item["status"] != "stored":
            raise ConflictError(
                f"item {item['code']} is {item['status']}; it cannot" " be claimed",
                code="item_not_stored",
            )
        if day < str(item["found_on"]):
            raise ValidationError(
                "claim predates the item being found", code="date_order"
            )
        refused = int(
            conn.execute(
                "SELECT COUNT(*) FROM item_claims WHERE item_code = ?"
                " AND outcome = 'refused'",
                (item["code"],),
            ).fetchone()[0]
        )
        locked = refused >= MAX_REFUSED_CLAIMS
        approver_role = None
        if approved_by:
            approver = require_active_keeper(
                store, approved_by, "approve a locked claim"
            )
            approver_role = str(approver["role"])
        if item["category"] == "cash":
            stated_cents = (
                parse_money_cents(str(stated_amount), "stated_amount")
                if stated_amount is not None
                else None
            )
            proof = stated_cents == int(item["estimated_value_cents"])
            proof_kind = "amount"
        elif item["category"] in ("documents", "cards") and id_shown:
            proof = True
            proof_kind = "id"
        else:
            proof = _proof_ok(item, stated_detail, id_shown)
            proof_kind = "detail"
        if locked and approver_role not in ("senior-keeper", "manager"):
            proof = False
            proof_kind = "locked"
        outcome = "released" if proof else "refused"
        cursor = conn.execute(
            "INSERT INTO item_claims (item_code, claimant_name,"
            " claimed_on, proof_kind, outcome, approved_by, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["code"],
                claimant_name,
                day,
                proof_kind,
                outcome,
                approved_by,
                notes,
                now_iso(),
            ),
        )
        claim_id = int(cursor.lastrowid or 0)
        if outcome == "released":
            conn.execute(
                "UPDATE found_items SET status = 'claimed',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), item["code"]),
            )
            conn.execute(
                "UPDATE lost_reports SET status = 'closed',"
                " updated_at = ? WHERE matched_item_code = ?"
                " AND status = 'matched'",
                (now_iso(), item["code"]),
            )
        store.audit(
            conn,
            actor,
            f"item_claim_{outcome}",
            "found_item",
            str(item["code"]),
            f"claim by {claimant_name} {outcome}" f" (proof: {proof_kind})",
        )
    row = store.one("SELECT * FROM item_claims WHERE id = ?", (claim_id,))
    result = dict(row) if row else {}
    result["item_status"] = _item_row(store, item_code)["status"]
    return result


def list_claims(store: Store, *, item_code: str | None = None) -> list[Row]:
    if item_code is not None:
        return store.all(
            "SELECT * FROM item_claims WHERE item_code = ?" " ORDER BY claimed_on, id",
            (validate_code(item_code, "item code"),),
        )
    return store.all("SELECT * FROM item_claims ORDER BY claimed_on DESC, id DESC")


def dispose_item(
    store: Store,
    actor: str,
    item_code: str,
    *,
    disposition: str,
    disposed_on: str | None = None,
    witness: str = "",
    notes: str = "",
) -> Row:
    disposition = validate_choice(disposition, DISPOSITIONS, "disposition")
    day = date_or_today(disposed_on, "disposed_on")
    witness = optional_text(witness, "witness", max_len=100)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        item = _item_row(store, item_code)
        if item["status"] != "stored":
            raise ConflictError(
                f"item {item['code']} is {item['status']}",
                code="item_not_stored",
            )
        category = str(item["category"])
        allowed: dict[str, tuple[str, ...]] = {
            "documents": ("returned-to-issuer", "destroyed"),
            "cards": ("returned-to-issuer", "destroyed"),
            "medication": ("destroyed",),
            "perishable": ("disposed",),
            "cash": ("donated",),
        }
        if category in allowed and disposition not in allowed[category]:
            raise ValidationError(
                f"a {category} item may only be"
                f" {' or '.join(allowed[category])}, not {disposition}",
                code="disposition_not_allowed",
            )
        if disposition == "returned-to-issuer" and category not in (
            "documents",
            "cards",
        ):
            raise ValidationError(
                "only documents and cards return to an issuer",
                code="disposition_not_allowed",
            )
        # Perishables and medication may go early on hygiene grounds;
        # everything else waits out its retention.
        early_ok = category in ("perishable", "medication")
        if not early_ok and day <= str(item["retention_until"]):
            raise ConflictError(
                f"item {item['code']} is retained until"
                f" {item['retention_until']}; the owner may still come",
                code="retention_not_expired",
            )
        if bool(item["valuable"]) and not witness:
            raise ValidationError(
                "disposing of a valuable item needs a named witness",
                code="witness_required",
            )
        conn.execute(
            "UPDATE found_items SET status = ?, disposition = ?,"
            " disposition_on = ?, disposition_witness = ?,"
            " notes = CASE WHEN ? != '' THEN ? ELSE notes END,"
            " updated_at = ? WHERE code = ?",
            (
                disposition,
                disposition,
                day,
                witness,
                notes,
                notes,
                now_iso(),
                item["code"],
            ),
        )
        conn.execute(
            "UPDATE lost_reports SET status = 'expired',"
            " updated_at = ? WHERE matched_item_code = ?"
            " AND status = 'matched'",
            (now_iso(), item["code"]),
        )
        store.audit(
            conn,
            actor,
            "item_disposed",
            "found_item",
            str(item["code"]),
            f"{disposition} on {day}" + (f" witnessed by {witness}" if witness else ""),
        )
    return get_item(store, item_code)


def lostfound_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    stored = list_items(store, status="stored", as_of=day)
    stale_reports = [
        report
        for report in list_reports(store, status="open")
        if days_between(str(report["lost_on"]), day) > REPORT_STALE_DAYS
    ]
    return {
        "as_of": day,
        "retention_expired": [i for i in stored if i["retention_expired"]],
        "retention_expiring_soon": [
            i
            for i in stored
            if not i["retention_expired"]
            and days_between(day, str(i["retention_until"])) <= 7
        ],
        "claim_locked": [i for i in stored if i["claim_locked"]],
        "valuables_stored": [i for i in stored if bool(i["valuable"])],
        "stale_open_reports": stale_reports,
        "unmatched_reports": [
            r
            for r in list_reports(store, status="open")
            if not suggest_matches(store, str(r["code"]))
        ],
    }


def lostfound_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    by_status = {
        status: len(list_items(store, status=status)) for status in ITEM_STATUSES
    }
    by_category = {
        category: len(list_items(store, category=category)) for category in CATEGORIES
    }
    claimed = list_items(store, status="claimed")
    settled = sum(
        by_status[status]
        for status in (
            "claimed",
            "disposed",
            "donated",
            "returned-to-issuer",
            "destroyed",
        )
    )
    claim_days: list[int] = []
    for item in claimed:
        row = store.one(
            "SELECT claimed_on FROM item_claims WHERE item_code = ?"
            " AND outcome = 'released' ORDER BY id LIMIT 1",
            (item["code"],),
        )
        if row:
            claim_days.append(
                days_between(str(item["found_on"]), str(row["claimed_on"]))
            )
    held_value = sum(
        int(item["estimated_value_cents"])
        for item in list_items(store, status="stored")
    )
    return {
        "as_of": day,
        "items_by_status": by_status,
        "items_by_category": by_category,
        "reports_open": len(list_reports(store, status="open")),
        "reports_matched": len(list_reports(store, status="matched")),
        "reunited_percent": (
            round(100.0 * by_status["claimed"] / settled, 1) if settled else None
        ),
        "median_days_to_claim": median(claim_days),
        "stored_value_cents": held_value,
        "claims_refused": int(
            store.scalar(
                "SELECT COUNT(*) FROM item_claims" " WHERE outcome = 'refused'"
            )
            or 0
        ),
    }
