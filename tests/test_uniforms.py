"""Uniforms and PPE: wash life, hold limits, charges, waivers."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import keepers, uniforms
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_kit(store: Store) -> None:
    keepers.create_keeper(
        store, ACTOR, code="ANA", name="Ana Keeper", hired_on="2024-01-01"
    )
    uniforms.create_type(
        store,
        ACTOR,
        code="POLO",
        name="Keeper polo",
        category="uniform",
        replacement_charge="40.00",
        max_washes=10,
        laundry_cycle_days=7,
        min_stock_per_size=1,
    )
    for code in ("POLO-1", "POLO-2", "POLO-3"):
        uniforms.add_garment(store, ACTOR, code=code, type_code="POLO", size="M")


def test_issue_return_laundry_cycle() -> None:
    store = make_store()
    seed_kit(store)
    issue = uniforms.issue_garment(
        store,
        ACTOR,
        garment_code="POLO-1",
        keeper_code="ANA",
        issued_on="2023-01-05",
        loan_days=30,
    )
    assert issue["due_back_on"] == "2023-02-04"
    garment = uniforms.get_garment(store, "POLO-1")
    assert garment["status"] == "issued"
    assert garment["open_issue"]["keeper_code"] == "ANA"
    with pytest.raises(ConflictError) as exc:
        uniforms.issue_garment(store, ACTOR, garment_code="POLO-1", keeper_code="ANA")
    assert exc.value.code == "garment_not_in_stock"
    returned = uniforms.return_garment(
        store, ACTOR, int(issue["id"]), returned_on="2023-01-20"
    )
    assert returned["charge_cents"] == 0
    assert uniforms.get_garment(store, "POLO-1")["status"] == "laundry"
    laundered = uniforms.launder(store, ACTOR, "POLO-1", laundered_on="2023-01-22")
    assert laundered["status"] == "in-stock"
    assert laundered["wash_count"] == 1
    assert laundered["washes_remaining"] == 9


def test_wash_limit_retires_garment() -> None:
    store = make_store()
    seed_kit(store)
    for cycle in range(10):
        issue = uniforms.issue_garment(
            store,
            ACTOR,
            garment_code="POLO-1",
            keeper_code="ANA",
            issued_on="2023-01-05",
        )
        uniforms.return_garment(
            store, ACTOR, int(issue["id"]), returned_on="2023-01-06"
        )
        garment = uniforms.launder(store, ACTOR, "POLO-1")
        if cycle < 9:
            assert garment["status"] == "in-stock"
    assert garment["status"] == "retired"
    assert garment["wash_count"] == 10
    with pytest.raises(ConflictError) as exc:
        uniforms.issue_garment(store, ACTOR, garment_code="POLO-1", keeper_code="ANA")
    assert exc.value.code == "garment_not_in_stock"


def test_damage_and_lost_charges_and_waiver() -> None:
    store = make_store()
    seed_kit(store)
    assert uniforms.damage_charge_cents(4000, 0, 10, "lost") == 4000
    assert uniforms.damage_charge_cents(4000, 5, 10, "damaged") == 2000
    assert uniforms.damage_charge_cents(4000, 5, 10, "good") == 0
    issue = uniforms.issue_garment(
        store,
        ACTOR,
        garment_code="POLO-1",
        keeper_code="ANA",
        issued_on="2023-01-05",
    )
    returned = uniforms.return_garment(
        store,
        ACTOR,
        int(issue["id"]),
        condition="lost",
        returned_on="2023-01-20",
    )
    assert returned["status"] == "charged"
    assert returned["charge_cents"] == 4000
    assert uniforms.get_garment(store, "POLO-1")["status"] == "lost"
    with pytest.raises(ValidationError) as exc:
        uniforms.waive_charge(
            store, ACTOR, int(issue["id"]), waived_by=ACTOR, reason="goodwill"
        )
    assert exc.value.code == "same_person"
    waived = uniforms.waive_charge(
        store,
        ACTOR,
        int(issue["id"]),
        waived_by="manager-mo",
        reason="first loss, goodwill",
    )
    assert waived["status"] == "waived"


def test_hold_limit_and_keeper_status() -> None:
    store = make_store()
    seed_kit(store)
    uniforms.create_type(
        store,
        ACTOR,
        code="BOOTS",
        name="Safety boots",
        category="footwear",
        replacement_charge="90.00",
    )
    for code in ("BOOT-1", "BOOT-2", "BOOT-3"):
        uniforms.add_garment(store, ACTOR, code=code, type_code="BOOTS", size="L")
    uniforms.issue_garment(store, ACTOR, garment_code="BOOT-1", keeper_code="ANA")
    uniforms.issue_garment(store, ACTOR, garment_code="BOOT-2", keeper_code="ANA")
    with pytest.raises(ConflictError) as exc:
        uniforms.issue_garment(store, ACTOR, garment_code="BOOT-3", keeper_code="ANA")
    assert exc.value.code == "hold_limit"


def test_due_and_report() -> None:
    store = make_store()
    seed_kit(store)
    issue = uniforms.issue_garment(
        store,
        ACTOR,
        garment_code="POLO-1",
        keeper_code="ANA",
        issued_on="2023-01-01",
        loan_days=10,
    )
    uniforms.issue_garment(
        store,
        ACTOR,
        garment_code="POLO-2",
        keeper_code="ANA",
        issued_on="2023-01-01",
        loan_days=10,
    )
    returned = uniforms.return_garment(
        store, ACTOR, int(issue["id"]), returned_on="2023-01-02"
    )
    assert returned["status"] == "returned"
    due = uniforms.uniform_due(store, as_of="2023-01-20")
    assert len(due["overdue_issues"]) == 1
    assert due["overdue_issues"][0]["days_overdue"] == 9
    assert len(due["laundry_overdue"]) == 1
    # POLO-3 alone in stock meets the minimum of one; nothing low.
    assert due["low_stock"] == []
    report = uniforms.uniform_report(store, as_of="2023-01-20")
    assert report["garments"] == 3
    assert report["issues_out"] == 1
    assert report["issues_overdue"] == 1
    assert domain_violations(store) == []
