"""Water care: changes, dosing calculations, salt stock."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import watercare
from reefly.errors import ConflictError, ValidationError
from reefly.store import Store


def seeded() -> Store:
    store = make_store()
    seed_tank(store)  # REEF-1, 120,000 L marine
    return store


def test_pure_calculations() -> None:
    assert watercare.diluted_value(40.0, 0.0, 0.25) == 30.0
    assert watercare.diluted_value(34.0, 35.0, 0.2) == pytest.approx(34.2)
    assert watercare.salt_kg_for(1000.0, 35.0) == 35.0
    # potency 0.1 dKH per ml per 100 L; 120,000 L tank, +1 dKH:
    assert watercare.dose_amount_for(
        volume_litres=120_000, current=7.0, target=8.0, potency=0.1
    ) == pytest.approx(12_000.0)


def test_calculate_water_change_preview() -> None:
    store = seeded()
    preview = watercare.calculate_water_change(
        store,
        "REEF-1",
        percent_change=20,
        source_salinity_ppt=35,
        source_temp_c=24,
        nitrate_mg_l=40,
        salinity_ppt=34,
        temperature_c=25,
    )
    assert preview["change_volume_litres"] == 24_000
    assert preview["salt_kg"] == 840.0
    assert preview["predicted_nitrate_mg_l"] == 32.0
    assert preview["predicted_salinity_ppt"] == pytest.approx(34.2)
    assert preview["warnings"] == []
    big = watercare.calculate_water_change(store, "REEF-1", percent_change=80)
    assert any("routine maximum" in w for w in big["warnings"])


def test_schedule_and_record_advances_due_date() -> None:
    store = seeded()
    watercare.restock_salt(store, ACTOR, kg=2000, reorder_kg=200)
    schedule = watercare.create_schedule(
        store,
        ACTOR,
        tank_code="REEF-1",
        percent_change=10,
        interval_days=7,
        first_due_on="2023-07-06",
        source_salinity_ppt=35,
        source_temp_c=25,
    )
    due = watercare.list_schedules(store, due_as_of="2023-07-08")
    assert due[0]["days_overdue"] == 2
    change = watercare.record_water_change(
        store,
        ACTOR,
        tank_code="REEF-1",
        schedule_id=schedule["id"],
        on="2023-07-08",
        nitrate_before_mg_l=30,
        salinity_before_ppt=34.5,
        salinity_after_ppt=34.55,
    )
    assert change["percent"] == 10
    assert change["volume_litres"] == 12_000
    assert change["salt_kg"] == 420.0
    assert change["predicted_nitrate_mg_l"] == 27.0
    assert watercare.salt_stock(store)["kg"] == 1580.0
    after = watercare.get_schedule(store, schedule["id"])
    assert after["last_done_on"] == "2023-07-08"
    assert after["next_due_on"] == "2023-07-15"
    assert watercare.list_schedules(store, due_as_of="2023-07-14") == []


def test_water_change_guards() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            percent_change=60,
        )
    assert exc.value.code == "percent_too_large"
    with pytest.raises(ValidationError):
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            percent_change=60,
            kind="emergency",
        )
    emergency = watercare.record_water_change(
        store,
        ACTOR,
        tank_code="REEF-1",
        percent_change=60,
        kind="emergency",
        reason="ammonia spike after pump failure",
        source_salinity_ppt=35,
        use_salt_stock=False,
    )
    assert emergency["kind"] == "emergency"
    with pytest.raises(ConflictError) as exc:
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            percent_change=10,
            salinity_before_ppt=35,
            salinity_after_ppt=31,
        )
    assert exc.value.code == "salinity_swing"
    with pytest.raises(ValidationError):
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            volume_litres=200_000,
        )
    with pytest.raises(ValidationError):
        watercare.record_water_change(store, ACTOR, tank_code="REEF-1")
    # Salt stock cannot be overdrawn.
    with pytest.raises(ConflictError) as exc:
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            percent_change=10,
            source_salinity_ppt=35,
        )
    assert exc.value.code == "insufficient_salt"
    by_volume = watercare.record_water_change(
        store,
        ACTOR,
        tank_code="REEF-1",
        volume_litres=6000,
    )
    assert by_volume["percent"] == pytest.approx(5.0)


def test_schedule_validation() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        watercare.create_schedule(
            store,
            ACTOR,
            tank_code="REEF-1",
            percent_change=75,
            interval_days=7,
        )
    schedule = watercare.create_schedule(
        store,
        ACTOR,
        tank_code="REEF-1",
        percent_change=10,
        interval_days=7,
    )
    watercare.set_schedule_active(store, ACTOR, schedule["id"], active=False)
    with pytest.raises(ConflictError):
        watercare.record_water_change(
            store,
            ACTOR,
            tank_code="REEF-1",
            schedule_id=schedule["id"],
        )


def alk_product(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "ALK-PLUS",
        "name": "Alkalinity buffer",
        "parameter": "alkalinity",
        "potency": 0.1,  # +0.1 dKH per ml per 100 L
        "stock_amount": 50_000,
        "reorder_level": 5_000,
    }
    kwargs.update(overrides)
    return watercare.create_product(store, ACTOR, **kwargs)


def test_calculate_dose_splits_fast_rises() -> None:
    store = seeded()
    alk_product(store)
    calc = watercare.calculate_dose(
        store,
        "REEF-1",
        "ALK-PLUS",
        current=6.5,
        target=8.5,
    )
    assert calc["rise"] == 2.0
    assert calc["days"] == 2  # max 1 dKH/day
    assert calc["total_amount"] == 24_000
    assert calc["amount_per_day"] == 12_000
    assert calc["stock_sufficient"] is True
    gentle = watercare.calculate_dose(
        store,
        "REEF-1",
        "ALK-PLUS",
        current=8.0,
        target=8.4,
    )
    assert gentle["days"] == 1
    with pytest.raises(ValidationError) as exc:
        watercare.calculate_dose(
            store,
            "REEF-1",
            "ALK-PLUS",
            current=9.0,
            target=8.0,
        )
    assert exc.value.code == "target_not_above_current"
    with pytest.raises(ValidationError):
        watercare.calculate_dose(
            store,
            "REEF-1",
            "ALK-PLUS",
            current=8.0,
            target=99.0,
        )


def test_dosing_plan_and_record() -> None:
    store = seeded()
    alk_product(store)
    with pytest.raises(ConflictError) as exc:
        watercare.create_plan(
            store,
            ACTOR,
            tank_code="REEF-1",
            product_code="ALK-PLUS",
            target_value=8.5,
            dose_amount=60_000,
            interval_days=1,
        )
    assert exc.value.code == "dose_too_fast"
    plan = watercare.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        product_code="ALK-PLUS",
        target_value=8.5,
        dose_amount=6000,
        interval_days=1,
        first_due_on="2023-07-01",
    )
    due = watercare.list_plans(store, due_as_of="2023-07-03")
    assert due[0]["days_overdue"] == 2
    dose = watercare.record_dose(
        store,
        ACTOR,
        plan_id=plan["id"],
        on="2023-07-03",
        value_before=8.0,
        measured_after=8.45,
    )
    assert dose["amount"] == 6000
    assert dose["expected_change"] == pytest.approx(0.5)
    assert dose["predicted_value"] == pytest.approx(8.5)
    assert dose["prediction_error"] == pytest.approx(-0.05)
    assert watercare.get_product(store, "ALK-PLUS")["stock_amount"] == 44_000
    after = watercare.get_plan(store, plan["id"])
    assert after["next_due_on"] == "2023-07-04"


def test_dose_guards() -> None:
    store = seeded()
    alk_product(store, stock_amount=100, expires_on="2023-01-01")
    with pytest.raises(ConflictError) as exc:
        watercare.record_dose(
            store,
            ACTOR,
            tank_code="REEF-1",
            product_code="ALK-PLUS",
            amount=50,
            on="2023-07-01",
        )
    assert exc.value.code == "product_expired"
    watercare.restock_product(
        store,
        ACTOR,
        "ALK-PLUS",
        amount=1000,
        expires_on="2024-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        watercare.record_dose(
            store,
            ACTOR,
            tank_code="REEF-1",
            product_code="ALK-PLUS",
            amount=5000,
            on="2023-07-01",
        )
    assert exc.value.code == "insufficient_stock"
    watercare.set_product_active(store, ACTOR, "ALK-PLUS", active=False)
    with pytest.raises(ConflictError) as exc:
        watercare.record_dose(
            store,
            ACTOR,
            tank_code="REEF-1",
            product_code="ALK-PLUS",
            amount=10,
            on="2023-07-01",
        )
    assert exc.value.code == "product_inactive"
    with pytest.raises(ValidationError):
        watercare.record_dose(store, ACTOR, tank_code="REEF-1")


def test_freshwater_reef_chemistry_rejected() -> None:
    store = seeded()
    seed_tank(
        store,
        "RIVER-1",
        name="River tank",
        salinity_class="fresh",
        temp_min_c=20,
        temp_max_c=28,
    )
    alk_product(store)
    with pytest.raises(ConflictError) as exc:
        watercare.create_plan(
            store,
            ACTOR,
            tank_code="RIVER-1",
            product_code="ALK-PLUS",
            target_value=8.5,
            dose_amount=100,
        )
    assert exc.value.code == "salinity_class_mismatch"


def test_watercare_report() -> None:
    store = seeded()
    watercare.restock_salt(store, ACTOR, kg=5000, reorder_kg=100)
    alk_product(store)
    schedule = watercare.create_schedule(
        store,
        ACTOR,
        tank_code="REEF-1",
        percent_change=10,
        interval_days=7,
        first_due_on="2023-07-06",
        source_salinity_ppt=35,
    )
    watercare.record_water_change(
        store,
        ACTOR,
        tank_code="REEF-1",
        schedule_id=schedule["id"],
        on="2023-07-06",
    )
    watercare.record_water_change(
        store,
        ACTOR,
        tank_code="REEF-1",
        percent_change=25,
        kind="chemistry",
        reason="nitrate reduction",
        on="2023-07-20",
        source_salinity_ppt=35,
    )
    watercare.record_dose(
        store,
        ACTOR,
        tank_code="REEF-1",
        product_code="ALK-PLUS",
        amount=6000,
        on="2023-07-07",
        value_before=8.0,
        measured_after=8.5,
    )
    report = watercare.watercare_report(
        store,
        date_from="2023-07-01",
        date_to="2023-07-31",
        as_of="2023-07-31",
    )
    assert report["water_changes_in_window"] == 2
    assert report["water_changed_litres"] == 12_000 + 30_000
    assert report["per_tank"][0]["turnover_percent"] == 35.0
    assert report["dosing_by_product"][0]["total_amount"] == 6000
    assert report["mean_prediction_error"] == 0.0
    assert report["salt_low"] is False
    assert report["schedules_overdue"] == 1  # due 07-13, not done since
    with pytest.raises(ValidationError):
        watercare.watercare_report(
            store,
            date_from="2023-08-01",
            date_to="2023-07-01",
        )
