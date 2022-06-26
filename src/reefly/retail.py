"""Retail and cafe: products, stock, sales, refunds and margin reports.

The shop and the cafe share one stock ledger. A product is a SKU with a
price, a unit cost, stock on hand, a reorder level and -- mainly for
cafe lines -- an expiry date; perishable lines (anything with an expiry
date unless said otherwise) are never restocked from a refund, because
returned food does not go back on the shelf. Selling snapshots the unit
price and cost onto each sale line, refuses inactive, expired or
out-of-stock lines, and lands in the shared ``payments`` ledger under
kind ``retail`` with a sequential ``RET-`` receipt; a refund is a
negative ledger row against the same receipt, never an edit. A live
member's plan discount applies automatically (capped at 50%); a manual
discount above 20% needs a recorded reason. Stock only moves through
sales, refunds and reasoned adjustments, so shrinkage and waste are
reportable rather than silent.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Row, Store
from reefly.values import (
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
from reefly.visitors import (
    PAYMENT_METHODS,
    get_member,
    get_plan,
    money_cents,
    record_payment,
)

CATEGORIES = ("retail", "cafe")
SALE_STATUSES = ("completed", "partially-refunded", "refunded")
ADJUSTMENT_KINDS = ("restock", "shrinkage", "waste", "correction")
MAX_DISCOUNT_PERCENT = 50
REASON_DISCOUNT_PERCENT = 20
METHODS = tuple(m for m in PAYMENT_METHODS if m != "comp")


# -- products -----------------------------------------------------------


def _enrich_product(row: Row, as_of: str | None = None) -> Row:
    day = as_of or today_iso()
    row["active"] = bool(row["active"])
    row["perishable"] = bool(row["perishable"])
    row["price"] = format_money(int(row["price_cents"]))
    row["cost"] = format_money(int(row["cost_cents"]))
    row["stock_value_cents"] = int(row["stock"]) * int(row["cost_cents"])
    row["stock_value"] = format_money(int(row["stock_value_cents"]))
    row["unit_margin_cents"] = int(row["price_cents"]) - int(row["cost_cents"])
    row["unit_margin_percent"] = percent(
        float(row["unit_margin_cents"]), float(row["price_cents"])
    )
    row["low_stock"] = bool(row["active"]) and int(row["stock"]) <= int(
        row["reorder_level"]
    )
    row["expired"] = bool(row["expires_on"]) and str(row["expires_on"]) < day
    row["days_to_expiry"] = (
        (date.fromisoformat(str(row["expires_on"])) - date.fromisoformat(day)).days
        if row["expires_on"]
        else None
    )
    return row


def get_product(store: Store, sku: str) -> Row:
    sku = validate_code(sku, "sku")
    row = store.one("SELECT * FROM products WHERE sku = ?", (sku,))
    if row is None:
        raise NotFoundError(f"product {sku} does not exist", code="product_not_found")
    return _enrich_product(row)


def create_product(
    store: Store,
    actor: str,
    *,
    sku: str,
    name: str,
    category: str = "retail",
    price: str,
    cost: str = "0",
    stock: int = 0,
    reorder_level: int = 0,
    expires_on: str | None = None,
    perishable: bool | None = None,
    notes: str = "",
) -> Row:
    sku = validate_code(sku, "sku")
    name = validate_text(name, "name")
    category = validate_choice(category, CATEGORIES, "category")
    price_cents = money_cents(price, "price")
    cost_cents = money_cents(cost, "cost")
    stock = validate_int(stock, "stock", minimum=0, maximum=1_000_000)
    reorder_level = validate_int(
        reorder_level, "reorder_level", minimum=0, maximum=1_000_000
    )
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    is_perishable = bool(expires) if perishable is None else perishable
    notes = optional_text(notes, "notes")
    with store.mutate(actor) as conn:
        if conn.execute("SELECT 1 FROM products WHERE sku = ?", (sku,)).fetchone():
            raise ConflictError(f"product {sku} already exists", code="duplicate")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO products (sku, name, category, price_cents,"
            " cost_cents, stock, reorder_level, expires_on, perishable,"
            " active, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (
                sku,
                name,
                category,
                price_cents,
                cost_cents,
                stock,
                reorder_level,
                expires,
                int(is_perishable),
                notes,
                stamp,
                stamp,
            ),
        )
        store.audit(
            conn,
            actor,
            "create",
            "product",
            sku,
            f"{category} {name} {format_money(price_cents)} stock {stock}"
            + (f" expires {expires}" if expires else ""),
        )
    return get_product(store, sku)


def list_products(
    store: Store,
    *,
    category: str | None = None,
    active: bool | None = None,
) -> list[Row]:
    clauses: list[str] = []
    params: list[object] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(validate_choice(category, CATEGORIES, "category"))
    if active is not None:
        clauses.append("active = ?")
        params.append(int(active))
    sql = "SELECT * FROM products"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY category, sku"
    return [_enrich_product(row) for row in store.all(sql, tuple(params))]


def update_product_price(
    store: Store,
    actor: str,
    sku: str,
    *,
    price: str | None = None,
    cost: str | None = None,
) -> Row:
    if price is None and cost is None:
        raise ValidationError(
            "give --price and/or --cost to update", code="nothing_to_update"
        )
    price_cents = money_cents(price, "price") if price is not None else None
    cost_cents = money_cents(cost, "cost") if cost is not None else None
    with store.mutate(actor) as conn:
        product = get_product(store, sku)
        new_price = (
            price_cents if price_cents is not None else int(product["price_cents"])
        )
        new_cost = cost_cents if cost_cents is not None else int(product["cost_cents"])
        conn.execute(
            "UPDATE products SET price_cents = ?, cost_cents = ?,"
            " updated_at = ? WHERE sku = ?",
            (new_price, new_cost, now_iso(), product["sku"]),
        )
        store.audit(
            conn,
            actor,
            "price",
            "product",
            str(product["sku"]),
            f"price {format_money(int(product['price_cents']))} ->"
            f" {format_money(new_price)}, cost"
            f" {format_money(int(product['cost_cents']))} ->"
            f" {format_money(new_cost)}",
        )
    return get_product(store, sku)


def _adjust_stock(
    store: Store,
    conn: sqlite3.Connection,
    actor: str,
    product: Row,
    *,
    kind: str,
    delta: int,
    reason: str,
    on: str,
) -> int:
    stock_after = int(product["stock"]) + delta
    if stock_after < 0:
        raise ConflictError(
            f"product {product['sku']} has {product['stock']} in stock;"
            f" adjustment of {delta} would take it negative",
            code="insufficient_stock",
        )
    conn.execute(
        "UPDATE products SET stock = ?, updated_at = ? WHERE sku = ?",
        (stock_after, now_iso(), product["sku"]),
    )
    conn.execute(
        "INSERT INTO stock_adjustments (sku, kind, delta, unit_cost_cents,"
        " stock_after, reason, adjusted_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            product["sku"],
            kind,
            delta,
            int(product["cost_cents"]),
            stock_after,
            reason,
            on,
            actor,
            now_iso(),
        ),
    )
    store.audit(
        conn,
        actor,
        kind,
        "product",
        str(product["sku"]),
        f"{delta:+d} -> {stock_after}: {reason}",
    )
    return stock_after


def restock_product(
    store: Store,
    actor: str,
    sku: str,
    *,
    quantity: int,
    reason: str,
    on: str | None = None,
    expires_on: str | None = None,
) -> Row:
    quantity = validate_int(quantity, "quantity", minimum=1, maximum=1_000_000)
    reason = validate_text(reason, "reason", max_len=300)
    day = parse_date(on, "on") if on else today_iso()
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    with store.mutate(actor) as conn:
        product = get_product(store, sku)
        if expires is not None:
            conn.execute(
                "UPDATE products SET expires_on = ?, perishable = 1" " WHERE sku = ?",
                (expires, product["sku"]),
            )
        _adjust_stock(
            store,
            conn,
            actor,
            product,
            kind="restock",
            delta=quantity,
            reason=reason,
            on=day,
        )
    return get_product(store, sku)


def adjust_stock(
    store: Store,
    actor: str,
    sku: str,
    *,
    delta: int,
    kind: str = "correction",
    reason: str,
    on: str | None = None,
) -> Row:
    delta = validate_int(delta, "delta", minimum=-1_000_000, maximum=1_000_000)
    if delta == 0:
        raise ValidationError("delta must not be zero", code="invalid_delta")
    kind = validate_choice(kind, ("shrinkage", "waste", "correction"), "kind")
    if kind in ("shrinkage", "waste") and delta > 0:
        raise ValidationError(
            f"a {kind} adjustment must reduce stock (negative delta)",
            code="invalid_delta",
        )
    reason = validate_text(reason, "reason", max_len=300)
    day = parse_date(on, "on") if on else today_iso()
    with store.mutate(actor) as conn:
        product = get_product(store, sku)
        _adjust_stock(
            store, conn, actor, product, kind=kind, delta=delta, reason=reason, on=day
        )
    return get_product(store, sku)


def set_product_active(
    store: Store, actor: str, sku: str, active: bool, *, reason: str = ""
) -> Row:
    reason = optional_text(reason, "reason", max_len=300)
    with store.mutate(actor) as conn:
        product = get_product(store, sku)
        if bool(product["active"]) == active:
            raise ConflictError(
                f"product {product['sku']} is already"
                f" {'active' if active else 'inactive'}",
                code="invalid_transition",
            )
        conn.execute(
            "UPDATE products SET active = ?, updated_at = ? WHERE sku = ?",
            (int(active), now_iso(), product["sku"]),
        )
        store.audit(
            conn,
            actor,
            "activate" if active else "deactivate",
            "product",
            str(product["sku"]),
            reason or ("reactivated" if active else "deactivated"),
        )
    return get_product(store, sku)


def list_adjustments(
    store: Store,
    *,
    sku: str | None = None,
    kind: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if sku is not None:
        clauses.append("sku = ?")
        params.append(str(get_product(store, sku)["sku"]))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(validate_choice(kind, ADJUSTMENT_KINDS, "kind"))
    sql = "SELECT * FROM stock_adjustments"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY adjusted_on DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["value_cents"] = int(row["delta"]) * int(row["unit_cost_cents"])
        row["value"] = format_money(int(row["value_cents"]))
    return rows


# -- sales ----------------------------------------------------------------


def parse_sale_lines(specs: list[str]) -> list[tuple[str, int]]:
    """Parse CLI ``SKU:QTY`` specs, merging repeated SKUs."""
    merged: dict[str, int] = {}
    order: list[str] = []
    for spec in specs:
        sku, sep, qty = spec.partition(":")
        if not sep or not qty.strip().isdigit():
            raise ValidationError(
                f"sale line must look like SKU:QTY; got {spec!r}",
                code="invalid_line",
            )
        code = validate_code(sku, "sku")
        quantity = validate_int(int(qty), "quantity", minimum=1, maximum=100_000)
        if code not in merged:
            order.append(code)
        merged[code] = merged.get(code, 0) + quantity
    if not order:
        raise ValidationError("a sale needs at least one line", code="empty_sale")
    return [(code, merged[code]) for code in order]


def _merge_lines(lines: list[tuple[str, int]]) -> list[tuple[str, int]]:
    merged: dict[str, int] = {}
    order: list[str] = []
    for sku, quantity in lines:
        code = validate_code(sku, "sku")
        quantity = validate_int(quantity, "quantity", minimum=1, maximum=100_000)
        if code not in merged:
            order.append(code)
        merged[code] = merged.get(code, 0) + quantity
    if not order:
        raise ValidationError("a sale needs at least one line", code="empty_sale")
    return [(code, merged[code]) for code in order]


def _next_receipt(conn: sqlite3.Connection) -> str:
    count = conn.execute("SELECT COUNT(*) FROM retail_sales").fetchone()[0]
    return f"RET-{int(count) + 1:06d}"


def sale_summary(store: Store, sale_id: int) -> Row:
    sale_id = validate_int(sale_id, "sale_id", minimum=1)
    row = store.one("SELECT * FROM retail_sales WHERE id = ?", (sale_id,))
    if row is None:
        raise NotFoundError(
            f"retail sale {sale_id} does not exist", code="sale_not_found"
        )
    lines = store.all(
        "SELECT l.*, p.name FROM retail_sale_lines l"
        " JOIN products p ON p.sku = l.sku WHERE l.sale_id = ? ORDER BY l.id",
        (sale_id,),
    )
    for line in lines:
        line["perishable"] = bool(line["perishable"])
        line["line_total_cents"] = int(line["quantity"]) * int(line["unit_price_cents"])
        line["line_cost_cents"] = int(line["quantity"]) * int(line["unit_cost_cents"])
        line["remaining_quantity"] = int(line["quantity"]) - int(
            line["refunded_quantity"]
        )
    row["lines"] = lines
    row["units"] = sum(int(line["quantity"]) for line in lines)
    row["refunded_units"] = sum(int(line["refunded_quantity"]) for line in lines)
    for key in ("subtotal", "discount", "total", "cost", "margin", "refund"):
        row[key] = format_money(int(row[f"{key}_cents"]))
    row["margin_percent"] = percent(
        float(row["margin_cents"]), float(row["total_cents"])
    )
    return row


def get_sale_by_receipt(store: Store, receipt: str) -> Row:
    row = store.one(
        "SELECT id FROM retail_sales WHERE receipt_number = ?",
        (receipt.strip().upper(),),
    )
    if row is None:
        raise NotFoundError(
            f"retail receipt {receipt!r} does not exist", code="sale_not_found"
        )
    return sale_summary(store, int(row["id"]))


def create_sale(
    store: Store,
    actor: str,
    *,
    lines: list[tuple[str, int]],
    sold_on: str | None = None,
    member_code: str | None = None,
    discount_percent: int | None = None,
    discount_reason: str = "",
    method: str = "card",
    notes: str = "",
) -> Row:
    merged = _merge_lines(lines)
    sold = parse_date(sold_on, "sold_on") if sold_on else today_iso()
    method = validate_choice(method, METHODS, "method")
    discount_reason = optional_text(discount_reason, "discount_reason", max_len=300)
    notes = optional_text(notes, "notes")
    if discount_percent is not None:
        discount_percent = validate_int(
            discount_percent,
            "discount_percent",
            minimum=0,
            maximum=MAX_DISCOUNT_PERCENT,
        )
        if discount_percent > REASON_DISCOUNT_PERCENT and not discount_reason:
            raise ValidationError(
                f"a discount above {REASON_DISCOUNT_PERCENT}% needs a reason",
                code="reason_required",
            )
    with store.mutate(actor) as conn:
        member: Row | None = None
        discount = discount_percent or 0
        if member_code:
            member = get_member(store, member_code)
            live = member["status"] == "active" and str(
                member["joined_on"]
            ) <= sold <= str(member["expires_on"])
            if not live:
                raise ConflictError(
                    f"member {member['code']} is not live on {sold}",
                    code="member_not_live",
                )
            if discount_percent is None:
                plan = get_plan(store, str(member["plan_code"]))
                discount = min(
                    int(plan["ticket_discount_percent"]), MAX_DISCOUNT_PERCENT
                )
                if discount and not discount_reason:
                    discount_reason = (
                        f"member {member['code']} plan {plan['code']} discount"
                    )
        products: list[tuple[Row, int]] = []
        for sku, quantity in merged:
            product = get_product(store, sku)
            if not product["active"]:
                raise ConflictError(
                    f"product {sku} is deactivated and cannot be sold",
                    code="product_inactive",
                )
            if product["expires_on"] and str(product["expires_on"]) < sold:
                raise ConflictError(
                    f"product {sku} expired on {product['expires_on']}"
                    f" and cannot be sold on {sold}",
                    code="product_expired",
                )
            if int(product["stock"]) < quantity:
                raise ConflictError(
                    f"product {sku} has {product['stock']} in stock,"
                    f" cannot sell {quantity}",
                    code="insufficient_stock",
                )
            products.append((product, quantity))
        subtotal = sum(int(p["price_cents"]) * q for p, q in products)
        cost = sum(int(p["cost_cents"]) * q for p, q in products)
        discount_cents = round(subtotal * discount / 100)
        total = subtotal - discount_cents
        receipt = _next_receipt(conn)
        stamp = now_iso()
        cursor = conn.execute(
            "INSERT INTO retail_sales (receipt_number, sold_on, member_code,"
            " discount_percent, discount_reason, subtotal_cents,"
            " discount_cents, total_cents, cost_cents, margin_cents,"
            " method, status, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)",
            (
                receipt,
                sold,
                member["code"] if member else None,
                discount,
                discount_reason,
                subtotal,
                discount_cents,
                total,
                cost,
                total - cost,
                method,
                notes,
                stamp,
                stamp,
            ),
        )
        sale_id = int(cursor.lastrowid or 0)
        for product, quantity in products:
            conn.execute(
                "INSERT INTO retail_sale_lines (sale_id, sku, category,"
                " quantity, unit_price_cents, unit_cost_cents, perishable,"
                " expires_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sale_id,
                    product["sku"],
                    product["category"],
                    quantity,
                    int(product["price_cents"]),
                    int(product["cost_cents"]),
                    int(bool(product["perishable"])),
                    product["expires_on"],
                    stamp,
                ),
            )
            conn.execute(
                "UPDATE products SET stock = stock - ?, updated_at = ?"
                " WHERE sku = ?",
                (quantity, stamp, product["sku"]),
            )
        store.audit(
            conn,
            actor,
            "sale",
            "retail_sale",
            receipt,
            f"{sum(q for _, q in products)} units {format_money(total)}"
            + (f" -{discount}% ({discount_reason})" if discount else "")
            + (f" member {member['code']}" if member else ""),
        )
        record_payment(
            store,
            conn,
            kind="retail",
            amount_cents=total,
            reference=receipt,
            on=sold,
            method=method,
            actor=actor,
        )
    return sale_summary(store, sale_id)


def list_sales(
    store: Store,
    *,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
) -> list[Row]:
    limit = validate_int(limit, "limit", minimum=1, maximum=1000)
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("s.status = ?")
        params.append(validate_choice(status, SALE_STATUSES, "status"))
    if date_from is not None:
        clauses.append("s.sold_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("s.sold_on <= ?")
        params.append(parse_date(date_to, "to"))
    sql = (
        "SELECT s.*, COALESCE(SUM(l.quantity), 0) AS units"
        " FROM retail_sales s LEFT JOIN retail_sale_lines l ON l.sale_id = s.id"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY s.id ORDER BY s.sold_on DESC, s.id DESC LIMIT ?"
    params.append(limit)
    rows = store.all(sql, tuple(params))
    for row in rows:
        row["total"] = format_money(int(row["total_cents"]))
        row["margin"] = format_money(int(row["margin_cents"]))
    return rows


def refund_sale(
    store: Store,
    actor: str,
    sale_id: int,
    *,
    reason: str,
    lines: list[tuple[str, int]] | None = None,
    on: str | None = None,
    method: str = "card",
) -> Row:
    """Refund a whole sale, or named lines; perishables never restock."""
    reason = validate_text(reason, "reason", max_len=300)
    method = validate_choice(method, METHODS, "method")
    refund_on = parse_date(on, "on") if on else today_iso()
    requested = _merge_lines(lines) if lines else None
    with store.mutate(actor) as conn:
        sale = sale_summary(store, sale_id)
        if sale["status"] == "refunded":
            raise ConflictError(
                f"sale {sale['receipt_number']} is already fully refunded",
                code="invalid_transition",
            )
        if refund_on < str(sale["sold_on"]):
            raise ValidationError(
                "refund date is before the sale date", code="invalid_window"
            )
        by_sku = {str(line["sku"]): line for line in sale["lines"]}
        if requested is None:
            requested = [
                (str(line["sku"]), int(line["remaining_quantity"]))
                for line in sale["lines"]
                if int(line["remaining_quantity"]) > 0
            ]
        units = 0
        restocked = 0
        refunded_gross_before = sum(
            int(line["refunded_quantity"]) * int(line["unit_price_cents"])
            for line in sale["lines"]
        )
        refunded_gross_now = 0
        for sku, quantity in requested:
            line = by_sku.get(sku)
            if line is None:
                raise ValidationError(
                    f"sale {sale['receipt_number']} has no line for {sku}",
                    code="line_not_found",
                )
            if quantity > int(line["remaining_quantity"]):
                raise ConflictError(
                    f"cannot refund {quantity} x {sku}: only"
                    f" {line['remaining_quantity']} of {line['quantity']}"
                    " remain unrefunded",
                    code="refund_exceeds_sale",
                )
            units += quantity
            refunded_gross_now += quantity * int(line["unit_price_cents"])
            conn.execute(
                "UPDATE retail_sale_lines SET refunded_quantity ="
                " refunded_quantity + ? WHERE id = ?",
                (quantity, line["id"]),
            )
            expired = bool(line["expires_on"]) and str(line["expires_on"]) < refund_on
            if not line["perishable"] and not expired:
                conn.execute(
                    "UPDATE products SET stock = stock + ?, updated_at = ?"
                    " WHERE sku = ?",
                    (quantity, now_iso(), sku),
                )
                restocked += quantity
        subtotal = int(sale["subtotal_cents"])
        total = int(sale["total_cents"])
        # Cumulative proportional refund so a full refund returns the
        # exact total even after discount rounding.
        cumulative = (
            round((refunded_gross_before + refunded_gross_now) * total / subtotal)
            if subtotal
            else 0
        )
        amount = cumulative - int(sale["refund_cents"])
        remaining_units = int(sale["units"]) - int(sale["refunded_units"]) - units
        status = "refunded" if remaining_units == 0 else "partially-refunded"
        conn.execute(
            "UPDATE retail_sales SET refund_cents = refund_cents + ?,"
            " status = ?, updated_at = ? WHERE id = ?",
            (amount, status, now_iso(), sale_id),
        )
        conn.execute(
            "INSERT INTO retail_refunds (sale_id, refunded_on, amount_cents,"
            " units, restocked_units, reason, method, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sale_id, refund_on, amount, units, restocked, reason, method, now_iso()),
        )
        store.audit(
            conn,
            actor,
            "refund",
            "retail_sale",
            str(sale["receipt_number"]),
            f"{units} units {format_money(amount)}"
            f" ({restocked} restocked): {reason}",
        )
        record_payment(
            store,
            conn,
            kind="retail",
            amount_cents=-amount,
            reference=str(sale["receipt_number"]),
            on=refund_on,
            method=method,
            actor=actor,
        )
    result = sale_summary(store, sale_id)
    result["refund_amount_cents"] = amount
    result["refund_amount"] = format_money(amount)
    result["restocked_units"] = restocked
    return result


# -- reports ----------------------------------------------------------------


def low_stock(store: Store) -> list[Row]:
    rows = store.all(
        "SELECT * FROM products WHERE active = 1 AND stock <= reorder_level"
        " ORDER BY (stock - reorder_level), sku"
    )
    return [_enrich_product(row) for row in rows]


def expiring_products(store: Store, *, days: int = 14, as_of: str | None = None) -> Row:
    days = validate_int(days, "days", minimum=0, maximum=365)
    day = parse_date(as_of, "as_of") if as_of else today_iso()
    horizon = (date.fromisoformat(day) + timedelta(days=days)).isoformat()
    expiring = [
        _enrich_product(row, day)
        for row in store.all(
            "SELECT * FROM products WHERE active = 1 AND stock > 0"
            " AND expires_on IS NOT NULL AND expires_on >= ?"
            " AND expires_on <= ? ORDER BY expires_on, sku",
            (day, horizon),
        )
    ]
    expired = [
        _enrich_product(row, day)
        for row in store.all(
            "SELECT * FROM products WHERE stock > 0"
            " AND expires_on IS NOT NULL AND expires_on < ?"
            " ORDER BY expires_on, sku",
            (day,),
        )
    ]
    return {
        "as_of": day,
        "days": days,
        "expiring": expiring,
        "expired": expired,
        "expiring_stock_value_cents": sum(
            int(r["stock_value_cents"]) for r in expiring
        ),
        "expired_stock_value_cents": sum(int(r["stock_value_cents"]) for r in expired),
        "expired_stock_value": format_money(
            sum(int(r["stock_value_cents"]) for r in expired)
        ),
    }


def _net_line_figures(sale: Row, line: Row) -> tuple[int, int, int]:
    """Net (units, revenue, cogs) for a line after discount and refunds."""
    net_units = int(line["quantity"]) - int(line["refunded_quantity"])
    gross_net = net_units * int(line["unit_price_cents"])
    subtotal = int(sale["subtotal_cents"])
    revenue = round(gross_net * int(sale["total_cents"]) / subtotal) if subtotal else 0
    cogs = net_units * int(line["unit_cost_cents"])
    return net_units, revenue, cogs


def sales_report(
    store: Store,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> Row:
    """Net-of-refund revenue, COGS and margin by day, category, product."""
    clauses: list[str] = []
    params: list[str] = []
    if date_from is not None:
        clauses.append("s.sold_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("s.sold_on <= ?")
        params.append(parse_date(date_to, "to"))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = store.all(
        "SELECT s.sold_on, s.subtotal_cents, s.total_cents, l.sku,"  # noqa: S608
        " l.category, l.quantity, l.refunded_quantity,"
        " l.unit_price_cents, l.unit_cost_cents, p.name"
        " FROM retail_sales s JOIN retail_sale_lines l ON l.sale_id = s.id"
        f" JOIN products p ON p.sku = l.sku{where}"
        " ORDER BY s.sold_on, l.sku",
        tuple(params),
    )
    buckets: dict[str, dict[str, Row]] = {"by_day": {}, "by_category": {}}
    by_product: dict[str, Row] = {}
    totals = {"units": 0, "revenue_cents": 0, "cogs_cents": 0}

    def bump(bucket: dict[str, Row], key: str, units: int, rev: int, cogs: int) -> None:
        entry = bucket.setdefault(
            key, {"key": key, "units": 0, "revenue_cents": 0, "cogs_cents": 0}
        )
        entry["units"] = int(entry["units"]) + units
        entry["revenue_cents"] = int(entry["revenue_cents"]) + rev
        entry["cogs_cents"] = int(entry["cogs_cents"]) + cogs

    for row in rows:
        units, revenue, cogs = _net_line_figures(row, row)
        bump(buckets["by_day"], str(row["sold_on"]), units, revenue, cogs)
        bump(buckets["by_category"], str(row["category"]), units, revenue, cogs)
        entry = by_product.setdefault(
            str(row["sku"]),
            {
                "sku": row["sku"],
                "name": row["name"],
                "category": row["category"],
                "units": 0,
                "revenue_cents": 0,
                "cogs_cents": 0,
            },
        )
        entry["units"] = int(entry["units"]) + units
        entry["revenue_cents"] = int(entry["revenue_cents"]) + revenue
        entry["cogs_cents"] = int(entry["cogs_cents"]) + cogs
        totals["units"] += units
        totals["revenue_cents"] += revenue
        totals["cogs_cents"] += cogs

    def finish(entries: list[Row]) -> list[Row]:
        for entry in entries:
            entry["margin_cents"] = int(entry["revenue_cents"]) - int(
                entry["cogs_cents"]
            )
            entry["margin_percent"] = percent(
                float(entry["margin_cents"]), float(entry["revenue_cents"])
            )
            entry["revenue"] = format_money(int(entry["revenue_cents"]))
            entry["margin"] = format_money(int(entry["margin_cents"]))
        return entries

    products = finish(
        sorted(
            by_product.values(),
            key=lambda e: (-int(e["units"]), -int(e["revenue_cents"]), str(e["sku"])),
        )
    )
    refunds = (
        store.one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total, COUNT(*) AS n"  # noqa: S608
            " FROM retail_refunds"
            + (
                " WHERE refunded_on >= ? AND refunded_on <= ?"
                if date_from and date_to
                else ""
            ),
            (date_from, date_to) if date_from and date_to else (),
        )
        or {"total": 0, "n": 0}
    )
    margin = totals["revenue_cents"] - totals["cogs_cents"]
    return {
        "from": date_from,
        "to": date_to,
        "units": totals["units"],
        "revenue_cents": totals["revenue_cents"],
        "revenue": format_money(totals["revenue_cents"]),
        "cogs_cents": totals["cogs_cents"],
        "margin_cents": margin,
        "margin": format_money(margin),
        "margin_percent": percent(float(margin), float(totals["revenue_cents"])),
        "by_day": finish([buckets["by_day"][k] for k in sorted(buckets["by_day"])]),
        "by_category": finish(
            [buckets["by_category"][k] for k in sorted(buckets["by_category"])]
        ),
        "by_product": products,
        "best_sellers": products[:10],
        "refunds_cents": int(refunds["total"] or 0),
        "refund_count": int(refunds["n"] or 0),
        "low_stock_count": len(low_stock(store)),
    }


def waste_report(
    store: Store,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> Row:
    """Shrinkage and waste from stock adjustments, valued at unit cost."""
    clauses = ["kind IN ('shrinkage', 'waste')"]
    params: list[str] = []
    if date_from is not None:
        clauses.append("adjusted_on >= ?")
        params.append(parse_date(date_from, "from"))
    if date_to is not None:
        clauses.append("adjusted_on <= ?")
        params.append(parse_date(date_to, "to"))
    where = " WHERE " + " AND ".join(clauses)
    by_kind = store.all(
        "SELECT kind, COUNT(*) AS entries, SUM(-delta) AS units,"  # noqa: S608
        " SUM(-delta * unit_cost_cents) AS value_cents"
        f" FROM stock_adjustments{where} GROUP BY kind ORDER BY kind",
        tuple(params),
    )
    by_product = store.all(
        "SELECT a.sku, p.name, SUM(-a.delta) AS units,"  # noqa: S608
        " SUM(-a.delta * a.unit_cost_cents) AS value_cents"
        " FROM stock_adjustments a JOIN products p ON p.sku = a.sku"
        f"{where.replace('kind', 'a.kind').replace('adjusted_on', 'a.adjusted_on')}"
        " GROUP BY a.sku ORDER BY value_cents DESC, a.sku",
        tuple(params),
    )
    for row in by_kind + by_product:
        row["value"] = format_money(int(row["value_cents"] or 0))
    return {
        "from": date_from,
        "to": date_to,
        "by_kind": by_kind,
        "by_product": by_product,
        "units": sum(int(r["units"] or 0) for r in by_kind),
        "value_cents": sum(int(r["value_cents"] or 0) for r in by_kind),
        "value": format_money(sum(int(r["value_cents"] or 0) for r in by_kind)),
    }
