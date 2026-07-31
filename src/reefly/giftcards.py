"""Gift cards: stored value with a ledger, expiry and breakage.

A gift card is a liability the aquarium carries until a guest
spends it, so every cent is ledgered: issue, reload, redeem,
return-credit, refund, transfer and expiry each append a signed
transaction carrying the balance after it, and the card's balance
is always the sum of its ledger. The rules differ by kind,
because the money differs:

* **Gift cards** are bought: $5 to $500 at issue, reloadable up
  to a $1,000 balance cap, valid for years. An untouched card can
  be refunded to its purchaser; once partly spent it cannot --
  the value now belongs to the holder.
* **Promotional cards** are given: capped at $100, short-lived,
  never reloadable and never refundable to cash, so a promotion
  cannot be laundered into money.
* **Compensation cards** settle a complaint: the reference to the
  case is required, and they follow promotional expiry discipline
  without the value cap.

Expiry is a sweep, not a surprise: redeeming past the expiry date
is refused, the sweep recognises the unspent balance as breakage
and zeroes the card, and a card swept within the grace window can
be reactivated with its balance restored -- the ledger shows both
movements, so breakage is never quietly rewritten. A lost card is
frozen, then replaced: the balance transfers to a new code and
the old card is dead. Freezing is a fraud control, so unfreezing
takes a second person. Redemption can settle a real sleepover
booking balance directly, capped at what the booking still owes,
so stored value and bookings cannot drift apart.
"""

from __future__ import annotations

import re
import sqlite3

from reefly import sleepovers
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    add_months,
    date_or_today,
    days_between,
    format_money,
    now_iso,
    optional_text,
    parse_money_cents,
    percent,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

CARD_KINDS = ("gift", "promotional", "compensation")
CARD_STATUSES = ("active", "frozen", "exhausted", "expired", "replaced", "cancelled")
TXN_KINDS = (
    "issue",
    "reload",
    "redeem",
    "return-credit",
    "refund",
    "transfer-out",
    "transfer-in",
    "expire",
    "reactivate",
)
REDEEM_CONTEXTS = (
    "retail",
    "tickets",
    "experiences",
    "sleepover",
    "membership",
    "catering",
    "other",
)

MIN_ISSUE_CENTS = 500
MAX_GIFT_ISSUE_CENTS = 50_000
MAX_PROMOTIONAL_CENTS = 10_000
MAX_BALANCE_CENTS = 100_000
# Validity bounds in months, by kind: bought value lasts, given
# value is a nudge with a deadline.
VALIDITY_MONTHS = {
    "gift": (12, 120, 60),
    "promotional": (1, 12, 3),
    "compensation": (1, 24, 12),
}
# A swept card can be reactivated this long after expiry.
REACTIVATION_GRACE_DAYS = 90
# Cards expiring inside this window surface in ``due``.
EXPIRY_WARNING_DAYS = 30
# A freeze older than this surfaces in ``due`` for review.
FREEZE_REVIEW_DAYS = 30

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _card_row(store: Store, code: str) -> Row:
    code = validate_code(code, "gift card code")
    row = store.one("SELECT * FROM gift_cards WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"gift card {code} does not exist", code="card_not_found")
    return row


def _decorate_card(store: Store, row: Row) -> Row:
    row = dict(row)
    totals = store.all(
        "SELECT kind, COALESCE(SUM(delta_cents), 0) AS total,"
        " COUNT(*) AS n FROM gift_card_transactions"
        " WHERE card_code = ? GROUP BY kind",
        (row["code"],),
    )
    by_kind = {str(t["kind"]): int(t["total"]) for t in totals}
    row["loaded_cents"] = (
        by_kind.get("issue", 0)
        + by_kind.get("reload", 0)
        + by_kind.get("transfer-in", 0)
    )
    row["redeemed_cents"] = -by_kind.get("redeem", 0)
    row["transactions"] = sum(int(t["n"]) for t in totals)
    return row


def get_card(store: Store, code: str) -> Row:
    return _decorate_card(store, _card_row(store, code))


def list_cards(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, CARD_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, CARD_KINDS, "kind"))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM gift_cards{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_decorate_card(store, row) for row in rows]


def _record_txn(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    card: Row,
    *,
    kind: str,
    delta_cents: int,
    on: str,
    context: str = "",
    reference: str = "",
) -> int:
    """Append a ledger row and move the card balance with it."""
    balance = int(card["balance_cents"]) + delta_cents
    conn.execute(
        "INSERT INTO gift_card_transactions (card_code, kind,"
        " delta_cents, balance_after_cents, context, reference,"
        " on_date, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (card["code"], kind, delta_cents, balance, context, reference, on, now_iso()),
    )
    conn.execute(
        "UPDATE gift_cards SET balance_cents = ?, updated_at = ? WHERE code = ?",
        (balance, now_iso(), card["code"]),
    )
    card["balance_cents"] = balance
    store.audit(
        conn,
        actor,
        f"gift_card_{kind.replace('-', '_')}",
        "gift_card",
        str(card["code"]),
        f"{kind} {format_money(delta_cents)} on {on},"
        f" balance {format_money(balance)}"
        + (f" ({context} {reference})" if context or reference else ""),
    )
    return balance


def _set_status(conn: sqlite3.Connection, code: str, status: str) -> None:
    conn.execute(
        "UPDATE gift_cards SET status = ?, frozen_by = NULL,"
        " frozen_on = NULL, freeze_reason = NULL, updated_at = ?"
        " WHERE code = ?",
        (status, now_iso(), code),
    )


def issue_card(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str = "gift",
    amount: str | int,
    issued_on: str | None = None,
    validity_months: int | None = None,
    purchaser_email: str = "",
    recipient_name: str = "",
    reference: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "gift card code")
    kind = validate_choice(kind, CARD_KINDS, "kind")
    amount_cents = parse_money_cents(str(amount), "amount")
    if amount_cents < MIN_ISSUE_CENTS:
        raise ValidationError(
            f"cards issue at {format_money(MIN_ISSUE_CENTS)} or more;"
            f" got {format_money(amount_cents)}",
            code="amount_too_small",
        )
    cap = MAX_PROMOTIONAL_CENTS if kind == "promotional" else MAX_GIFT_ISSUE_CENTS
    if kind != "compensation" and amount_cents > cap:
        raise ValidationError(
            f"a {kind} card issues at most {format_money(cap)};"
            f" got {format_money(amount_cents)}",
            code="amount_too_large",
        )
    low, high, default = VALIDITY_MONTHS[kind]
    validity = validate_int(
        validity_months if validity_months is not None else default,
        "validity_months",
        minimum=low,
        maximum=high,
    )
    day = date_or_today(issued_on, "issued_on")
    purchaser_email = optional_text(purchaser_email, "purchaser_email", max_len=120)
    if purchaser_email and not EMAIL_RE.match(purchaser_email):
        raise ValidationError(
            f"purchaser_email {purchaser_email!r} is not a valid address",
            code="invalid_email",
        )
    recipient_name = optional_text(recipient_name, "recipient_name", max_len=120)
    reference = optional_text(reference, "reference", max_len=120)
    if kind == "compensation" and not reference:
        raise ValidationError(
            "a compensation card names the case it settles",
            code="reference_required",
        )
    notes = optional_text(notes, "notes")
    expires_on = add_months(day, validity)
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM gift_cards WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(f"gift card {code} already exists", code="card_exists")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO gift_cards (code, kind, status, balance_cents,"
            " issued_on, expires_on, purchaser_email, recipient_name,"
            " reference, notes, created_at, updated_at)"
            " VALUES (?, ?, 'active', 0, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                kind,
                day,
                expires_on,
                purchaser_email,
                recipient_name,
                reference,
                notes,
                stamp,
                stamp,
            ),
        )
        card = _card_row(store, code)
        _record_txn(
            store,
            conn,
            actor,
            card,
            kind="issue",
            delta_cents=amount_cents,
            on=day,
            reference=reference,
        )
    return get_card(store, code)


def list_transactions(store: Store, code: str) -> list[Row]:
    card = _card_row(store, code)
    return store.all(
        "SELECT * FROM gift_card_transactions WHERE card_code = ? ORDER BY id",
        (card["code"],),
    )


def _require_spendable(card: Row, on: str) -> None:
    if card["status"] != "active":
        raise ConflictError(
            f"gift card {card['code']} is {card['status']}; it cannot be spent",
            code="card_not_active",
        )
    if on > str(card["expires_on"]):
        raise ConflictError(
            f"gift card {card['code']} expired on {card['expires_on']}",
            code="card_expired",
        )
    if on < str(card["issued_on"]):
        raise ValidationError(
            "a card cannot be spent before it was issued", code="date_order"
        )


def reload_card(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: str | int,
    on: str | None = None,
) -> Row:
    amount_cents = parse_money_cents(str(amount), "amount")
    if amount_cents <= 0:
        raise ValidationError("reload must be positive", code="invalid_money")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["kind"] != "gift":
            raise ConflictError(
                f"a {card['kind']} card cannot be reloaded",
                code="card_not_reloadable",
            )
        if card["status"] not in ("active", "exhausted"):
            raise ConflictError(
                f"gift card {card['code']} is {card['status']};"
                " it cannot be reloaded",
                code="card_not_active",
            )
        if day > str(card["expires_on"]):
            raise ConflictError(
                f"gift card {card['code']} expired on {card['expires_on']}",
                code="card_expired",
            )
        if int(card["balance_cents"]) + amount_cents > MAX_BALANCE_CENTS:
            raise ValidationError(
                f"reload would take the balance past"
                f" {format_money(MAX_BALANCE_CENTS)}",
                code="balance_cap",
            )
        _set_status(conn, str(card["code"]), "active")
        _record_txn(
            store,
            conn,
            actor,
            card,
            kind="reload",
            delta_cents=amount_cents,
            on=day,
        )
    return get_card(store, code)


def redeem_card(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: str | int,
    context: str = "other",
    reference: str = "",
    on: str | None = None,
) -> Row:
    amount_cents = parse_money_cents(str(amount), "amount")
    if amount_cents <= 0:
        raise ValidationError("redemption must be positive", code="invalid_money")
    context = validate_choice(context, REDEEM_CONTEXTS, "context")
    reference = optional_text(reference, "reference", max_len=120)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        _require_spendable(card, day)
        if amount_cents > int(card["balance_cents"]):
            raise ValidationError(
                f"redemption {format_money(amount_cents)} exceeds balance"
                f" {format_money(int(card['balance_cents']))}",
                code="insufficient_balance",
            )
        balance = _record_txn(
            store,
            conn,
            actor,
            card,
            kind="redeem",
            delta_cents=-amount_cents,
            on=day,
            context=context,
            reference=reference,
        )
        if balance == 0:
            _set_status(conn, str(card["code"]), "exhausted")
    return get_card(store, code)


def redeem_for_sleepover(
    store: Store,
    actor: str,
    code: str,
    *,
    booking_id: int,
    amount: str | int | None = None,
    on: str | None = None,
) -> Row:
    """Settle a sleepover booking balance from stored value.

    The redemption is capped at what the booking still owes, so a
    card can never overpay a booking; the booking's own payment
    ledger records the same money from its side.
    """
    day = date_or_today(on, "on")
    booking = sleepovers.get_booking(store, booking_id)
    owed = int(booking["balance_due_cents"])
    if owed <= 0:
        raise ConflictError(
            f"sleepover booking {booking_id} owes nothing",
            code="nothing_owed",
        )
    card = _card_row(store, code)
    _require_spendable(card, day)
    wanted = parse_money_cents(str(amount), "amount") if amount is not None else owed
    if wanted <= 0:
        raise ValidationError("redemption must be positive", code="invalid_money")
    spend = min(wanted, owed, int(card["balance_cents"]))
    if spend <= 0:
        raise ValidationError(
            f"gift card {card['code']} has no balance to spend",
            code="insufficient_balance",
        )
    result = redeem_card(
        store,
        actor,
        code,
        amount=f"{spend // 100}.{spend % 100:02d}",
        context="sleepover",
        reference=f"booking {booking_id}",
        on=day,
    )
    paid = sleepovers.record_payment(
        store, actor, booking_id, amount=f"{spend // 100}.{spend % 100:02d}"
    )
    result["sleepover_booking_id"] = booking_id
    result["sleepover_paid_cents"] = paid["paid_cents"]
    result["sleepover_balance_due_cents"] = paid["balance_due_cents"]
    result["redeemed_for_sleepover_cents"] = spend
    return result


def return_credit(
    store: Store,
    actor: str,
    code: str,
    *,
    amount: str | int,
    reference: str = "",
    on: str | None = None,
) -> Row:
    """Credit a returned purchase back onto the card that paid."""
    amount_cents = parse_money_cents(str(amount), "amount")
    if amount_cents <= 0:
        raise ValidationError("return credit must be positive", code="invalid_money")
    reference = optional_text(reference, "reference", max_len=120)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["status"] not in ("active", "exhausted"):
            raise ConflictError(
                f"gift card {card['code']} is {card['status']};" " it takes no credit",
                code="card_not_active",
            )
        if day > str(card["expires_on"]):
            raise ConflictError(
                f"gift card {card['code']} expired on {card['expires_on']}",
                code="card_expired",
            )
        redeemed = -int(
            store.scalar(
                "SELECT COALESCE(SUM(delta_cents), 0)"
                " FROM gift_card_transactions"
                " WHERE card_code = ? AND kind = 'redeem'",
                (card["code"],),
            )
            or 0
        )
        credited = int(
            store.scalar(
                "SELECT COALESCE(SUM(delta_cents), 0)"
                " FROM gift_card_transactions"
                " WHERE card_code = ? AND kind = 'return-credit'",
                (card["code"],),
            )
            or 0
        )
        if credited + amount_cents > redeemed:
            raise ValidationError(
                f"return credit exceeds what the card has spent"
                f" ({format_money(redeemed - credited)} returnable)",
                code="credit_exceeds_spend",
            )
        _set_status(conn, str(card["code"]), "active")
        _record_txn(
            store,
            conn,
            actor,
            card,
            kind="return-credit",
            delta_cents=amount_cents,
            on=day,
            reference=reference,
        )
    return get_card(store, code)


def refund_to_purchaser(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    """Refund an untouched gift card to its purchaser and cancel it."""
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["kind"] != "gift":
            raise ConflictError(
                f"a {card['kind']} card never refunds to cash",
                code="card_not_refundable",
            )
        if card["status"] != "active":
            raise ConflictError(
                f"gift card {card['code']} is {card['status']};" " it cannot refund",
                code="card_not_active",
            )
        if not card["purchaser_email"]:
            raise ConflictError(
                "no purchaser is recorded to refund to",
                code="no_purchaser",
            )
        spent = store.scalar(
            "SELECT COUNT(*) FROM gift_card_transactions"
            " WHERE card_code = ? AND kind IN ('redeem', 'return-credit')",
            (card["code"],),
        )
        if spent:
            raise ConflictError(
                "the card has been spent; its value belongs to the holder",
                code="card_partly_spent",
            )
        balance = int(card["balance_cents"])
        _record_txn(
            store,
            conn,
            actor,
            card,
            kind="refund",
            delta_cents=-balance,
            on=day,
            reference=str(card["purchaser_email"]),
        )
        _set_status(conn, str(card["code"]), "cancelled")
    result = get_card(store, code)
    result["refunded_cents"] = balance
    return result


def freeze_card(
    store: Store, actor: str, code: str, *, reason: str, on: str | None = None
) -> Row:
    reason = validate_text(reason, "reason", max_len=200)
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["status"] != "active":
            raise ConflictError(
                f"gift card {card['code']} is {card['status']};"
                " only an active card freezes",
                code="card_not_active",
            )
        conn.execute(
            "UPDATE gift_cards SET status = 'frozen', frozen_by = ?,"
            " frozen_on = ?, freeze_reason = ?, updated_at = ?"
            " WHERE code = ?",
            (actor, day, reason, now_iso(), card["code"]),
        )
        store.audit(
            conn,
            actor,
            "gift_card_frozen",
            "gift_card",
            str(card["code"]),
            f"frozen on {day}: {reason}",
        )
    return get_card(store, code)


def unfreeze_card(store: Store, actor: str, code: str) -> Row:
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["status"] != "frozen":
            raise ConflictError(
                f"gift card {card['code']} is {card['status']}, not frozen",
                code="card_not_frozen",
            )
        if str(card["frozen_by"]).lower() == actor.lower():
            raise ValidationError(
                "a freeze is lifted by someone other than who set it",
                code="same_person",
            )
        conn.execute(
            "UPDATE gift_cards SET status = 'active', frozen_by = NULL,"
            " frozen_on = NULL, freeze_reason = NULL, updated_at = ?"
            " WHERE code = ?",
            (now_iso(), card["code"]),
        )
        store.audit(
            conn,
            actor,
            "gift_card_unfrozen",
            "gift_card",
            str(card["code"]),
            f"freeze by {card['frozen_by']} lifted",
        )
    return get_card(store, code)


def replace_card(
    store: Store,
    actor: str,
    code: str,
    *,
    new_code: str,
    on: str | None = None,
) -> Row:
    """Replace a lost card: balance moves, the old code dies."""
    new_code = validate_code(new_code, "gift card code")
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["status"] not in ("active", "frozen"):
            raise ConflictError(
                f"gift card {card['code']} is {card['status']};"
                " it cannot be replaced",
                code="card_not_replaceable",
            )
        if conn.execute(
            "SELECT code FROM gift_cards WHERE code = ?", (new_code,)
        ).fetchone():
            raise ConflictError(
                f"gift card {new_code} already exists", code="card_exists"
            )
        balance = int(card["balance_cents"])
        stamp = now_iso()
        conn.execute(
            "INSERT INTO gift_cards (code, kind, status, balance_cents,"
            " issued_on, expires_on, purchaser_email, recipient_name,"
            " reference, replaces_code, notes, created_at, updated_at)"
            " VALUES (?, ?, 'active', 0, ?, ?, ?, ?, ?, ?, '', ?, ?)",
            (
                new_code,
                card["kind"],
                day,
                card["expires_on"],
                card["purchaser_email"],
                card["recipient_name"],
                card["reference"],
                card["code"],
                stamp,
                stamp,
            ),
        )
        successor = _card_row(store, new_code)
        _record_txn(
            store,
            conn,
            actor,
            card,
            kind="transfer-out",
            delta_cents=-balance,
            on=day,
            reference=new_code,
        )
        _set_status(conn, str(card["code"]), "replaced")
        _record_txn(
            store,
            conn,
            actor,
            successor,
            kind="transfer-in",
            delta_cents=balance,
            on=day,
            reference=str(card["code"]),
        )
        if balance == 0:
            _set_status(conn, new_code, "exhausted")
    result = get_card(store, new_code)
    result["replaced_code"] = str(card["code"])
    return result


def expire_cards(store: Store, actor: str, *, as_of: str | None = None) -> Row:
    """Sweep cards past expiry: balance becomes breakage."""
    day = date_or_today(as_of, "as_of")
    swept: list[str] = []
    breakage = 0
    with store.mutate(actor) as conn:
        stale = store.all(
            "SELECT * FROM gift_cards WHERE status IN ('active', 'exhausted')"
            " AND expires_on < ? ORDER BY code",
            (day,),
        )
        for card in stale:
            balance = int(card["balance_cents"])
            if balance:
                _record_txn(
                    store,
                    conn,
                    actor,
                    card,
                    kind="expire",
                    delta_cents=-balance,
                    on=day,
                )
                breakage += balance
            _set_status(conn, str(card["code"]), "expired")
            swept.append(str(card["code"]))
    return {
        "as_of": day,
        "expired_cards": swept,
        "breakage_cents": breakage,
        "breakage": format_money(breakage),
    }


def reactivate_card(
    store: Store, actor: str, code: str, *, on: str | None = None
) -> Row:
    """Restore a swept card inside the grace window, balance and all."""
    day = date_or_today(on, "on")
    with store.mutate(actor) as conn:
        card = _card_row(store, code)
        if card["status"] != "expired":
            raise ConflictError(
                f"gift card {card['code']} is {card['status']}, not expired",
                code="card_not_expired",
            )
        grace_end = add_days(str(card["expires_on"]), REACTIVATION_GRACE_DAYS)
        if day > grace_end:
            raise ConflictError(
                f"the {REACTIVATION_GRACE_DAYS}-day grace window closed"
                f" on {grace_end}",
                code="grace_closed",
            )
        swept = -int(
            store.scalar(
                "SELECT COALESCE(SUM(delta_cents), 0)"
                " FROM gift_card_transactions"
                " WHERE card_code = ? AND kind = 'expire'",
                (card["code"],),
            )
            or 0
        )
        new_expiry = add_days(day, REACTIVATION_GRACE_DAYS)
        conn.execute(
            "UPDATE gift_cards SET status = 'active', expires_on = ?,"
            " updated_at = ? WHERE code = ?",
            (new_expiry, now_iso(), card["code"]),
        )
        if swept:
            _record_txn(
                store,
                conn,
                actor,
                card,
                kind="reactivate",
                delta_cents=swept,
                on=day,
            )
        else:
            _set_status(conn, str(card["code"]), "exhausted")
        store.audit(
            conn,
            actor,
            "gift_card_reactivated",
            "gift_card",
            str(card["code"]),
            f"reactivated on {day} inside grace; new expiry {new_expiry}",
        )
    return get_card(store, code)


def gift_card_due(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    horizon = add_days(day, EXPIRY_WARNING_DAYS)
    expiring_soon = [
        dict(card, days_left=days_between(day, str(card["expires_on"])))
        for card in list_cards(store, status="active")
        if day <= str(card["expires_on"]) <= horizon and int(card["balance_cents"]) > 0
    ]
    unswept = [
        card
        for card in list_cards(store)
        if card["status"] in ("active", "exhausted") and str(card["expires_on"]) < day
    ]
    frozen_stale = [
        dict(card, days_frozen=days_between(str(card["frozen_on"]), day))
        for card in list_cards(store, status="frozen")
        if card["frozen_on"]
        and days_between(str(card["frozen_on"]), day) > FREEZE_REVIEW_DAYS
    ]
    return {
        "as_of": day,
        "expiring_soon": expiring_soon,
        "expiring_soon_cents": sum(int(c["balance_cents"]) for c in expiring_soon),
        "expired_unswept": unswept,
        "frozen_stale": frozen_stale,
        "due_count": len(expiring_soon) + len(unswept) + len(frozen_stale),
    }


def gift_card_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    cards = list_cards(store)
    txns = store.all("SELECT * FROM gift_card_transactions ORDER BY id")
    by_status = {
        status: sum(1 for c in cards if c["status"] == status)
        for status in CARD_STATUSES
    }
    liability = sum(
        int(c["balance_cents"]) for c in cards if c["status"] in ("active", "frozen")
    )
    liability_by_kind = {
        kind: sum(
            int(c["balance_cents"])
            for c in cards
            if c["kind"] == kind and c["status"] in ("active", "frozen")
        )
        for kind in CARD_KINDS
    }
    issued = sum(int(t["delta_cents"]) for t in txns if t["kind"] == "issue")
    reloaded = sum(int(t["delta_cents"]) for t in txns if t["kind"] == "reload")
    redeemed = -sum(int(t["delta_cents"]) for t in txns if t["kind"] == "redeem")
    breakage = -sum(int(t["delta_cents"]) for t in txns if t["kind"] == "expire")
    reactivated = sum(int(t["delta_cents"]) for t in txns if t["kind"] == "reactivate")
    refunded = -sum(int(t["delta_cents"]) for t in txns if t["kind"] == "refund")
    first_spend_days: list[int] = []
    issued_on = {str(c["code"]): str(c["issued_on"]) for c in cards}
    seen: set[str] = set()
    for txn in txns:
        code = str(txn["card_code"])
        if txn["kind"] == "redeem" and code not in seen:
            seen.add(code)
            first_spend_days.append(
                days_between(
                    issued_on.get(code, str(txn["on_date"])), str(txn["on_date"])
                )
            )
    return {
        "as_of": day,
        "cards": len(cards),
        "cards_by_status": by_status,
        "liability_cents": liability,
        "liability": format_money(liability),
        "liability_by_kind_cents": liability_by_kind,
        "issued_cents": issued,
        "reloaded_cents": reloaded,
        "redeemed_cents": redeemed,
        "redemption_percent": percent(redeemed, issued + reloaded),
        "breakage_cents": breakage - reactivated,
        "refunded_cents": refunded,
        "frozen_cents": sum(
            int(c["balance_cents"]) for c in cards if c["status"] == "frozen"
        ),
        "average_days_to_first_spend": (
            round(sum(first_spend_days) / len(first_spend_days), 1)
            if first_spend_days
            else None
        ),
    }
