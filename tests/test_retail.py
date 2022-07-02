"""Retail and cafe: products, stock, sales, refunds, reports."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store

from reefly import retail, visitors
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def seed_product(store: Store, sku: str = "PLUSH", **overrides: object) -> dict:
    kwargs: dict = {
        "sku": sku,
        "name": "Clownfish plush",
        "category": "retail",
        "price": "20.00",
        "cost": "8.00",
        "stock": 10,
        "reorder_level": 2,
    }
    kwargs.update(overrides)
    return retail.create_product(store, ACTOR, **kwargs)


def seed_cafe(store: Store) -> dict:
    return seed_product(
        store,
        "SANDWICH",
        name="Tuna sandwich",
        category="cafe",
        price="9.50",
        cost="4.00",
        stock=6,
        reorder_level=2,
        expires_on="2026-07-10",
    )


def seed_member(store: Store, discount: int = 10) -> dict:
    visitors.create_plan(
        store,
        ACTOR,
        code="FAMILY",
        name="Family",
        price="120.00",
        ticket_discount_percent=discount,
    )
    return visitors.join_member(
        store,
        ACTOR,
        code="MEM-1",
        plan_code="FAMILY",
        name="Pat Member",
        joined_on="2026-01-01",
    )


# -- products and stock ---------------------------------------------------


def test_product_create_defaults_and_validation() -> None:
    store = make_store()
    product = seed_product(store)
    assert product["price_cents"] == 2000
    assert product["unit_margin_percent"] == 60.0
    assert product["perishable"] is False
    assert product["low_stock"] is False
    cafe = seed_cafe(store)
    assert cafe["perishable"] is True  # expiry implies perishable
    with pytest.raises(ConflictError):
        seed_product(store)
    with pytest.raises(ValidationError):
        seed_product(store, "BAD-1", category="gift")
    with pytest.raises(ValidationError):
        seed_product(store, "BAD-2", price="-1.00")
    with pytest.raises(NotFoundError):
        retail.get_product(store, "NOPE")
    assert [p["sku"] for p in retail.list_products(store, category="cafe")] == [
        "SANDWICH"
    ]


def test_price_update_restock_adjust_and_deactivate() -> None:
    store = make_store()
    seed_product(store)
    updated = retail.update_product_price(store, ACTOR, "PLUSH", price="22.50")
    assert updated["price_cents"] == 2250
    assert updated["cost_cents"] == 800
    with pytest.raises(ValidationError):
        retail.update_product_price(store, ACTOR, "PLUSH")
    restocked = retail.restock_product(
        store, ACTOR, "PLUSH", quantity=5, reason="delivery"
    )
    assert restocked["stock"] == 15
    adjusted = retail.adjust_stock(
        store, ACTOR, "PLUSH", delta=-3, kind="shrinkage", reason="count"
    )
    assert adjusted["stock"] == 12
    with pytest.raises(ConflictError):  # cannot go negative
        retail.adjust_stock(
            store, ACTOR, "PLUSH", delta=-99, kind="waste", reason="spoilage"
        )
    with pytest.raises(ValidationError):  # waste must reduce
        retail.adjust_stock(store, ACTOR, "PLUSH", delta=1, kind="waste", reason="x")
    with pytest.raises(ValidationError):
        retail.adjust_stock(store, ACTOR, "PLUSH", delta=0, reason="x")
    adjustments = retail.list_adjustments(store, sku="PLUSH")
    assert [a["kind"] for a in adjustments] == ["shrinkage", "restock"]
    inactive = retail.set_product_active(store, ACTOR, "PLUSH", False, reason="season")
    assert inactive["active"] is False
    with pytest.raises(ConflictError):
        retail.set_product_active(store, ACTOR, "PLUSH", False)
    assert retail.set_product_active(store, ACTOR, "PLUSH", True)["active"] is True


def test_restock_can_set_new_expiry() -> None:
    store = make_store()
    seed_cafe(store)
    updated = retail.restock_product(
        store,
        ACTOR,
        "SANDWICH",
        quantity=4,
        reason="morning delivery",
        expires_on="2026-07-12",
    )
    assert updated["stock"] == 10
    assert updated["expires_on"] == "2026-07-12"


# -- sales ------------------------------------------------------------------


def test_multi_line_sale_stock_totals_and_ledger() -> None:
    store = make_store()
    seed_product(store)
    seed_cafe(store)
    sale = retail.create_sale(
        store,
        ACTOR,
        lines=[("PLUSH", 2), ("SANDWICH", 1), ("PLUSH", 1)],
        sold_on="2026-07-09",
    )
    assert sale["receipt_number"] == "RET-000001"
    assert sale["subtotal_cents"] == 6950
    assert sale["total_cents"] == 6950
    assert sale["cost_cents"] == 2800
    assert sale["margin_cents"] == 4150
    assert sale["units"] == 4
    assert retail.get_product(store, "PLUSH")["stock"] == 7
    assert retail.get_product(store, "SANDWICH")["stock"] == 5
    payments = store.all("SELECT * FROM payments WHERE kind = 'retail'")
    assert len(payments) == 1
    assert payments[0]["amount_cents"] == 6950
    assert payments[0]["reference"] == "RET-000001"
    # Price changes never rewrite the frozen line.
    retail.update_product_price(store, ACTOR, "PLUSH", price="99.00")
    assert retail.sale_summary(store, sale["id"])["total_cents"] == 6950
    assert retail.get_sale_by_receipt(store, "ret-000001")["id"] == sale["id"]
    with pytest.raises(NotFoundError):
        retail.get_sale_by_receipt(store, "RET-999999")


def test_sale_refusals() -> None:
    store = make_store()
    seed_product(store, stock=2)
    seed_cafe(store)
    with pytest.raises(ConflictError):  # insufficient stock
        retail.create_sale(store, ACTOR, lines=[("PLUSH", 3)], sold_on="2026-07-09")
    with pytest.raises(ConflictError):  # expired on sale date
        retail.create_sale(store, ACTOR, lines=[("SANDWICH", 1)], sold_on="2026-07-11")
    retail.set_product_active(store, ACTOR, "PLUSH", False)
    with pytest.raises(ConflictError):  # deactivated cannot be sold
        retail.create_sale(store, ACTOR, lines=[("PLUSH", 1)], sold_on="2026-07-09")
    with pytest.raises(ValidationError):
        retail.create_sale(store, ACTOR, lines=[], sold_on="2026-07-09")
    with pytest.raises(ValidationError):
        retail.parse_sale_lines(["PLUSH"])
    with pytest.raises(ValidationError):
        retail.parse_sale_lines(["PLUSH:0"])
    assert retail.parse_sale_lines(["PLUSH:1", "PLUSH:2"]) == [("PLUSH", 3)]
    # Nothing was sold, so stock is untouched.
    assert retail.get_product(store, "SANDWICH")["stock"] == 6


def test_member_and_manual_discount_rules() -> None:
    store = make_store()
    seed_product(store)
    seed_member(store, discount=10)
    sale = retail.create_sale(
        store,
        ACTOR,
        lines=[("PLUSH", 2)],
        sold_on="2026-07-09",
        member_code="MEM-1",
    )
    assert sale["discount_percent"] == 10
    assert sale["discount_cents"] == 400
    assert sale["total_cents"] == 3600
    assert "MEM-1" in sale["discount_reason"]
    with pytest.raises(ValidationError):  # >20% manual needs a reason
        retail.create_sale(store, ACTOR, lines=[("PLUSH", 1)], discount_percent=30)
    manual = retail.create_sale(
        store,
        ACTOR,
        lines=[("PLUSH", 1)],
        discount_percent=30,
        discount_reason="damaged box",
    )
    assert manual["total_cents"] == 1400
    with pytest.raises(ValidationError):  # capped at 50
        retail.create_sale(
            store,
            ACTOR,
            lines=[("PLUSH", 1)],
            discount_percent=60,
            discount_reason="x",
        )
    with pytest.raises(ConflictError):  # member not live before joining
        retail.create_sale(
            store,
            ACTOR,
            lines=[("PLUSH", 1)],
            sold_on="2025-12-01",
            member_code="MEM-1",
        )


# -- refunds ------------------------------------------------------------------


def test_partial_and_full_refund_restock_rules() -> None:
    store = make_store()
    seed_product(store)
    seed_cafe(store)
    sale = retail.create_sale(
        store,
        ACTOR,
        lines=[("PLUSH", 2), ("SANDWICH", 2)],
        sold_on="2026-07-09",
    )
    assert retail.get_product(store, "PLUSH")["stock"] == 8
    partial = retail.refund_sale(
        store,
        ACTOR,
        sale["id"],
        reason="changed mind",
        lines=[("PLUSH", 1), ("SANDWICH", 1)],
        on="2026-07-09",
    )
    assert partial["status"] == "partially-refunded"
    assert partial["refund_amount_cents"] == 2000 + 950
    assert partial["restocked_units"] == 1  # only the plush goes back
    assert retail.get_product(store, "PLUSH")["stock"] == 9
    assert retail.get_product(store, "SANDWICH")["stock"] == 4
    with pytest.raises(ConflictError):  # more than remains
        retail.refund_sale(
            store,
            ACTOR,
            sale["id"],
            reason="again",
            lines=[("PLUSH", 2)],
            on="2026-07-09",
        )
    with pytest.raises(ValidationError):  # line not on the sale
        retail.refund_sale(
            store,
            ACTOR,
            sale["id"],
            reason="wrong",
            lines=[("MUG", 1)],
            on="2026-07-09",
        )
    full = retail.refund_sale(store, ACTOR, sale["id"], reason="rest", on="2026-07-09")
    assert full["status"] == "refunded"
    assert full["refund_cents"] == full["total_cents"]
    ledger = store.scalar(
        "SELECT SUM(amount_cents) FROM payments WHERE reference = ?",
        (sale["receipt_number"],),
    )
    assert ledger == 0
    with pytest.raises(ConflictError):
        retail.refund_sale(store, ACTOR, sale["id"], reason="twice")


def test_discounted_refund_returns_exact_total() -> None:
    store = make_store()
    seed_product(store, price="9.99", cost="3.00")
    sale = retail.create_sale(store, ACTOR, lines=[("PLUSH", 3)], discount_percent=10)
    first = retail.refund_sale(
        store, ACTOR, sale["id"], reason="one", lines=[("PLUSH", 1)]
    )
    rest = retail.refund_sale(store, ACTOR, sale["id"], reason="rest")
    assert (
        first["refund_amount_cents"] + rest["refund_amount_cents"]
        == (sale["total_cents"])
    )


def test_expired_nonperishable_refund_not_restocked() -> None:
    store = make_store()
    seed_product(
        store,
        "GUIDE",
        name="Guidebook",
        expires_on="2026-07-10",
        perishable=False,
        stock=5,
    )
    sale = retail.create_sale(store, ACTOR, lines=[("GUIDE", 2)], sold_on="2026-07-09")
    refund = retail.refund_sale(
        store, ACTOR, sale["id"], reason="late return", on="2026-07-15"
    )
    assert refund["restocked_units"] == 0
    assert retail.get_product(store, "GUIDE")["stock"] == 3


# -- reports ------------------------------------------------------------------


def test_reports_low_stock_expiring_sales_waste() -> None:
    store = make_store()
    seed_product(store, stock=3, reorder_level=3)
    seed_cafe(store)
    seed_product(
        store,
        "OLDCAKE",
        name="Old cake",
        category="cafe",
        price="5.00",
        cost="2.00",
        stock=4,
        expires_on="2026-07-01",
    )
    retail.adjust_stock(
        store,
        ACTOR,
        "SANDWICH",
        delta=-2,
        kind="waste",
        reason="unsold",
        on="2026-07-09",
    )
    assert [p["sku"] for p in retail.low_stock(store)] == ["PLUSH"]
    expiring = retail.expiring_products(store, days=7, as_of="2026-07-09")
    assert [p["sku"] for p in expiring["expiring"]] == ["SANDWICH"]
    assert [p["sku"] for p in expiring["expired"]] == ["OLDCAKE"]
    assert expiring["expired_stock_value_cents"] == 800

    retail.create_sale(
        store,
        ACTOR,
        lines=[("PLUSH", 2), ("SANDWICH", 1)],
        sold_on="2026-07-09",
    )
    sale2 = retail.create_sale(store, ACTOR, lines=[("PLUSH", 1)], sold_on="2026-07-10")
    retail.refund_sale(store, ACTOR, sale2["id"], reason="return", on="2026-07-10")
    report = retail.sales_report(store, date_from="2026-07-01", date_to="2026-07-31")
    assert report["units"] == 3
    assert report["revenue_cents"] == 4950
    assert report["cogs_cents"] == 2000
    assert report["margin_cents"] == 2950
    assert report["best_sellers"][0]["sku"] == "PLUSH"
    by_category = {r["key"]: r for r in report["by_category"]}
    assert by_category["cafe"]["revenue_cents"] == 950
    assert by_category["retail"]["units"] == 2
    assert report["refund_count"] == 1
    waste = retail.waste_report(store)
    assert waste["units"] == 2
    assert waste["value_cents"] == 800
    assert waste["by_kind"][0]["kind"] == "waste"
    sales = retail.list_sales(store, status="refunded")
    assert len(sales) == 1


def test_retail_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "r.db")

    def run(*argv: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *argv])

    assert (
        run(
            "product",
            "create",
            "PLUSH",
            "--name",
            "Plush",
            "--price",
            "20.00",
            "--cost",
            "8.00",
            "--stock",
            "5",
            "--reorder-level",
            "5",
        )
        == 0
    )
    assert run("product", "list") == 0
    assert run("product", "show", "PLUSH") == 0
    assert run("product", "price", "PLUSH", "--price", "21.00") == 0
    assert (
        run("product", "restock", "PLUSH", "--quantity", "5", "--reason", "delivery")
        == 0
    )
    assert (
        run(
            "product",
            "adjust",
            "PLUSH",
            "--delta",
            "-1",
            "--kind",
            "shrinkage",
            "--reason",
            "count",
        )
        == 0
    )
    assert run("product", "adjustments") == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "sale",
                "create",
                "--line",
                "PLUSH:2",
            ]
        )
        == 0
    )
    sale = json.loads(capsys.readouterr().out)
    assert sale["total_cents"] == 4200
    assert run("sale", "list") == 0
    assert run("sale", "show", str(sale["id"])) == 0
    assert (
        run(
            "sale",
            "refund",
            str(sale["id"]),
            "--line",
            "PLUSH:1",
            "--reason",
            "return",
        )
        == 0
    )
    assert run("retail", "report") == 0
    assert run("retail", "low-stock") == 0
    assert run("retail", "expiring", "--days", "7") == 0
    assert run("retail", "waste") == 0
    assert run("product", "deactivate", "PLUSH") == 0
    assert run("sale", "create", "--line", "PLUSH:1") == 2
    assert run("product", "activate", "PLUSH") == 0
    assert run("product", "show", "NOPE") == 1
