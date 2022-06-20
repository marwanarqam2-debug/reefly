"""Giving: donors, campaigns, donations, pledges and sponsorships.

The fundraising side of the aquarium. A donation is money received --
it lands in the shared ``payments`` ledger under a sequential receipt
number, and a refund is a negative ledger row, never an edit. Campaigns
have a goal and a window; only an active campaign accepts donations,
and only inside its window. A pledge is a promise paid in instalments:
the schedule is derived from the start date and frequency, payments
cannot overrun the pledged total, and overdue pledges are those whose
expected-to-date amount is ahead of what has actually arrived.
Sponsorships attach a donor to one specimen, tank or exhibit for a
monthly amount over a fixed term; an exclusive sponsorship blocks any
other active sponsorship of the same target, payments advance the next
due date, and a sponsorship left unpaid past its grace period lapses.
Anonymous donors are never named in recognition reporting.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.exhibits import get_exhibit
from reefly.specimens import get_specimen
from reefly.store import Row, Store
from reefly.tanks import get_tank
from reefly.values import (
    add_months,
    format_money,
    now_iso,
    optional_text,
    parse_date,
    percent,
    today_iso,
    validate_choice,
    validate_code,
    validate_int,
    validate_text,
)
from reefly.visitors import EMAIL_RE, PAYMENT_METHODS, money_cents, record_payment

DONOR_KINDS = ("individual", "household", "business", "foundation")
DONOR_STATUSES = ("active", "inactive")
CAMPAIGN_STATUSES = ("draft", "active", "closed")
CAMPAIGN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("closed",),
    "closed": (),
}
DONATION_KINDS = ("one-off", "pledge-instalment", "sponsorship")
DONATION_STATUSES = ("received", "refunded")
PLEDGE_FREQUENCIES = ("monthly", "quarterly", "annual")
FREQUENCY_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}
PLEDGE_STATUSES = ("active", "completed", "cancelled", "defaulted")
SPONSORSHIP_STATUSES = ("active", "lapsed", "cancelled", "completed")
# Days a sponsorship may sit unpaid past its due date before it lapses.
SPONSORSHIP_GRACE_DAYS = 30


# -- donors ---------------------------------------------------------------


def get_donor(store: Store, code: str) -> Row:
    code = validate_code(code, "donor code")
    row = store.one("SELECT * FROM donors WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(f"donor {code} does not exist", code="donor_not_found")
    row["anonymous"] = bool(row["anonymous"])
    return row


def recognition_name(donor: Row) -> str:
    """The name safe to print publicly for this donor."""
    return "Anonymous" if donor["anonymous"] else str(donor["name"])


def create_donor(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "individual",
    email: str = "",
    phone: str = "",
    anonymous: bool = False,
    joined_on: str | None = None,
    notes: str = "",
) -> Row:
    code = validate_code(code, "donor code")
    name = validate_text(name, "name")
    kind = validate_choice(kind, DONOR_KINDS, "kind")
    email = optional_text(email, "email", max_len=200)
    if email and not EMAIL_RE.match(email):
        raise ValidationError(f"email {email!r} is not valid", code="invalid_email")
    phone = optional_text(phone, "phone", max_len=40)
    joined = parse_date(joined_on, "joined_on") if joined_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM donors WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"donor {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO donors (code, name, kind, email, phone, anonymous,"
            " status, joined_on, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
            (
                code,
                name,
                kind,
                email,
                phone,
                int(anonymous),
                joined,
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(conn, actor, "create", "donor", code, f"{name} ({kind})")
    return get_donor(store, code)


def list_donors(
    store: Store, *, status: str | None = None, kind: str | None = None
) -> list[Row]:
    sql = "SELECT * FROM donors"
    clauses: list[str] = []
    params: list[str] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, DONOR_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, DONOR_KINDS, "kind"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY code"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["anonymous"] = bool(row["anonymous"])
        row["recognition_name"] = recognition_name(row)
    return rows


def set_donor_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, DONOR_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        donor = get_donor(store, code)
        if donor["status"] == status:
            raise ConflictError(
                f"donor {donor['code']} is already {status}", code="no_change"
            )
        if status == "inactive":
            live = conn.execute(
                "SELECT (SELECT COUNT(*) FROM pledges WHERE donor_code = ?"
                "        AND status = 'active')"
                "     + (SELECT COUNT(*) FROM sponsorships WHERE donor_code = ?"
                "        AND status = 'active')",
                (donor["code"], donor["code"]),
            ).fetchone()[0]
            if live:
                raise ConflictError(
                    f"donor {donor['code']} still has {live} active "
                    "pledge(s)/sponsorship(s)",
                    code="donor_has_commitments",
                )
        conn.execute(
            "UPDATE donors SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), donor["code"]),
        )
        detail = f"{donor['status']} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "donor", str(donor["code"]), detail)
    return get_donor(store, code)


def donor_summary(store: Store, code: str) -> Row:
    donor = get_donor(store, code)
    totals = (
        store.one(
            "SELECT COUNT(*) AS donation_count,"
            " COALESCE(SUM(amount_cents), 0) AS total_cents,"
            " MAX(donated_on) AS last_gift_on"
            " FROM donations WHERE donor_code = ? AND status = 'received'",
            (donor["code"],),
        )
        or {}
    )
    donor.update(totals)
    donor["total"] = format_money(int(donor["total_cents"]))
    donor["recognition_name"] = recognition_name(donor)
    donor["active_pledges"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM pledges WHERE donor_code = ?"
            " AND status = 'active'",
            (donor["code"],),
        )
    )
    donor["active_sponsorships"] = int(
        store.scalar(
            "SELECT COUNT(*) FROM sponsorships WHERE donor_code = ?"
            " AND status = 'active'",
            (donor["code"],),
        )
    )
    return donor


# -- campaigns ------------------------------------------------------------


def get_campaign(store: Store, code: str) -> Row:
    code = validate_code(code, "campaign code")
    row = store.one("SELECT * FROM campaigns WHERE code = ?", (code,))
    if row is None:
        raise NotFoundError(
            f"campaign {code} does not exist", code="campaign_not_found"
        )
    return row


def create_campaign(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    goal: str,
    starts_on: str | None = None,
    ends_on: str | None = None,
    purpose: str = "",
    notes: str = "",
) -> Row:
    code = validate_code(code, "campaign code")
    name = validate_text(name, "name")
    goal_cents = money_cents(goal, "goal")
    if goal_cents <= 0:
        raise ValidationError("campaign goal must be positive", code="invalid_goal")
    starts = parse_date(starts_on, "starts_on") if starts_on else today_iso()
    ends = parse_date(ends_on, "ends_on") if ends_on else None
    if ends is not None and ends < starts:
        raise ValidationError(
            "campaign ends_on is before starts_on", code="invalid_window"
        )
    purpose = optional_text(purpose, "purpose", max_len=300)
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM campaigns WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"campaign {code} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO campaigns (code, name, goal_cents, starts_on, ends_on,"
            " status, purpose, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)",
            (code, name, goal_cents, starts, ends, purpose, notes, stamp, stamp),
        )
        store.audit(
            conn,
            actor,
            "create",
            "campaign",
            code,
            f"{name} goal {format_money(goal_cents)}",
        )
    return campaign_summary(store, code)


def set_campaign_status(
    store: Store, actor: str, code: str, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, CAMPAIGN_STATUSES, "status")
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        campaign = get_campaign(store, code)
        current = str(campaign["status"])
        if status not in CAMPAIGN_TRANSITIONS[current]:
            raise ConflictError(
                f"campaign cannot go from {current} to {status}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE campaigns SET status = ?, updated_at = ? WHERE code = ?",
            (status, now_iso(), campaign["code"]),
        )
        detail = f"{current} -> {status}" + (f": {reason}" if reason else "")
        store.audit(conn, actor, "status", "campaign", str(campaign["code"]), detail)
    return campaign_summary(store, code)


def campaign_summary(store: Store, code: str, *, as_of: str | None = None) -> Row:
    campaign = get_campaign(store, code)
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    totals = (
        store.one(
            "SELECT COUNT(*) AS donation_count,"
            " COUNT(DISTINCT donor_code) AS donor_count,"
            " COALESCE(SUM(amount_cents), 0) AS raised_cents"
            " FROM donations WHERE campaign_code = ? AND status = 'received'",
            (campaign["code"],),
        )
        or {}
    )
    campaign.update(totals)
    campaign["raised"] = format_money(int(campaign["raised_cents"]))
    campaign["goal"] = format_money(int(campaign["goal_cents"]))
    campaign["percent_of_goal"] = percent(
        float(campaign["raised_cents"]), float(campaign["goal_cents"])
    )
    campaign["goal_reached"] = int(campaign["raised_cents"]) >= int(
        campaign["goal_cents"]
    )
    campaign["remaining_cents"] = max(
        0, int(campaign["goal_cents"]) - int(campaign["raised_cents"])
    )
    ends = campaign["ends_on"]
    campaign["days_left"] = (
        (date.fromisoformat(str(ends)) - date.fromisoformat(day)).days if ends else None
    )
    return campaign


def list_campaigns(store: Store, *, status: str | None = None) -> list[Row]:
    sql = "SELECT code FROM campaigns"
    params: tuple[str, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (validate_choice(status, CAMPAIGN_STATUSES, "status"),)
    sql += " ORDER BY code"
    return [campaign_summary(store, str(r["code"])) for r in store.all(sql, params)]


def _require_campaign_accepting(campaign: Row, on: str) -> None:
    if campaign["status"] != "active":
        raise ConflictError(
            f"campaign {campaign['code']} is {campaign['status']}, not active",
            code="campaign_not_active",
        )
    if on < str(campaign["starts_on"]) or (
        campaign["ends_on"] and on > str(campaign["ends_on"])
    ):
        raise ConflictError(
            f"donation date {on} is outside campaign {campaign['code']}'s "
            f"window {campaign['starts_on']}..{campaign['ends_on'] or 'open'}",
            code="outside_campaign_window",
        )


# -- donations ------------------------------------------------------------


def _next_receipt(conn: sqlite3.Connection) -> str:
    count = conn.execute("SELECT COUNT(*) FROM donations").fetchone()[0]
    return f"DON-{int(count) + 1:06d}"


def _insert_donation(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    *,
    donor_code: str | None,
    campaign_code: str | None,
    kind: str,
    amount_cents: int,
    donated_on: str,
    method: str,
    pledge_id: int | None = None,
    sponsorship_id: int | None = None,
    notes: str = "",
) -> int:
    receipt = _next_receipt(conn)
    cursor = conn.execute(
        "INSERT INTO donations (receipt_number, donor_code, campaign_code,"
        " pledge_id, sponsorship_id, kind, amount_cents, donated_on, method,"
        " status, notes, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'received', ?, ?, ?)",
        (
            receipt,
            donor_code,
            campaign_code,
            pledge_id,
            sponsorship_id,
            kind,
            amount_cents,
            donated_on,
            method,
            notes,
            now_iso(),
            now_iso(),
        ),
    )
    donation_id = int(cursor.lastrowid or 0)
    record_payment(
        store,
        conn,
        kind="donation",
        amount_cents=amount_cents,
        reference=receipt,
        on=donated_on,
        method=method,
        actor=actor,
    )
    store.audit(
        conn,
        actor,
        "donation",
        "donation",
        receipt,
        f"{kind} {format_money(amount_cents)} from "
        f"{donor_code or 'anonymous walk-up'}",
    )
    return donation_id


def get_donation(store: Store, donation_id: int) -> Row:
    row = store.one(
        "SELECT d.*, dn.name AS donor_name FROM donations d"
        " LEFT JOIN donors dn ON dn.code = d.donor_code WHERE d.id = ?",
        (donation_id,),
    )
    if row is None:
        raise NotFoundError(
            f"donation {donation_id} does not exist", code="donation_not_found"
        )
    row["amount"] = format_money(int(row["amount_cents"]))
    return row


def record_donation(
    store: Store,
    actor: str,
    *,
    amount: str,
    donor_code: str | None = None,
    campaign_code: str | None = None,
    donated_on: str | None = None,
    method: str = "card",
    notes: str = "",
) -> Row:
    amount_cents = money_cents(amount, "amount")
    if amount_cents <= 0:
        raise ValidationError("donation amount must be positive", code="invalid_amount")
    method = validate_choice(method, PAYMENT_METHODS, "method")
    if method == "comp":
        raise ValidationError(
            "a donation cannot be paid by comp", code="invalid_method"
        )
    on = parse_date(donated_on, "donated_on") if donated_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        donor = get_donor(store, donor_code) if donor_code else None
        if donor is not None and donor["status"] != "active":
            raise ConflictError(
                f"donor {donor['code']} is inactive", code="donor_inactive"
            )
        campaign = get_campaign(store, campaign_code) if campaign_code else None
        if campaign is not None:
            _require_campaign_accepting(campaign, on)
        donation_id = _insert_donation(
            store,
            conn,
            actor,
            donor_code=str(donor["code"]) if donor else None,
            campaign_code=str(campaign["code"]) if campaign else None,
            kind="one-off",
            amount_cents=amount_cents,
            donated_on=on,
            method=method,
            notes=notes,
        )
    return get_donation(store, donation_id)


def refund_donation(
    store: Store,
    actor: str,
    donation_id: int,
    *,
    reason: str,
    on: str | None = None,
    method: str = "card",
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    method = validate_choice(method, PAYMENT_METHODS, "method")
    refund_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        donation = get_donation(store, donation_id)
        if donation["status"] != "received":
            raise ConflictError(
                f"donation {donation_id} is {donation['status']}, not received",
                code="invalid_transition",
            )
        if refund_on < str(donation["donated_on"]):
            raise ValidationError(
                "refund date is before the donation date", code="invalid_window"
            )
        conn.execute(
            "UPDATE donations SET status = 'refunded', refund_reason = ?,"
            " updated_at = ? WHERE id = ?",
            (reason, now_iso(), donation_id),
        )
        record_payment(
            store,
            conn,
            kind="refund",
            amount_cents=-int(donation["amount_cents"]),
            reference=str(donation["receipt_number"]),
            on=refund_on,
            method=method,
            actor=actor,
        )
        store.audit(
            conn,
            actor,
            "refund",
            "donation",
            str(donation["receipt_number"]),
            reason,
        )
    return get_donation(store, donation_id)


def list_donations(
    store: Store,
    *,
    donor_code: str | None = None,
    campaign_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Row]:
    sql = (
        "SELECT d.*, dn.name AS donor_name FROM donations d"
        " LEFT JOIN donors dn ON dn.code = d.donor_code"
    )
    clauses: list[str] = []
    params: list[str] = []
    if donor_code is not None:
        clauses.append("d.donor_code = ?")
        params.append(str(get_donor(store, donor_code)["code"]))
    if campaign_code is not None:
        clauses.append("d.campaign_code = ?")
        params.append(str(get_campaign(store, campaign_code)["code"]))
    if kind is not None:
        clauses.append("d.kind = ?")
        params.append(validate_choice(kind, DONATION_KINDS, "kind"))
    if status is not None:
        clauses.append("d.status = ?")
        params.append(validate_choice(status, DONATION_STATUSES, "status"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY d.donated_on, d.id"
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["amount"] = format_money(int(row["amount_cents"]))
    return rows


# -- pledges --------------------------------------------------------------


def get_pledge(store: Store, pledge_id: int) -> Row:
    row = store.one(
        "SELECT p.*, dn.name AS donor_name FROM pledges p"
        " JOIN donors dn ON dn.code = p.donor_code WHERE p.id = ?",
        (pledge_id,),
    )
    if row is None:
        raise NotFoundError(
            f"pledge {pledge_id} does not exist", code="pledge_not_found"
        )
    paid = int(
        store.scalar(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM donations"
            " WHERE pledge_id = ? AND status = 'received'",
            (pledge_id,),
        )
    )
    row["paid_cents"] = paid
    row["remaining_cents"] = max(0, int(row["total_cents"]) - paid)
    row["percent_paid"] = percent(float(paid), float(row["total_cents"]))
    row["instalments_total"] = math.ceil(
        int(row["total_cents"]) / int(row["instalment_cents"])
    )
    return row


def pledge_schedule(pledge: Row) -> list[Row]:
    """The instalment due dates and amounts implied by a pledge."""
    months = FREQUENCY_MONTHS[str(pledge["frequency"])]
    schedule: list[Row] = []
    remaining = int(pledge["total_cents"])
    index = 0
    while remaining > 0:
        amount = min(int(pledge["instalment_cents"]), remaining)
        schedule.append(
            {
                "instalment": index + 1,
                "due_on": add_months(str(pledge["starts_on"]), months * index),
                "amount_cents": amount,
                "amount": format_money(amount),
            }
        )
        remaining -= amount
        index += 1
    return schedule


def expected_paid_by(pledge: Row, as_of: str) -> int:
    """How much of the pledge should have arrived by ``as_of``."""
    return sum(
        int(item["amount_cents"])
        for item in pledge_schedule(pledge)
        if str(item["due_on"]) <= as_of
    )


def create_pledge(
    store: Store,
    actor: str,
    *,
    donor_code: str,
    total: str,
    instalment: str,
    frequency: str = "monthly",
    campaign_code: str | None = None,
    starts_on: str | None = None,
    notes: str = "",
) -> Row:
    total_cents = money_cents(total, "total")
    instalment_cents = money_cents(instalment, "instalment")
    if total_cents <= 0 or instalment_cents <= 0:
        raise ValidationError(
            "pledge total and instalment must be positive", code="invalid_amount"
        )
    if instalment_cents > total_cents:
        raise ValidationError(
            "instalment cannot exceed the pledged total", code="invalid_amount"
        )
    frequency = validate_choice(frequency, PLEDGE_FREQUENCIES, "frequency")
    starts = parse_date(starts_on, "starts_on") if starts_on else today_iso()
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        donor = get_donor(store, donor_code)
        if donor["status"] != "active":
            raise ConflictError(
                f"donor {donor['code']} is inactive", code="donor_inactive"
            )
        campaign = get_campaign(store, campaign_code) if campaign_code else None
        if campaign is not None and campaign["status"] != "active":
            raise ConflictError(
                f"campaign {campaign['code']} is {campaign['status']}, not active",
                code="campaign_not_active",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO pledges (donor_code, campaign_code, total_cents,"
            " instalment_cents, frequency, starts_on, status, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                donor["code"],
                campaign["code"] if campaign else None,
                total_cents,
                instalment_cents,
                frequency,
                starts,
                notes,
                stamp,
                stamp,
            ),
        )
        pledge_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "pledge",
            str(pledge_id),
            f"{donor['code']} {format_money(total_cents)} "
            f"{frequency} from {starts}",
        )
    result = get_pledge(store, pledge_id)
    result["schedule"] = pledge_schedule(result)
    return result


def pay_pledge_instalment(
    store: Store,
    actor: str,
    pledge_id: int,
    *,
    amount: str | None = None,
    on: str | None = None,
    method: str = "card",
) -> Row:
    method = validate_choice(method, PAYMENT_METHODS, "method")
    paid_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        pledge = get_pledge(store, pledge_id)
        if pledge["status"] != "active":
            raise ConflictError(
                f"pledge {pledge_id} is {pledge['status']}, not active",
                code="invalid_transition",
            )
        remaining = int(pledge["remaining_cents"])
        amount_cents = (
            money_cents(amount, "amount")
            if amount is not None
            else min(int(pledge["instalment_cents"]), remaining)
        )
        if amount_cents <= 0:
            raise ValidationError("amount must be positive", code="invalid_amount")
        if amount_cents > remaining:
            raise ConflictError(
                f"payment {format_money(amount_cents)} exceeds the "
                f"{format_money(remaining)} left on pledge {pledge_id}",
                code="pledge_overpaid",
            )
        campaign_code = pledge["campaign_code"]
        if campaign_code:
            _require_campaign_accepting(
                get_campaign(store, str(campaign_code)), paid_on
            )
        _insert_donation(
            store,
            conn,
            actor,
            donor_code=str(pledge["donor_code"]),
            campaign_code=str(campaign_code) if campaign_code else None,
            kind="pledge-instalment",
            amount_cents=amount_cents,
            donated_on=paid_on,
            method=method,
            pledge_id=pledge_id,
        )
        if amount_cents == remaining:
            conn.execute(
                "UPDATE pledges SET status = 'completed', updated_at = ?"
                " WHERE id = ?",
                (now_iso(), pledge_id),
            )
            store.audit(
                conn,
                actor,
                "complete",
                "pledge",
                str(pledge_id),
                f"fully paid {format_money(int(pledge['total_cents']))}",
            )
    return get_pledge(store, pledge_id)


def set_pledge_status(
    store: Store, actor: str, pledge_id: int, status: str, *, reason: str = ""
) -> Row:
    status = validate_choice(status, PLEDGE_STATUSES, "status")
    if status not in ("cancelled", "defaulted"):
        raise ValidationError(
            "a pledge can only be cancelled or marked defaulted directly; "
            "completion happens by paying it off",
            code="invalid_transition",
        )
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        pledge = get_pledge(store, pledge_id)
        if pledge["status"] != "active":
            raise ConflictError(
                f"pledge {pledge_id} is {pledge['status']}, not active",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE pledges SET status = ?, updated_at = ? WHERE id = ?",
            (status, now_iso(), pledge_id),
        )
        store.audit(
            conn,
            actor,
            "status",
            "pledge",
            str(pledge_id),
            f"active -> {status}: {reason}",
        )
    return get_pledge(store, pledge_id)


def list_pledges(
    store: Store, *, donor_code: str | None = None, status: str | None = None
) -> list[Row]:
    sql = "SELECT id FROM pledges"
    clauses: list[str] = []
    params: list[str] = []
    if donor_code is not None:
        clauses.append("donor_code = ?")
        params.append(str(get_donor(store, donor_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, PLEDGE_STATUSES, "status"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id"
    return [get_pledge(store, int(r["id"])) for r in store.all(sql, tuple(params))]


def overdue_pledges(store: Store, as_of: str | None = None) -> list[Row]:
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    overdue: list[Row] = []
    for pledge in list_pledges(store, status="active"):
        expected = expected_paid_by(pledge, day)
        shortfall = expected - int(pledge["paid_cents"])
        if shortfall > 0:
            pledge["as_of"] = day
            pledge["expected_cents"] = expected
            pledge["shortfall_cents"] = shortfall
            pledge["shortfall"] = format_money(shortfall)
            overdue.append(pledge)
    return overdue


# -- sponsorships ---------------------------------------------------------


def _sponsorship_target(row: Row) -> str:
    for key, label in (
        ("specimen_code", "specimen"),
        ("tank_code", "tank"),
        ("exhibit_code", "exhibit"),
    ):
        if row.get(key):
            return f"{label} {row[key]}"
    return "unknown"


def get_sponsorship(store: Store, sponsorship_id: int) -> Row:
    row = store.one(
        "SELECT s.*, dn.name AS donor_name, dn.anonymous AS donor_anonymous"
        " FROM sponsorships s JOIN donors dn ON dn.code = s.donor_code"
        " WHERE s.id = ?",
        (sponsorship_id,),
    )
    if row is None:
        raise NotFoundError(
            f"sponsorship {sponsorship_id} does not exist",
            code="sponsorship_not_found",
        )
    row["exclusive"] = bool(row["exclusive"])
    row["donor_anonymous"] = bool(row["donor_anonymous"])
    row["target"] = _sponsorship_target(row)
    row["monthly"] = format_money(int(row["monthly_cents"]))
    paid = int(
        store.scalar(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM donations"
            " WHERE sponsorship_id = ? AND status = 'received'",
            (sponsorship_id,),
        )
    )
    row["paid_cents"] = paid
    return row


def create_sponsorship(
    store: Store,
    actor: str,
    *,
    donor_code: str,
    monthly: str,
    specimen_code: str | None = None,
    tank_code: str | None = None,
    exhibit_code: str | None = None,
    term_months: int = 12,
    starts_on: str | None = None,
    exclusive: bool = False,
    recognition_name_override: str = "",
    notes: str = "",
) -> Row:
    monthly_cents = money_cents(monthly, "monthly")
    if monthly_cents <= 0:
        raise ValidationError("monthly amount must be positive", code="invalid_amount")
    term_months = validate_int(term_months, "term_months", minimum=1, maximum=60)
    starts = parse_date(starts_on, "starts_on") if starts_on else today_iso()
    targets = [t for t in (specimen_code, tank_code, exhibit_code) if t]
    if len(targets) != 1:
        raise ValidationError(
            "a sponsorship needs exactly one of specimen, tank or exhibit",
            code="sponsorship_target",
        )
    recognition = optional_text(
        recognition_name_override, "recognition_name", max_len=120
    )
    notes = optional_text(notes, "notes")
    ends = add_months(starts, term_months)
    with store.mutate(actor) as conn:
        donor = get_donor(store, donor_code)
        if donor["status"] != "active":
            raise ConflictError(
                f"donor {donor['code']} is inactive", code="donor_inactive"
            )
        specimen = get_specimen(store, specimen_code) if specimen_code else None
        if specimen is not None and specimen["status"] in (
            "deceased",
            "transferred-out",
            "released",
        ):
            raise ConflictError(
                f"specimen {specimen['code']} is {specimen['status']} and "
                "cannot be sponsored",
                code="specimen_not_sponsorable",
            )
        tank = get_tank(store, tank_code) if tank_code else None
        exhibit = get_exhibit(store, exhibit_code) if exhibit_code else None
        column, value = (
            ("specimen_code", specimen["code"])
            if specimen
            else ("tank_code", tank["code"])
            if tank
            else ("exhibit_code", exhibit["code"] if exhibit else None)
        )
        # Column name comes from the fixed tuple above, never user input.
        others = conn.execute(
            f"SELECT id, exclusive FROM sponsorships WHERE {column} = ?"  # noqa: S608
            " AND status = 'active'",
            (value,),
        ).fetchall()
        if others and (exclusive or any(int(o["exclusive"]) for o in others)):
            raise ConflictError(
                f"{column.replace('_code', '')} {value} already has an "
                "active sponsorship that conflicts with exclusivity",
                code="exclusive_sponsorship_conflict",
            )
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO sponsorships (donor_code, specimen_code, tank_code,"
            " exhibit_code, monthly_cents, term_months, starts_on, ends_on,"
            " next_due_on, status, exclusive, recognition_name, notes,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)",
            (
                donor["code"],
                specimen["code"] if specimen else None,
                tank["code"] if tank else None,
                exhibit["code"] if exhibit else None,
                monthly_cents,
                term_months,
                starts,
                ends,
                starts,
                int(exclusive),
                recognition,
                notes,
                stamp,
                stamp,
            ),
        )
        sponsorship_id = int(cursor.lastrowid or 0)
        store.audit(
            conn,
            actor,
            "create",
            "sponsorship",
            str(sponsorship_id),
            f"{donor['code']} {format_money(monthly_cents)}/month " f"{starts}..{ends}",
        )
    return get_sponsorship(store, sponsorship_id)


def pay_sponsorship(
    store: Store,
    actor: str,
    sponsorship_id: int,
    *,
    months: int = 1,
    on: str | None = None,
    method: str = "card",
) -> Row:
    months = validate_int(months, "months", minimum=1, maximum=60)
    method = validate_choice(method, PAYMENT_METHODS, "method")
    paid_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        sponsorship = get_sponsorship(store, sponsorship_id)
        if sponsorship["status"] != "active":
            raise ConflictError(
                f"sponsorship {sponsorship_id} is {sponsorship['status']}, "
                "not active",
                code="invalid_transition",
            )
        next_due = add_months(str(sponsorship["next_due_on"]), months)
        if next_due > str(sponsorship["ends_on"]):
            raise ConflictError(
                f"paying {months} month(s) runs past the sponsorship term "
                f"ending {sponsorship['ends_on']}",
                code="sponsorship_overpaid",
            )
        amount_cents = int(sponsorship["monthly_cents"]) * months
        _insert_donation(
            store,
            conn,
            actor,
            donor_code=str(sponsorship["donor_code"]),
            campaign_code=None,
            kind="sponsorship",
            amount_cents=amount_cents,
            donated_on=paid_on,
            method=method,
            sponsorship_id=sponsorship_id,
        )
        completed = next_due >= str(sponsorship["ends_on"])
        conn.execute(
            "UPDATE sponsorships SET last_paid_on = ?, next_due_on = ?,"
            " status = ?, updated_at = ? WHERE id = ?",
            (
                paid_on,
                next_due,
                "completed" if completed else "active",
                now_iso(),
                sponsorship_id,
            ),
        )
        store.audit(
            conn,
            actor,
            "payment",
            "sponsorship",
            str(sponsorship_id),
            f"{months} month(s) {format_money(amount_cents)}"
            + ("; term complete" if completed else f"; next due {next_due}"),
        )
    return get_sponsorship(store, sponsorship_id)


def renew_sponsorship(
    store: Store,
    actor: str,
    sponsorship_id: int,
    *,
    term_months: int = 12,
    on: str | None = None,
) -> Row:
    term_months = validate_int(term_months, "term_months", minimum=1, maximum=60)
    renewed_on = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        sponsorship = get_sponsorship(store, sponsorship_id)
        if sponsorship["status"] == "cancelled":
            raise ConflictError(
                f"sponsorship {sponsorship_id} is cancelled and cannot renew",
                code="invalid_transition",
            )
        if sponsorship["exclusive"]:
            column = next(
                k
                for k in ("specimen_code", "tank_code", "exhibit_code")
                if sponsorship[k]
            )
            clash = conn.execute(
                f"SELECT id FROM sponsorships WHERE {column} = ?"  # noqa: S608
                " AND status = 'active' AND id != ?",
                (sponsorship[column], sponsorship_id),
            ).fetchone()
            if clash:
                raise ConflictError(
                    "another active sponsorship now holds this target",
                    code="exclusive_sponsorship_conflict",
                )
        base = max(str(sponsorship["ends_on"]), renewed_on)
        new_ends = add_months(base, term_months)
        next_due = str(sponsorship["next_due_on"])
        if sponsorship["status"] in ("lapsed", "completed") or next_due < renewed_on:
            next_due = renewed_on
        conn.execute(
            "UPDATE sponsorships SET ends_on = ?, next_due_on = ?,"
            " term_months = term_months + ?, status = 'active',"
            " updated_at = ? WHERE id = ?",
            (new_ends, next_due, term_months, now_iso(), sponsorship_id),
        )
        store.audit(
            conn,
            actor,
            "renew",
            "sponsorship",
            str(sponsorship_id),
            f"+{term_months} months to {new_ends}",
        )
    return get_sponsorship(store, sponsorship_id)


def cancel_sponsorship(
    store: Store, actor: str, sponsorship_id: int, *, reason: str
) -> Row:
    reason = validate_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        sponsorship = get_sponsorship(store, sponsorship_id)
        if sponsorship["status"] in ("cancelled", "completed"):
            raise ConflictError(
                f"sponsorship {sponsorship_id} is already " f"{sponsorship['status']}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE sponsorships SET status = 'cancelled', updated_at = ?"
            " WHERE id = ?",
            (now_iso(), sponsorship_id),
        )
        store.audit(conn, actor, "cancel", "sponsorship", str(sponsorship_id), reason)
    return get_sponsorship(store, sponsorship_id)


def lapse_overdue_sponsorships(
    store: Store, actor: str, *, as_of: str | None = None
) -> Row:
    """Lapse active sponsorships unpaid past the grace period."""
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    cutoff = (
        date.fromisoformat(day) - timedelta(days=SPONSORSHIP_GRACE_DAYS)
    ).isoformat()
    lapsed: list[int] = []
    with store.mutate(actor) as conn:
        rows = conn.execute(
            "SELECT id, next_due_on FROM sponsorships WHERE status = 'active'"
            " AND next_due_on < ? ORDER BY id",
            (cutoff,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE sponsorships SET status = 'lapsed', updated_at = ?"
                " WHERE id = ?",
                (now_iso(), int(row["id"])),
            )
            store.audit(
                conn,
                actor,
                "lapse",
                "sponsorship",
                str(row["id"]),
                f"unpaid since due {row['next_due_on']} "
                f"(grace {SPONSORSHIP_GRACE_DAYS}d)",
            )
            lapsed.append(int(row["id"]))
    return {"as_of": day, "lapsed_count": len(lapsed), "lapsed_ids": lapsed}


def list_sponsorships(
    store: Store,
    *,
    donor_code: str | None = None,
    status: str | None = None,
    due_before: str | None = None,
) -> list[Row]:
    sql = "SELECT id FROM sponsorships"
    clauses: list[str] = []
    params: list[str] = []
    if donor_code is not None:
        clauses.append("donor_code = ?")
        params.append(str(get_donor(store, donor_code)["code"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(validate_choice(status, SPONSORSHIP_STATUSES, "status"))
    if due_before is not None:
        clauses.append("status = 'active' AND next_due_on <= ?")
        params.append(parse_date(due_before, "due_before"))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY next_due_on, id"
    return [get_sponsorship(store, int(r["id"])) for r in store.all(sql, tuple(params))]


# -- reporting ------------------------------------------------------------


def giving_report(
    store: Store, *, since: str | None = None, until: str | None = None
) -> Row:
    """Received giving by kind and campaign, with top recognised donors."""
    since_date = parse_date(since, "since") if since else "0000-01-01"
    until_date = parse_date(until, "until") if until else "9999-12-31"
    if until_date < since_date:
        raise ValidationError("until is before since", code="invalid_window")
    by_kind = store.all(
        "SELECT kind, COUNT(*) AS donation_count,"
        " COALESCE(SUM(amount_cents), 0) AS total_cents FROM donations"
        " WHERE status = 'received' AND donated_on BETWEEN ? AND ?"
        " GROUP BY kind ORDER BY kind",
        (since_date, until_date),
    )
    by_campaign = store.all(
        "SELECT COALESCE(campaign_code, 'GENERAL') AS campaign_code,"
        " COUNT(*) AS donation_count,"
        " COALESCE(SUM(amount_cents), 0) AS total_cents FROM donations"
        " WHERE status = 'received' AND donated_on BETWEEN ? AND ?"
        " GROUP BY campaign_code ORDER BY total_cents DESC",
        (since_date, until_date),
    )
    top = store.all(
        "SELECT dn.code AS donor_code, dn.name, dn.anonymous,"
        " COUNT(*) AS donation_count,"
        " COALESCE(SUM(d.amount_cents), 0) AS total_cents"
        " FROM donations d JOIN donors dn ON dn.code = d.donor_code"
        " WHERE d.status = 'received' AND d.donated_on BETWEEN ? AND ?"
        " GROUP BY dn.code ORDER BY total_cents DESC LIMIT 10",
        (since_date, until_date),
    )
    for row in top:
        row["anonymous"] = bool(row["anonymous"])
        row["recognition_name"] = recognition_name(row)
        if row["anonymous"]:
            row["name"] = "Anonymous"
        row["total"] = format_money(int(row["total_cents"]))
    total_cents = sum(int(r["total_cents"]) for r in by_kind)
    return {
        "since": None if since is None else since_date,
        "until": None if until is None else until_date,
        "total_cents": total_cents,
        "total": format_money(total_cents),
        "donation_count": sum(int(r["donation_count"]) for r in by_kind),
        "by_kind": by_kind,
        "by_campaign": by_campaign,
        "top_donors": top,
        "active_pledges": int(
            store.scalar("SELECT COUNT(*) FROM pledges WHERE status = 'active'")
        ),
        "active_sponsorships": int(
            store.scalar("SELECT COUNT(*) FROM sponsorships WHERE status = 'active'")
        ),
        "monthly_sponsorship_cents": int(
            store.scalar(
                "SELECT COALESCE(SUM(monthly_cents), 0) FROM sponsorships"
                " WHERE status = 'active'"
            )
        ),
    }
