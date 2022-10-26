"""Effluent and waste: permits, exceedances, discharge and manifests."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import effluent
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_point(store, code="SEWER-1", **overrides):
    kwargs = {
        "code": code,
        "name": "Main sewer outfall",
        "permit_ref": "PERMIT-2026-114",
        "max_daily_litres": 50_000,
        "bod_max_mg_l": 300,
        "tss_max_mg_l": 400,
        "ammonia_max_mg_l": 50,
        "chlorine_max_mg_l": 1.0,
        "temp_max_c": 35,
    }
    kwargs.update(overrides)
    return effluent.create_point(store, ACTOR, **kwargs)


def test_load_and_severity_math():
    assert effluent.load_kg(10_000, 300) == 3.0
    assert effluent.exceedance_severity(700, 300) == "critical"
    assert effluent.exceedance_severity(350, 300) == "warning"
    rows = [
        {"kind": "recycling", "weight_kg": 60},
        {"kind": "general", "weight_kg": 40},
    ]
    assert effluent.diversion_rate(rows) == 60.0
    assert effluent.diversion_rate([]) == 0.0


def test_create_point_and_validation():
    store = make_store()
    point = seed_point(store)
    assert point["open_exceedances"] == 0
    with pytest.raises(ConflictError):
        seed_point(store)
    with pytest.raises(ValidationError):
        effluent.create_point(store, ACTOR, code="P2", name="x", ph_min=9, ph_max=6)
    with pytest.raises(ValidationError):
        effluent.create_point(store, ACTOR, code="P3", name="x", kind="river")
    with pytest.raises(NotFoundError):
        effluent.get_point(store, "NOPE")


def test_test_passes_within_limits():
    store = make_store()
    seed_point(store)
    row = effluent.record_test(
        store,
        ACTOR,
        "SEWER-1",
        ph=7.4,
        bod_mg_l=180,
        ammonia_mg_l=12,
        chlorine_mg_l=0.2,
        tested_on="2026-06-01",
    )
    assert row["passed"] == 1
    assert row["exceedances"] == []


def test_test_exceedances_scored():
    store = make_store()
    seed_point(store)
    row = effluent.record_test(
        store,
        ACTOR,
        "SEWER-1",
        ph=4.5,
        bod_mg_l=700,
        chlorine_mg_l=1.4,
        temperature_c=40,
        tested_on="2026-06-01",
    )
    assert row["passed"] == 0
    found = {e["parameter"]: e for e in row["exceedances"]}
    assert found["ph"]["severity"] == "critical"
    assert found["bod"]["severity"] == "critical"
    assert found["chlorine"]["severity"] == "warning"
    assert found["temperature"]["severity"] == "warning"
    assert effluent.get_point(store, "SEWER-1")["open_exceedances"] == 4


def test_test_validation_and_closed_point():
    store = make_store()
    seed_point(store)
    with pytest.raises(ValidationError):
        effluent.record_test(store, ACTOR, "SEWER-1", tested_on="2026-06-01")
    with pytest.raises(ValidationError):
        effluent.record_test(store, ACTOR, "SEWER-1", ph=15)
    effluent.set_point_status(store, ACTOR, "SEWER-1", "closed")
    with pytest.raises(ConflictError):
        effluent.record_test(store, ACTOR, "SEWER-1", ph=7.0)
    with pytest.raises(ConflictError):
        effluent.record_discharge(store, ACTOR, "SEWER-1", volume_litres=100)


def test_exceedance_lifecycle_blocks_closing():
    store = make_store()
    seed_point(store)
    row = effluent.record_test(
        store, ACTOR, "SEWER-1", bod_mg_l=500, tested_on="2026-06-01"
    )
    exc_id = row["exceedances"][0]["id"]
    with pytest.raises(ConflictError):
        effluent.set_point_status(store, ACTOR, "SEWER-1", "closed")
    acked = effluent.acknowledge_exceedance(store, ACTOR, exc_id)
    assert acked["status"] == "acknowledged"
    with pytest.raises(ConflictError):
        effluent.acknowledge_exceedance(store, ACTOR, exc_id)
    resolved = effluent.resolve_exceedance(
        store, ACTOR, exc_id, resolution="grease trap cleaned, retest passed"
    )
    assert resolved["status"] == "resolved"
    with pytest.raises(ConflictError):
        effluent.resolve_exceedance(store, ACTOR, exc_id, resolution="again")
    with pytest.raises(NotFoundError):
        effluent.acknowledge_exceedance(store, ACTOR, 9999)
    closed = effluent.set_point_status(store, ACTOR, "SEWER-1", "closed")
    assert closed["status"] == "closed"


def test_discharge_day_cap_and_tank_guard():
    store = make_store()
    seed_tank(store)
    seed_point(store)
    first = effluent.record_discharge(
        store,
        ACTOR,
        "SEWER-1",
        volume_litres=30_000,
        tank_code="REEF-1",
        discharged_on="2026-06-01",
    )
    assert first["over_daily_cap"] is False
    second = effluent.record_discharge(
        store,
        ACTOR,
        "SEWER-1",
        volume_litres=25_000,
        kind="backwash",
        discharged_on="2026-06-01",
    )
    assert second["day_total_litres"] == 55_000
    assert second["over_daily_cap"] is True
    with pytest.raises(ValidationError):
        effluent.record_discharge(
            store, ACTOR, "SEWER-1", volume_litres=200_000, tank_code="REEF-1"
        )
    with pytest.raises(ValidationError):
        effluent.record_discharge(store, ACTOR, "SEWER-1", volume_litres=0)


def test_suspended_point_refuses_discharge():
    store = make_store()
    seed_point(store)
    effluent.set_point_status(
        store, ACTOR, "SEWER-1", "suspended", reason="permit review"
    )
    with pytest.raises(ConflictError):
        effluent.record_discharge(store, ACTOR, "SEWER-1", volume_litres=100)
    # Tests still record while suspended: monitoring continues.
    row = effluent.record_test(store, ACTOR, "SEWER-1", ph=7.2, tested_on="2026-06-01")
    assert row["passed"] == 1


def test_compliance_check():
    store = make_store()
    seed_point(store)
    effluent.record_discharge(
        store, ACTOR, "SEWER-1", volume_litres=60_000, discharged_on="2026-06-01"
    )
    effluent.record_discharge(
        store,
        ACTOR,
        "SEWER-1",
        volume_litres=10_000,
        kind="backwash",
        discharged_on="2026-06-02",
    )
    effluent.record_test(store, ACTOR, "SEWER-1", ph=7.4, tested_on="2026-06-01")
    effluent.record_test(store, ACTOR, "SEWER-1", bod_mg_l=900, tested_on="2026-06-02")
    check = effluent.compliance_check(
        store, "SEWER-1", date_from="2026-06-01", date_to="2026-06-30"
    )
    assert check["total_litres"] == 70_000
    assert [d["day"] for d in check["over_cap_days"]] == ["2026-06-01"]
    assert check["tests"] == 2
    assert check["test_pass_percent"] == 50.0
    assert check["compliant"] is False
    with pytest.raises(ValidationError):
        effluent.compliance_check(
            store, "SEWER-1", date_from="2026-07-01", date_to="2026-06-01"
        )


def test_waste_batch_lifecycle_and_manifest_rule():
    store = make_store()
    seed_tank(store)
    batch = effluent.create_batch(
        store,
        ACTOR,
        code="HAZ-1",
        kind="hazardous",
        weight_kg=42.5,
        exhibit_code="REEF",
        generated_on="2026-06-01",
    )
    assert batch["status"] == "stored"
    effluent.advance_batch(store, ACTOR, "HAZ-1", on="2026-06-03")
    with pytest.raises(ValidationError):
        effluent.advance_batch(
            store, ACTOR, "HAZ-1", on="2026-06-04", contractor="SafeWaste Ltd"
        )
    collected = effluent.advance_batch(
        store,
        ACTOR,
        "HAZ-1",
        on="2026-06-04",
        contractor="SafeWaste Ltd",
        manifest_ref="MAN-8841",
        cost="320.00",
    )
    assert collected["status"] == "collected"
    assert collected["cost_cents"] == 32000
    disposed = effluent.advance_batch(store, ACTOR, "HAZ-1", on="2026-06-10")
    assert disposed["status"] == "disposed"
    with pytest.raises(ConflictError):
        effluent.advance_batch(store, ACTOR, "HAZ-1", on="2026-06-11")


def test_batch_requires_contractor_and_valid_dates():
    store = make_store()
    effluent.create_batch(
        store,
        ACTOR,
        code="GEN-1",
        kind="general",
        weight_kg=100,
        generated_on="2026-06-05",
    )
    with pytest.raises(ValidationError):
        effluent.advance_batch(store, ACTOR, "GEN-1", on="2026-06-01")
    effluent.advance_batch(store, ACTOR, "GEN-1", on="2026-06-06")
    with pytest.raises(ValidationError):
        effluent.advance_batch(store, ACTOR, "GEN-1", on="2026-06-07")
    with pytest.raises(ConflictError):
        effluent.create_batch(store, ACTOR, code="GEN-1", kind="general", weight_kg=1)
    with pytest.raises(ValidationError):
        effluent.create_batch(store, ACTOR, code="GEN-2", kind="general", weight_kg=0)


def test_stored_too_long():
    store = make_store()
    effluent.create_batch(
        store,
        ACTOR,
        code="OLD-1",
        kind="electronic",
        weight_kg=15,
        generated_on="2026-04-01",
    )
    effluent.create_batch(
        store,
        ACTOR,
        code="NEW-1",
        kind="general",
        weight_kg=15,
        generated_on="2026-05-30",
    )
    overdue = effluent.stored_too_long(store, as_of="2026-06-01", max_days=30)
    assert [r["code"] for r in overdue] == ["OLD-1"]
    assert overdue[0]["age_days"] == 61


def test_effluent_report():
    store = make_store()
    seed_point(store)
    effluent.record_discharge(
        store, ACTOR, "SEWER-1", volume_litres=60_000, discharged_on="2026-06-01"
    )
    for code, kind, kg in (
        ("REC-1", "recycling", 300),
        ("GEN-1", "general", 100),
        ("ORG-1", "organic", 100),
    ):
        effluent.create_batch(
            store,
            ACTOR,
            code=code,
            kind=kind,
            weight_kg=kg,
            generated_on="2026-06-01",
            contractor="City Waste",
        )
        effluent.advance_batch(store, ACTOR, code, on="2026-06-02")
        effluent.advance_batch(store, ACTOR, code, on="2026-06-03", cost="50.00")
    effluent.create_batch(
        store,
        ACTOR,
        code="OLD-1",
        kind="hazardous",
        weight_kg=10,
        generated_on="2026-04-01",
    )
    report = effluent.effluent_report(store, as_of="2026-06-10", days=30)
    assert report["total_discharge_litres"] == 60_000
    assert report["non_compliant_points"] == ["SEWER-1"]
    assert report["diversion_percent"] == 80.0
    assert report["waste_collected_kg"] == 500
    assert report["waste_cost_cents"] == 15000
    assert report["stored_too_long"] == ["OLD-1"]


def test_list_filters():
    store = make_store()
    seed_point(store)
    seed_point(store, code="STORM-1", kind="storm")
    assert [p["code"] for p in effluent.list_points(store, kind="storm")] == ["STORM-1"]
    effluent.record_test(store, ACTOR, "SEWER-1", bod_mg_l=900, tested_on="2026-06-01")
    assert len(effluent.list_exceedances(store, status="open")) == 1
    assert len(effluent.list_tests(store, point_code="SEWER-1")) == 1
    effluent.create_batch(store, ACTOR, code="REC-1", kind="recycling", weight_kg=5)
    assert len(effluent.list_batches(store, kind="recycling")) == 1
