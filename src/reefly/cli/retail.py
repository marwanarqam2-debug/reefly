"""Retail product and sale commands."""

from __future__ import annotations

import argparse

from reefly import (
    retail,
)
from reefly.cli._common import Result, SubParsers, _one, _rows, _sale
from reefly.store import Store


def register(sub: SubParsers) -> None:
    product = sub.add_parser("product", help="retail and cafe products")
    product_sub = product.add_subparsers(dest="action", required=True)
    create = product_sub.add_parser("create")
    create.add_argument("sku")
    create.add_argument("--name", required=True)
    create.add_argument("--category", default="retail")
    create.add_argument("--price", required=True)
    create.add_argument("--cost", default="0")
    create.add_argument("--stock", type=int, default=0)
    create.add_argument("--reorder-level", type=int, default=0)
    create.add_argument("--expires-on")
    create.add_argument(
        "--perishable", action=argparse.BooleanOptionalAction, default=None
    )
    create.add_argument("--notes", default="")
    listing = product_sub.add_parser("list")
    listing.add_argument("--category")
    listing.add_argument(
        "--active", action=argparse.BooleanOptionalAction, default=None
    )
    show = product_sub.add_parser("show")
    show.add_argument("sku")
    price = product_sub.add_parser("price")
    price.add_argument("sku")
    price.add_argument("--price")
    price.add_argument("--cost")
    restock = product_sub.add_parser("restock")
    restock.add_argument("sku")
    restock.add_argument("--quantity", type=int, required=True)
    restock.add_argument("--reason", required=True)
    restock.add_argument("--on")
    restock.add_argument("--expires-on")
    adjust = product_sub.add_parser("adjust")
    adjust.add_argument("sku")
    adjust.add_argument("--delta", type=int, required=True)
    adjust.add_argument("--kind", default="correction")
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--on")
    deactivate = product_sub.add_parser("deactivate")
    deactivate.add_argument("sku")
    deactivate.add_argument("--reason", default="")
    activate = product_sub.add_parser("activate")
    activate.add_argument("sku")
    activate.add_argument("--reason", default="")
    adjustments = product_sub.add_parser("adjustments")
    adjustments.add_argument("--sku")
    adjustments.add_argument("--kind")
    adjustments.add_argument("--limit", type=int, default=100)

    sale = sub.add_parser("sale", help="retail and cafe sales")
    sale_sub = sale.add_subparsers(dest="action", required=True)
    create = sale_sub.add_parser("create")
    create.add_argument("--line", action="append", required=True, dest="lines")
    create.add_argument("--on")
    create.add_argument("--member")
    create.add_argument("--discount-percent", type=int)
    create.add_argument("--discount-reason", default="")
    create.add_argument("--method", default="card")
    create.add_argument("--notes", default="")
    listing = sale_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="date_from")
    listing.add_argument("--to", dest="date_to")
    listing.add_argument("--limit", type=int, default=100)
    show = sale_sub.add_parser("show")
    show.add_argument("sale_id", type=int)
    refund = sale_sub.add_parser("refund")
    refund.add_argument("sale_id", type=int)
    refund.add_argument("--line", action="append", dest="lines")
    refund.add_argument("--reason", required=True)
    refund.add_argument("--on")
    refund.add_argument("--method", default="card")

    retail_cmd = sub.add_parser("retail", help="retail and cafe reports")
    retail_sub = retail_cmd.add_subparsers(dest="action", required=True)
    report = retail_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    retail_sub.add_parser("low-stock")
    expiring = retail_sub.add_parser("expiring")
    expiring.add_argument("--days", type=int, default=14)
    expiring.add_argument("--as-of")
    waste = retail_sub.add_parser("waste")
    waste.add_argument("--from", dest="date_from")
    waste.add_argument("--to", dest="date_to")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
    if command == "product":
        if args.action == "create":
            return _one(
                retail.create_product(
                    store,
                    actor,
                    sku=args.sku,
                    name=args.name,
                    category=args.category,
                    price=args.price,
                    cost=args.cost,
                    stock=args.stock,
                    reorder_level=args.reorder_level,
                    expires_on=args.expires_on,
                    perishable=args.perishable,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                retail.list_products(store, category=args.category, active=args.active),
                [
                    ("sku", "SKU"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("price", "PRICE"),
                    ("stock", "STOCK"),
                    ("reorder_level", "REORDER"),
                    ("expires_on", "EXPIRES"),
                    ("active", "ACTIVE"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "show":
            return _one(retail.get_product(store, args.sku))
        if args.action == "price":
            return _one(
                retail.update_product_price(
                    store, actor, args.sku, price=args.price, cost=args.cost
                )
            )
        if args.action == "restock":
            return _one(
                retail.restock_product(
                    store,
                    actor,
                    args.sku,
                    quantity=args.quantity,
                    reason=args.reason,
                    on=args.on,
                    expires_on=args.expires_on,
                )
            )
        if args.action == "adjust":
            return _one(
                retail.adjust_stock(
                    store,
                    actor,
                    args.sku,
                    delta=args.delta,
                    kind=args.kind,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "deactivate":
            return _one(
                retail.set_product_active(
                    store, actor, args.sku, False, reason=args.reason
                )
            )
        if args.action == "activate":
            return _one(
                retail.set_product_active(
                    store, actor, args.sku, True, reason=args.reason
                )
            )
        if args.action == "adjustments":
            return _rows(
                retail.list_adjustments(
                    store, sku=args.sku, kind=args.kind, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("sku", "SKU"),
                    ("kind", "KIND"),
                    ("delta", "DELTA"),
                    ("stock_after", "STOCK_AFTER"),
                    ("value", "VALUE"),
                    ("adjusted_on", "ON"),
                    ("reason", "REASON"),
                ],
            )
    if command == "sale":
        if args.action == "create":
            return _sale(
                retail.create_sale(
                    store,
                    actor,
                    lines=retail.parse_sale_lines(args.lines),
                    sold_on=args.on,
                    member_code=args.member,
                    discount_percent=args.discount_percent,
                    discount_reason=args.discount_reason,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                retail.list_sales(
                    store,
                    status=args.status,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("receipt_number", "RECEIPT"),
                    ("sold_on", "SOLD_ON"),
                    ("units", "UNITS"),
                    ("total", "TOTAL"),
                    ("margin", "MARGIN"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _sale(retail.sale_summary(store, args.sale_id))
        if args.action == "refund":
            return _sale(
                retail.refund_sale(
                    store,
                    actor,
                    args.sale_id,
                    reason=args.reason,
                    lines=(retail.parse_sale_lines(args.lines) if args.lines else None),
                    on=args.on,
                    method=args.method,
                )
            )
    if command == "retail":
        if args.action == "report":
            return _one(
                retail.sales_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "low-stock":
            return _rows(
                retail.low_stock(store),
                [
                    ("sku", "SKU"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("stock", "STOCK"),
                    ("reorder_level", "REORDER"),
                ],
            )
        if args.action == "expiring":
            return _one(
                retail.expiring_products(store, days=args.days, as_of=args.as_of)
            )
        if args.action == "waste":
            return _one(
                retail.waste_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
    return None
