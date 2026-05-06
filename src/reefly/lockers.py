"""Lockers and cloakroom: rentals, deposits, forced openings.

Visitors leave bags, coats and buggies with the aquarium, and
custody has rules, made mechanical:

* **Lockers rent against a deposit.** A rental takes a deposit in
  cents and a clock: an included period, then an overdue fee per
  started hour, capped at the deposit -- the house can never owe
  itself more than it holds. Returning the locker settles the fee
  against the deposit and refunds the rest; a lost key forfeits a
  fixed replacement charge from the deposit.
* **Forced opening needs two people.** Opening a locker without its
  key requires two distinct staff actors and a recorded reason;
  the same actor twice is refused. Contents are inventoried at the
  opening, the deposit is held against the inventory, and the
  locker stays out of service until the contents are claimed or
  disposed of and the lock is replaced.
* **Contents follow custody.** Inventoried contents are claimed
  with a description match, or disposed of after a retention
  period; valuables wait longer.
* **Cloakroom tickets are numbered custody.** Coats, buggies and
  bags check in against a ticket; collection needs the ticket
  number, an uncollected item ages into the same retention rules,
  and a lost ticket needs a description and a second staff member
  to release.
"""

from __future__ import annotations

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
    add_days,
    date_or_today,
    days_between,
    now_iso,
    optional_text,
    parse_money_cents,
    parse_time_minutes,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)

LOCKER_SIZES = ("small", "medium", "large", "family")
LOCKER_STATUSES = ("in-service", "out-of-service", "decommissioned")
RENTAL_STATUSES = ("active", "returned", "forced-open", "abandoned")
CONTENTS_STATUSES = ("held", "claimed", "disposed")
CLOAKROOM_KINDS = ("coat", "buggy", "bag", "umbrella", "other")
CLOAKROOM_STATUSES = ("checked-in", "collected", "disposed")

# The included rental period before the overdue clock starts.
INCLUDED_MINUTES = 8 * 60
# A lost key costs this much of the deposit to replace the lock.
LOST_KEY_CHARGE_CENTS = 1500
# Unclaimed contents / cloakroom items are kept this long.
RETENTION_DAYS = 30
VALUABLE_RETENTION_DAYS = 90


def overdue_fee_cents(
    stayed_minutes: int, *, fee_cents_per_hour: int, deposit_cents: int
) -> int:
    """Overdue fee per started hour past the included period.

    Capped at the deposit: the fee is settled from money the house
    already holds, so it can never exceed it.
    """
    overdue = stayed_minutes - INCLUDED_MINUTES
    if overdue <= 0 or fee_cents_per_hour <= 0:
        return 0
    hours = (overdue + 59) // 60
    return min(hours * fee_cents_per_hour, deposit_cents)


def _bank_row(store: Store, code: str) -> Row:
    code = validate_code(code, "bank code")
    row = store.one("SELECT * FROM locker_banks WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"locker bank {code} does not exist", code="bank_not_found")
    return row


def create_bank(
    store: Store,
    actor: str,
    *,
    code: str,
    location: str,
    deposit: str | int,
    overdue_fee_per_hour: str | int | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "bank code")
    location = validate_text(location, "location")
    deposit_cents = parse_money_cents(str(deposit), "deposit")
    if deposit_cents <= 0:
        raise ValidationError("deposit must be positive", code="invalid_money")
    fee_cents = (
        parse_money_cents(str(overdue_fee_per_hour), "overdue_fee_per_hour")
        if overdue_fee_per_hour is not None
        else 0
    )
    if fee_cents < 0:
        raise ValidationError("overdue fee cannot be negative", code="invalid_money")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT code FROM locker_banks WHERE code = ?", (code,)
        ).fetchone():
            raise ConflictError(
                f"locker bank {code} already exists", code="bank_exists"
            )
        conn.execute(
            "INSERT INTO locker_banks (code, location, deposit_cents,"
            " overdue_fee_cents_per_hour, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, location, deposit_cents, fee_cents, notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "locker_bank_created",
            "locker_bank",
            code,
            f"{location}, deposit {deposit_cents}c",
        )
    return get_bank(store, code)


def _decorate_bank(store: Store, row: Row) -> Row:
    row = dict(row)
    counts = store.one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(status = 'in-service'), 0) AS in_service"
        " FROM lockers WHERE bank_code = ?",
        (row["code"],),
    )
    rented = store.scalar(
        "SELECT COUNT(*) FROM locker_rentals r"
        " JOIN lockers l ON l.code = r.locker_code"
        " WHERE l.bank_code = ? AND r.status = 'active'",
        (row["code"],),
    )
    row["lockers_total"] = int(counts["total"]) if counts else 0
    row["lockers_in_service"] = int(counts["in_service"]) if counts else 0
    row["lockers_rented"] = int(rented or 0)
    row["occupancy_percent"] = percent(row["lockers_rented"], row["lockers_in_service"])
    return row


def get_bank(store: Store, code: str) -> Row:
    bank = _decorate_bank(store, _bank_row(store, code))
    bank["lockers"] = list_lockers(store, bank_code=code)
    return bank


def list_banks(store: Store) -> list[Row]:
    rows = store.all("SELECT * FROM locker_banks ORDER BY code")
    return [_decorate_bank(store, row) for row in rows]


def _locker_row(store: Store, code: str) -> Row:
    code = validate_code(code, "locker code")
    row = store.one("SELECT * FROM lockers WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"locker {code} does not exist", code="locker_not_found")
    return row


def create_locker(
    store: Store,
    actor: str,
    *,
    code: str,
    bank_code: str,
    size: str = "medium",
    accessible: bool = False,
    notes: str = "",
) -> Row:
    code = validate_code(code, "locker code")
    size = validate_choice(size, LOCKER_SIZES, "size")
    if accessible and size == "small":
        raise ValidationError(
            "an accessible locker must take a wheelchair user's bag;"
            " small is too small",
            code="accessible_too_small",
        )
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        bank = _bank_row(store, bank_code)
        if conn.execute("SELECT code FROM lockers WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"locker {code} already exists", code="locker_exists")
        conn.execute(
            "INSERT INTO lockers (code, bank_code, size, accessible,"
            " status, notes, created_at, updated_at) VALUES (?, ?,"
            " ?, ?, 'in-service', ?, ?, ?)",
            (code, bank["code"], size, int(accessible), notes, now_iso(), now_iso()),
        )
        store.audit(
            conn,
            actor,
            "locker_created",
            "locker",
            code,
            f"{size} locker in {bank['code']}"
            + (" (accessible)" if accessible else ""),
        )
    return get_locker(store, code)


def _decorate_locker(store: Store, row: Row) -> Row:
    row = dict(row)
    rental = store.one(
        "SELECT id, renter_name FROM locker_rentals"
        " WHERE locker_code = ? AND status = 'active'",
        (row["code"],),
    )
    row["active_rental"] = dict(rental) if rental else None
    row["available"] = row["status"] == "in-service" and rental is None
    return row


def get_locker(store: Store, code: str) -> Row:
    return _decorate_locker(store, _locker_row(store, code))


def list_lockers(
    store: Store, *, bank_code: str | None = None, available: bool = False
) -> list[Row]:
    if bank_code is not None:
        rows = store.all(
            "SELECT * FROM lockers WHERE bank_code = ? ORDER BY code",
            (validate_code(bank_code, "bank code"),),
        )
    else:
        rows = store.all("SELECT * FROM lockers ORDER BY code")
    lockers = [_decorate_locker(store, row) for row in rows]
    if available:
        lockers = [locker for locker in lockers if locker["available"]]
    return lockers


def set_locker_status(store: Store, actor: str, code: str, *, status: str) -> Row:
    status = validate_choice(status, LOCKER_STATUSES, "status")
    with store.mutate(actor) as conn:
        locker = _locker_row(store, code)
        if locker["status"] == status:
            raise ConflictError(
                f"locker {locker['code']} is already {status}", code="status_unchanged"
            )
        if (
            status != "in-service"
            and conn.execute(
                "SELECT id FROM locker_rentals WHERE locker_code = ?"
                " AND status = 'active'",
                (locker["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"locker {locker['code']} is rented; it leaves service empty",
                code="locker_rented",
            )
        if (
            status == "in-service"
            and conn.execute(
                "SELECT id FROM locker_contents WHERE locker_code = ?"
                " AND status = 'held'",
                (locker["code"],),
            ).fetchone()
        ):
            raise ConflictError(
                f"locker {locker['code']} still holds inventoried"
                " contents; it returns only once they are claimed"
                " or disposed of",
                code="contents_held",
            )
        conn.execute(
            "UPDATE lockers SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), locker["code"]),
        )
        store.audit(
            conn,
            actor,
            "locker_status",
            "locker",
            str(locker["code"]),
            f"{locker['status']} -> {status}",
        )
    return get_locker(store, code)


# -- rentals ---------------------------------------------------------------


def rent_locker(
    store: Store,
    actor: str,
    *,
    locker_code: str,
    renter_name: str,
    rented_on: str | None = None,
    rented_at: str = "10:00",
    deposit: str | int | None = None,
    notes: str = "",
) -> Row:
    renter_name = validate_text(renter_name, "renter_name", max_len=100)
    day = date_or_today(rented_on, "rented_on")
    minutes = parse_time_minutes(rented_at, "rented_at")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        locker = _locker_row(store, locker_code)
        if locker["status"] != "in-service":
            raise ConflictError(
                f"locker {locker['code']} is {locker['status']}",
                code="locker_out_of_service",
            )
        if conn.execute(
            "SELECT id FROM locker_rentals WHERE locker_code = ?"
            " AND status = 'active'",
            (locker["code"],),
        ).fetchone():
            raise ConflictError(
                f"locker {locker['code']} is already rented", code="locker_rented"
            )
        bank = _bank_row(store, str(locker["bank_code"]))
        deposit_cents = (
            parse_money_cents(str(deposit), "deposit")
            if deposit is not None
            else int(bank["deposit_cents"])
        )
        if deposit_cents < int(bank["deposit_cents"]):
            raise ValidationError(
                f"deposit {deposit_cents}c is under the bank's"
                f" {bank['deposit_cents']}c",
                code="deposit_too_small",
            )
        cursor = conn.execute(
            "INSERT INTO locker_rentals (locker_code, renter_name,"
            " rented_on, rented_minutes, returned_on, returned_minutes,"
            " deposit_cents, fee_cents, refund_cents, key_lost,"
            " status, notes, created_at, updated_at) VALUES (?, ?,"
            " ?, ?, NULL, NULL, ?, 0, 0, 0, 'active', ?, ?, ?)",
            (
                locker["code"],
                renter_name,
                day,
                minutes,
                deposit_cents,
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        rental_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "locker_rented",
            "locker",
            str(locker["code"]),
            f"rented to {renter_name}, deposit {deposit_cents}c",
        )
    return get_rental(store, rental_id)


def _rental_row(store: Store, rental_id: int) -> Row:
    row = store.one(
        "SELECT * FROM locker_rentals WHERE id = ?",
        (validate_int(rental_id, "rental_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"locker rental {rental_id} does not exist", code="rental_not_found"
        )
    return row


def _stayed_minutes(row: Row, day: str, minutes: int) -> int:
    return (
        days_between(str(row["rented_on"]), day) * 1440
        + minutes
        - int(row["rented_minutes"])
    )


def _decorate_rental(
    store: Store, row: Row, *, as_of: str | None = None, at: str | None = None
) -> Row:
    row = dict(row)
    locker = _locker_row(store, str(row["locker_code"]))
    bank = _bank_row(store, str(locker["bank_code"]))
    if row["status"] == "active":
        day = as_of or today_iso()
        minutes = parse_time_minutes(at, "at") if at else 23 * 60 + 59
        stayed = max(0, _stayed_minutes(row, day, minutes))
        row["stayed_minutes"] = stayed
        row["fee_cents_now"] = overdue_fee_cents(
            stayed,
            fee_cents_per_hour=int(bank["overdue_fee_cents_per_hour"]),
            deposit_cents=int(row["deposit_cents"]),
        )
        row["overdue"] = stayed > INCLUDED_MINUTES
    else:
        row["stayed_minutes"] = (
            _stayed_minutes(row, str(row["returned_on"]), int(row["returned_minutes"]))
            if row["returned_on"]
            else 0
        )
        row["fee_cents_now"] = int(row["fee_cents"])
        row["overdue"] = row["stayed_minutes"] > INCLUDED_MINUTES
    return row


def get_rental(
    store: Store, rental_id: int, *, as_of: str | None = None, at: str | None = None
) -> Row:
    return _decorate_rental(store, _rental_row(store, rental_id), as_of=as_of, at=at)


def list_rentals(
    store: Store,
    *,
    status: str | None = None,
    as_of: str | None = None,
    at: str | None = None,
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM locker_rentals WHERE status = ?"
            " ORDER BY rented_on, rented_minutes, id",
            (validate_choice(status, RENTAL_STATUSES, "status"),),
        )
    else:
        rows = store.all(
            "SELECT * FROM locker_rentals ORDER BY rented_on, rented_minutes, id"
        )
    return [_decorate_rental(store, row, as_of=as_of, at=at) for row in rows]


def return_locker(
    store: Store,
    actor: str,
    rental_id: int,
    *,
    returned_on: str | None = None,
    returned_at: str = "16:00",
    key_lost: bool = False,
) -> Row:
    day = date_or_today(returned_on, "returned_on")
    minutes = parse_time_minutes(returned_at, "returned_at")
    with store.mutate(actor) as conn:
        rental = _rental_row(store, rental_id)
        if rental["status"] != "active":
            raise ConflictError(
                f"rental {rental_id} is {rental['status']}", code="rental_not_active"
            )
        stayed = _stayed_minutes(rental, day, minutes)
        if stayed < 0:
            raise ValidationError("return predates rental", code="date_order")
        locker = _locker_row(store, str(rental["locker_code"]))
        bank = _bank_row(store, str(locker["bank_code"]))
        fee = overdue_fee_cents(
            stayed,
            fee_cents_per_hour=int(bank["overdue_fee_cents_per_hour"]),
            deposit_cents=int(rental["deposit_cents"]),
        )
        if key_lost:
            fee = min(fee + LOST_KEY_CHARGE_CENTS, int(rental["deposit_cents"]))
        refund = int(rental["deposit_cents"]) - fee
        conn.execute(
            "UPDATE locker_rentals SET returned_on = ?,"
            " returned_minutes = ?, fee_cents = ?, refund_cents = ?,"
            " key_lost = ?, status = 'returned', updated_at = ?"
            " WHERE id = ?",
            (day, minutes, fee, refund, int(key_lost), now_iso(), rental_id),
        )
        if key_lost:
            conn.execute(
                "UPDATE lockers SET status = 'out-of-service',"
                " updated_at = ? WHERE code = ?",
                (now_iso(), locker["code"]),
            )
        store.audit(
            conn,
            actor,
            "locker_returned",
            "locker",
            str(locker["code"]),
            f"returned after {stayed} min; fee {fee}c, refund {refund}c"
            + (" (key lost, locker out of service)" if key_lost else ""),
        )
    return get_rental(store, rental_id)


# -- forced opening and contents -------------------------------------------


def force_open(
    store: Store,
    actor: str,
    rental_id: int,
    *,
    first_staff: str,
    second_staff: str,
    reason: str,
    contents: str,
    valuable: bool = False,
    opened_on: str | None = None,
    opened_at: str = "18:00",
) -> Row:
    first_staff = validate_text(first_staff, "first_staff", max_len=100)
    second_staff = validate_text(second_staff, "second_staff", max_len=100)
    if first_staff.lower() == second_staff.lower():
        raise ValidationError(
            "a forced opening needs two distinct staff members;"
            " the same person twice is one person",
            code="two_staff_required",
        )
    reason = validate_text(reason, "reason")
    contents = validate_text(contents, "contents")
    day = date_or_today(opened_on, "opened_on")
    minutes = parse_time_minutes(opened_at, "opened_at")
    with store.mutate(actor) as conn:
        rental = _rental_row(store, rental_id)
        if rental["status"] != "active":
            raise ConflictError(
                f"rental {rental_id} is {rental['status']}", code="rental_not_active"
            )
        stayed = _stayed_minutes(rental, day, minutes)
        if stayed < 0:
            raise ValidationError("opening predates rental", code="date_order")
        locker = _locker_row(store, str(rental["locker_code"]))
        bank = _bank_row(store, str(locker["bank_code"]))
        fee = overdue_fee_cents(
            stayed,
            fee_cents_per_hour=int(bank["overdue_fee_cents_per_hour"]),
            deposit_cents=int(rental["deposit_cents"]),
        )
        # The deposit is held in full against the inventoried
        # contents; the refund is settled when they are claimed.
        conn.execute(
            "UPDATE locker_rentals SET returned_on = ?,"
            " returned_minutes = ?, fee_cents = ?, refund_cents = 0,"
            " status = 'forced-open', updated_at = ? WHERE id = ?",
            (day, minutes, fee, now_iso(), rental_id),
        )
        retention = VALUABLE_RETENTION_DAYS if valuable else RETENTION_DAYS
        cursor = conn.execute(
            "INSERT INTO locker_contents (rental_id, locker_code,"
            " description, valuable, first_staff, second_staff,"
            " reason, opened_on, retention_until, status,"
            " claimed_by, claimed_on, deposit_refund_cents,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, 'held', NULL, NULL, 0, ?, ?)",
            (
                rental_id,
                locker["code"],
                contents,
                int(valuable),
                first_staff,
                second_staff,
                reason,
                day,
                add_days(day, retention),
                now_iso(),
                now_iso(),
            ),
        )
        contents_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE lockers SET status = 'out-of-service',"
            " updated_at = ? WHERE code = ?",
            (now_iso(), locker["code"]),
        )
        store.audit(
            conn,
            actor,
            "locker_forced_open",
            "locker",
            str(locker["code"]),
            f"forced open by {first_staff} and {second_staff}: {reason};"
            f" contents inventoried, deposit held",
        )
    result = get_contents(store, contents_id)
    result["rental"] = get_rental(store, rental_id)
    return result


def get_contents(store: Store, contents_id: int) -> Row:
    row = store.one(
        "SELECT * FROM locker_contents WHERE id = ?",
        (validate_int(contents_id, "contents_id", minimum=1),),
    )
    if row is None:
        raise NotFoundError(
            f"locker contents {contents_id} do not exist", code="contents_not_found"
        )
    return dict(row)


def list_contents(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM locker_contents WHERE status = ?"
            " ORDER BY retention_until, id",
            (validate_choice(status, CONTENTS_STATUSES, "status"),),
        )
    else:
        rows = store.all("SELECT * FROM locker_contents ORDER BY retention_until, id")
    day = as_of or today_iso()
    result: list[Row] = []
    for row in rows:
        entry = dict(row)
        entry["retention_expired"] = (
            row["status"] == "held" and str(row["retention_until"]) < day
        )
        result.append(entry)
    return result


def claim_contents(
    store: Store,
    actor: str,
    contents_id: int,
    *,
    claimed_by: str,
    description_match: str,
    claimed_on: str | None = None,
) -> Row:
    claimed_by = validate_text(claimed_by, "claimed_by", max_len=100)
    description_match = validate_text(description_match, "description_match")
    day = date_or_today(claimed_on, "claimed_on")
    with store.mutate(actor) as conn:
        contents = get_contents(store, contents_id)
        if contents["status"] != "held":
            raise ConflictError(
                f"contents are {contents['status']}", code="contents_not_held"
            )
        if day < str(contents["opened_on"]):
            raise ValidationError("claim predates opening", code="date_order")
        # The claimant must describe the contents before seeing
        # them: a shared significant word is the minimum match.
        held_words = {
            word.strip(".,").lower()
            for word in str(contents["description"]).split()
            if len(word) > 3
        }
        claimed_words = {
            word.strip(".,").lower()
            for word in description_match.split()
            if len(word) > 3
        }
        if not (held_words & claimed_words):
            raise ConflictError(
                "the description does not match the inventoried"
                " contents; they stay held",
                code="description_mismatch",
            )
        rental = _rental_row(store, int(contents["rental_id"]))
        refund = int(rental["deposit_cents"]) - int(rental["fee_cents"])
        conn.execute(
            "UPDATE locker_contents SET status = 'claimed',"
            " claimed_by = ?, claimed_on = ?,"
            " deposit_refund_cents = ?, updated_at = ? WHERE id = ?",
            (claimed_by, day, refund, now_iso(), contents_id),
        )
        conn.execute(
            "UPDATE locker_rentals SET refund_cents = ?,"
            " updated_at = ? WHERE id = ?",
            (refund, now_iso(), rental["id"]),
        )
        store.audit(
            conn,
            actor,
            "locker_contents_claimed",
            "locker",
            str(contents["locker_code"]),
            f"claimed by {claimed_by}; deposit refund {refund}c",
        )
    return get_contents(store, contents_id)


def dispose_contents(
    store: Store,
    actor: str,
    contents_id: int,
    *,
    disposed_by: str,
    disposed_on: str | None = None,
) -> Row:
    disposed_by = validate_text(disposed_by, "disposed_by", max_len=100)
    day = date_or_today(disposed_on, "disposed_on")
    with store.mutate(actor) as conn:
        contents = get_contents(store, contents_id)
        if contents["status"] != "held":
            raise ConflictError(
                f"contents are {contents['status']}", code="contents_not_held"
            )
        if day <= str(contents["retention_until"]):
            raise ConflictError(
                f"contents are kept until {contents['retention_until']};"
                " disposal waits out retention",
                code="retention_not_expired",
            )
        rental = _rental_row(store, int(contents["rental_id"]))
        forfeited = int(rental["deposit_cents"]) - int(rental["fee_cents"])
        conn.execute(
            "UPDATE locker_contents SET status = 'disposed',"
            " claimed_by = ?, claimed_on = ?, updated_at = ?"
            " WHERE id = ?",
            (disposed_by, day, now_iso(), contents_id),
        )
        store.audit(
            conn,
            actor,
            "locker_contents_disposed",
            "locker",
            str(contents["locker_code"]),
            f"disposed by {disposed_by} after retention;"
            f" deposit balance {forfeited}c forfeited",
        )
    return get_contents(store, contents_id)


# -- cloakroom -------------------------------------------------------------


def check_in_cloakroom(
    store: Store,
    actor: str,
    *,
    ticket: str,
    kind: str,
    description: str,
    owner_name: str = "",
    checked_on: str | None = None,
    checked_at: str = "10:00",
    notes: str = "",
) -> Row:
    ticket = validate_code(ticket, "ticket")
    kind = validate_choice(kind, CLOAKROOM_KINDS, "kind")
    description = validate_text(description, "description")
    owner_name = optional_text(owner_name, "owner_name", max_len=100)
    day = date_or_today(checked_on, "checked_on")
    minutes = parse_time_minutes(checked_at, "checked_at")
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute(
            "SELECT ticket FROM cloakroom_items WHERE ticket = ?"
            " AND status = 'checked-in'",
            (ticket,),
        ).fetchone():
            raise ConflictError(
                f"ticket {ticket} is already in use", code="ticket_in_use"
            )
        conn.execute(
            "INSERT INTO cloakroom_items (ticket, kind, description,"
            " owner_name, checked_on, checked_minutes, status,"
            " collected_on, collected_minutes, released_by,"
            " second_staff, retention_until, notes, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'checked-in',"
            " NULL, NULL, NULL, NULL, ?, ?, ?, ?)",
            (
                ticket,
                kind,
                description,
                owner_name,
                day,
                minutes,
                add_days(day, RETENTION_DAYS),
                notes,
                now_iso(),
                now_iso(),
            ),
        )
        store.audit(
            conn,
            actor,
            "cloakroom_checked_in",
            "cloakroom_item",
            ticket,
            f"{kind}: {description}",
        )
    return get_cloakroom_item(store, ticket)


def get_cloakroom_item(store: Store, ticket: str) -> Row:
    ticket = validate_code(ticket, "ticket")
    row = store.one(
        "SELECT * FROM cloakroom_items WHERE ticket = ?" " ORDER BY id DESC LIMIT 1",
        (ticket,),
    )
    if row is None:
        raise NotFoundError(
            f"cloakroom ticket {ticket} does not exist", code="ticket_not_found"
        )
    return dict(row)


def list_cloakroom(
    store: Store, *, status: str | None = None, as_of: str | None = None
) -> list[Row]:
    if status is not None:
        rows = store.all(
            "SELECT * FROM cloakroom_items WHERE status = ?"
            " ORDER BY checked_on, checked_minutes, id",
            (validate_choice(status, CLOAKROOM_STATUSES, "status"),),
        )
    else:
        rows = store.all(
            "SELECT * FROM cloakroom_items" " ORDER BY checked_on, checked_minutes, id"
        )
    day = as_of or today_iso()
    result: list[Row] = []
    for row in rows:
        entry = dict(row)
        entry["days_held"] = days_between(str(row["checked_on"]), day)
        entry["retention_expired"] = (
            row["status"] == "checked-in" and str(row["retention_until"]) < day
        )
        result.append(entry)
    return result


def collect_cloakroom(
    store: Store,
    actor: str,
    ticket: str,
    *,
    released_by: str,
    collected_on: str | None = None,
    collected_at: str = "16:00",
    lost_ticket: bool = False,
    description_match: str = "",
    second_staff: str = "",
) -> Row:
    released_by = validate_text(released_by, "released_by", max_len=100)
    day = date_or_today(collected_on, "collected_on")
    minutes = parse_time_minutes(collected_at, "collected_at")
    second_staff = optional_text(second_staff, "second_staff", max_len=100)
    with store.mutate(actor) as conn:
        item = get_cloakroom_item(store, ticket)
        if item["status"] != "checked-in":
            raise ConflictError(
                f"ticket {ticket} is {item['status']}", code="ticket_not_checked_in"
            )
        if (day, minutes) < (str(item["checked_on"]), int(item["checked_minutes"])):
            raise ValidationError("collection predates check-in", code="date_order")
        if lost_ticket:
            if not second_staff or second_staff.lower() == released_by.lower():
                raise ValidationError(
                    "a lost-ticket release needs a second staff"
                    " member, distinct from the releaser",
                    code="two_staff_required",
                )
            held_words = {
                word.strip(".,").lower()
                for word in str(item["description"]).split()
                if len(word) > 3
            }
            claimed_words = {
                word.strip(".,").lower()
                for word in description_match.split()
                if len(word) > 3
            }
            if not (held_words & claimed_words):
                raise ConflictError(
                    "the description does not match the checked-in"
                    " item; it stays held",
                    code="description_mismatch",
                )
        conn.execute(
            "UPDATE cloakroom_items SET status = 'collected',"
            " collected_on = ?, collected_minutes = ?,"
            " released_by = ?, second_staff = ?, updated_at = ?"
            " WHERE id = ?",
            (day, minutes, released_by, second_staff or None, now_iso(), item["id"]),
        )
        store.audit(
            conn,
            actor,
            "cloakroom_collected",
            "cloakroom_item",
            str(item["ticket"]),
            f"released by {released_by}" + (" on a lost ticket" if lost_ticket else ""),
        )
    return get_cloakroom_item(store, ticket)


def dispose_cloakroom(
    store: Store,
    actor: str,
    ticket: str,
    *,
    disposed_by: str,
    disposed_on: str | None = None,
) -> Row:
    disposed_by = validate_text(disposed_by, "disposed_by", max_len=100)
    day = date_or_today(disposed_on, "disposed_on")
    with store.mutate(actor) as conn:
        item = get_cloakroom_item(store, ticket)
        if item["status"] != "checked-in":
            raise ConflictError(
                f"ticket {ticket} is {item['status']}", code="ticket_not_checked_in"
            )
        if day <= str(item["retention_until"]):
            raise ConflictError(
                f"the item is kept until {item['retention_until']};"
                " disposal waits out retention",
                code="retention_not_expired",
            )
        conn.execute(
            "UPDATE cloakroom_items SET status = 'disposed',"
            " collected_on = ?, released_by = ?, updated_at = ?"
            " WHERE id = ?",
            (day, disposed_by, now_iso(), item["id"]),
        )
        store.audit(
            conn,
            actor,
            "cloakroom_disposed",
            "cloakroom_item",
            str(item["ticket"]),
            f"disposed by {disposed_by} after retention",
        )
    return get_cloakroom_item(store, ticket)


def lockers_due(
    store: Store, *, as_of: str | None = None, at: str | None = None
) -> Row:
    day = date_or_today(as_of, "as_of")
    active = list_rentals(store, status="active", as_of=day, at=at)
    contents = list_contents(store, status="held", as_of=day)
    cloakroom = list_cloakroom(store, status="checked-in", as_of=day)
    return {
        "as_of": day,
        "banks": list_banks(store),
        "rentals_active": active,
        "rentals_overdue": [r for r in active if r["overdue"]],
        "contents_held": contents,
        "contents_retention_expired": [c for c in contents if c["retention_expired"]],
        "cloakroom_held": cloakroom,
        "cloakroom_retention_expired": [c for c in cloakroom if c["retention_expired"]],
        "lockers_available": list_lockers(store, available=True),
    }


def lockers_report(store: Store, *, as_of: str | None = None) -> Row:
    day = date_or_today(as_of, "as_of")
    banks = list_banks(store)
    rentals = list_rentals(store, as_of=day)
    returned = [r for r in rentals if r["status"] == "returned"]
    due = lockers_due(store, as_of=day)
    cloakroom = list_cloakroom(store, as_of=day)
    return {
        "as_of": day,
        "banks": len(banks),
        "lockers_total": sum(int(b["lockers_total"]) for b in banks),
        "lockers_rented": sum(int(b["lockers_rented"]) for b in banks),
        "occupancy_percent": percent(
            sum(int(b["lockers_rented"]) for b in banks),
            sum(int(b["lockers_in_service"]) for b in banks),
        ),
        "rentals_active": len(due["rentals_active"]),
        "rentals_overdue": len(due["rentals_overdue"]),
        "rentals_returned": len(returned),
        "fees_cents_total": sum(int(r["fee_cents"]) for r in rentals),
        "refunds_cents_total": sum(int(r["refund_cents"]) for r in rentals),
        "deposits_held_cents": sum(
            int(r["deposit_cents"]) for r in due["rentals_active"]
        ),
        "forced_openings": len([r for r in rentals if r["status"] == "forced-open"]),
        "contents_held": len(due["contents_held"]),
        "cloakroom_checked_in": len(due["cloakroom_held"]),
        "cloakroom_collected": len(
            [c for c in cloakroom if c["status"] == "collected"]
        ),
    }
