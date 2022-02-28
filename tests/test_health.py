"""Health checks, medication stock and treatment courses."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import health, specimens
from reefly.errors import ConflictError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=10,
    )
    health.create_medication(
        store,
        ACTOR,
        code="PRAZI",
        name="Praziquantel",
        unit="ml",
        stock_amount=5000,
        reorder_amount=500,
        expires_on="2027-06-01",
        withdrawal_days=14,
    )
    return store


def test_check_schedules_next_by_condition():
    store = seeded()
    row = health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="poor",
        checked_on="2026-01-01",
        weight_kg=0.6,
        findings="white spots",
    )
    assert row["next_due_on"] == "2026-01-08"
    row2 = health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="good",
        checked_on="2026-01-08",
        weight_kg=0.66,
    )
    assert row2["next_due_on"] == "2026-04-08"
    assert row2["weight_change_percent"] == 10.0
    with pytest.raises(ValidationError):
        health.record_check(
            store,
            ACTOR,
            "CLOWN-1",
            condition="good",
            checked_on="2026-01-01",
        )
    assert len(health.list_checks(store, "CLOWN-1")) == 2


def test_checks_due_includes_never_checked():
    store = seeded()
    due = health.checks_due(store, on="2026-01-01")
    assert due[0]["specimen_code"] == "CLOWN-1"
    assert due[0]["never_checked"] is True
    health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="excellent",
        checked_on="2026-01-01",
    )
    assert health.checks_due(store, on="2026-02-01") == []
    due = health.checks_due(store, on="2027-01-01")
    assert due[0]["days_overdue"] > 0


def test_dose_computation_bases():
    store = seeded()
    bath = health.compute_dose(
        store, basis="per-litre", dose_rate=0.01, tank_code="REEF-1"
    )
    assert bath["dose_amount"] == 1200.0  # 120,000L tank
    per_kg = health.compute_dose(
        store, basis="per-kg", dose_rate=10, specimen_code="CLOWN-1"
    )
    assert per_kg["mass_kg"] == 0.5  # species bioload fallback
    assert per_kg["dose_amount"] == 5.0
    health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="fair",
        weight_kg=0.8,
        checked_on="2026-01-01",
    )
    per_kg = health.compute_dose(
        store, basis="per-kg", dose_rate=10, specimen_code="CLOWN-1"
    )
    assert per_kg["dose_amount"] == 8.0  # weighed mass wins
    flat = health.compute_dose(store, basis="flat", dose_rate=2)
    assert flat["dose_amount"] == 2
    with pytest.raises(ValidationError):
        health.compute_dose(store, basis="per-litre", dose_rate=1)


def test_course_lifecycle_and_stock():
    store = seeded()
    course = health.prescribe(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        medication_code="PRAZI",
        dose_basis="per-litre",
        dose_rate=0.01,
        interval_days=7,
        total_doses=3,
        starts_on="2026-01-01",
        diagnosis="flukes",
    )
    assert course["dose_amount"] == 1200.0
    assert course["doses_remaining"] == 3
    due = health.doses_due(store, on="2026-01-03")
    assert due[0]["days_overdue"] == 2
    dose = health.administer(store, ACTOR, course["id"], given_on="2026-01-01")
    assert dose["next_due_on"] == "2026-01-08"
    assert dose["course_status"] == "active"
    health.administer(store, ACTOR, course["id"], given_on="2026-01-08")
    final = health.administer(store, ACTOR, course["id"], given_on="2026-01-15")
    assert final["course_status"] == "completed"
    assert final["withdrawal_until"] == "2026-01-29"
    med = health.get_medication(store, "PRAZI")
    assert med["stock_amount"] == 5000 - 3600
    with pytest.raises(ConflictError):
        health.administer(store, ACTOR, course["id"], given_on="2026-01-22")
    summary = health.specimen_health_summary(store, "CLOWN-1")
    assert summary["completed_courses"] == 1
    assert summary["active_courses"] == []


def test_prescribe_refuses_expired_and_short_stock():
    store = seeded()
    health.create_medication(
        store,
        ACTOR,
        code="OLDMED",
        name="Old",
        stock_amount=100,
        expires_on="2025-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        health.prescribe(
            store,
            ACTOR,
            specimen_code="CLOWN-1",
            medication_code="OLDMED",
            dose_basis="flat",
            dose_rate=1,
            starts_on="2026-01-01",
        )
    assert exc.value.code == "medication_expired"
    with pytest.raises(ConflictError) as exc:
        health.prescribe(
            store,
            ACTOR,
            specimen_code="CLOWN-1",
            medication_code="PRAZI",
            dose_basis="flat",
            dose_rate=2000,
            total_doses=3,
            starts_on="2026-01-01",
        )
    assert exc.value.code == "insufficient_stock"


def test_stop_course_requires_reason():
    store = seeded()
    course = health.prescribe(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        medication_code="PRAZI",
        dose_basis="flat",
        dose_rate=5,
        total_doses=5,
        starts_on="2026-01-01",
    )
    with pytest.raises(ValidationError):
        health.stop_course(store, ACTOR, course["id"], reason="")
    stopped = health.stop_course(store, ACTOR, course["id"], reason="adverse reaction")
    assert stopped["status"] == "stopped"
    assert health.list_courses(store, status="stopped")
    meds = health.list_medications(store)
    assert meds[0]["low_stock"] is False
    row = health.restock_medication(store, ACTOR, "PRAZI", amount=100)
    assert row["stock_amount"] == 5100
