"""Biosecurity: outbreaks, restriction, eradication and fallow rules."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import biosecurity, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2", name="Second Reef Tank")
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="male",
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="REEF-2",
        sex="female",
    )
    biosecurity.create_threat(
        store,
        ACTOR,
        code="ICH",
        name="Marine ich",
        kind="parasite",
        host_scope="fish",
        severity="high",
        fallow_days=30,
        treatment_notes="copper in hospital tank; fallow display",
    )
    return store


def confirmed_outbreak(store):
    biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-1",
        threat_code="ICH",
        tank_code="REEF-1",
        detected_on="2026-07-01",
        source="new arrival",
    )
    biosecurity.record_observation(
        store,
        ACTOR,
        "OB-1",
        result="positive",
        observed_on="2026-07-01",
        affected_count=3,
        specimen_code="CLOWN-1",
    )
    return biosecurity.set_outbreak_status(
        store, ACTOR, "OB-1", "confirmed", on="2026-07-01"
    )


def test_outbreak_lifecycle_guards():
    store = seeded()
    outbreak = biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-1",
        threat_code="ICH",
        tank_code="REEF-1",
        detected_on="2026-07-01",
    )
    assert outbreak["status"] == "suspected"
    assert outbreak["severity"] == "high"  # inherited from the threat
    assert outbreak["restricted"] is False
    with pytest.raises(ConflictError, match="already has live outbreak"):
        biosecurity.report_outbreak(
            store, ACTOR, code="OB-2", threat_code="ICH", tank_code="REEF-1"
        )
    with pytest.raises(ConflictError, match="no positive observation"):
        biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "confirmed")
    with pytest.raises(ConflictError, match="cannot move"):
        biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "eradicated")
    biosecurity.record_observation(
        store,
        ACTOR,
        "OB-1",
        result="positive",
        observed_on="2026-07-02",
        affected_count=2,
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "confirmed")
    with pytest.raises(ConflictError, match="no recorded treatment"):
        biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "contained")
    treatment = biosecurity.record_treatment(
        store,
        ACTOR,
        "OB-1",
        kind="medication",
        product="copper sulfate",
        dose="0.2 mg/L",
        applied_on="2026-07-03",
        withdrawal_days=14,
    )
    assert treatment["withdrawal_until"] == "2026-07-17"
    contained = biosecurity.set_outbreak_status(
        store, ACTOR, "OB-1", "contained", on="2026-07-04"
    )
    assert contained["restricted"] is True
    assert contained["eradication_eligible_on"] == "2026-08-01"


def test_eradication_needs_fallow_window_and_negative():
    store = seeded()
    confirmed_outbreak(store)
    biosecurity.record_treatment(
        store, ACTOR, "OB-1", kind="uv", applied_on="2026-07-02"
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "contained")
    with pytest.raises(ConflictError, match="not eligible"):
        biosecurity.set_outbreak_status(
            store, ACTOR, "OB-1", "eradicated", on="2026-07-20"
        )
    with pytest.raises(ConflictError, match="no negative observation"):
        biosecurity.set_outbreak_status(
            store, ACTOR, "OB-1", "eradicated", on="2026-08-05"
        )
    biosecurity.record_observation(
        store, ACTOR, "OB-1", result="negative", observed_on="2026-08-02"
    )
    eradicated = biosecurity.set_outbreak_status(
        store, ACTOR, "OB-1", "eradicated", on="2026-08-05"
    )
    assert eradicated["status"] == "eradicated"
    assert eradicated["closed_on"] == "2026-08-05"
    with pytest.raises(ConflictError, match="observations are closed"):
        biosecurity.record_observation(
            store, ACTOR, "OB-1", result="negative", observed_on="2026-08-06"
        )


def test_positive_breaks_containment():
    store = seeded()
    confirmed_outbreak(store)
    biosecurity.record_treatment(
        store, ACTOR, "OB-1", kind="dip", applied_on="2026-07-02"
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "contained")
    relapse = biosecurity.record_observation(
        store,
        ACTOR,
        "OB-1",
        result="positive",
        observed_on="2026-07-10",
        affected_count=1,
    )
    assert relapse["outbreak_status"] == "confirmed"
    outbreak = biosecurity.get_outbreak(store, "OB-1")
    assert outbreak["last_positive_on"] == "2026-07-10"
    assert outbreak["eradication_eligible_on"] == "2026-08-09"


def test_restricted_tank_blocks_transfers_both_ways():
    store = seeded()
    confirmed_outbreak(store)
    check = biosecurity.check_tank(store, "REEF-1")
    assert check["verdict"] == "restricted"
    assert check["transfers_allowed"] is False
    assert biosecurity.check_tank(store, "REEF-2")["verdict"] == "clear"
    with pytest.raises(ConflictError, match="biosecurity-restricted"):
        specimens.transfer_specimen(store, ACTOR, "CLOWN-1", "REEF-2")
    with pytest.raises(ConflictError, match="biosecurity-restricted"):
        specimens.transfer_specimen(store, ACTOR, "CLOWN-2", "REEF-1")
    # Suspected (unconfirmed) outbreaks do not restrict.
    biosecurity.create_threat(
        store,
        ACTOR,
        code="AIPTASIA",
        name="Aiptasia anemone",
        kind="pest",
        host_scope="coral",
        fallow_days=0,
    )
    biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-9",
        threat_code="AIPTASIA",
        tank_code="REEF-2",
        detected_on="2026-07-01",
    )
    assert biosecurity.check_tank(store, "REEF-2")["verdict"] == "clear"


def test_observation_validation():
    store = seeded()
    biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-1",
        threat_code="ICH",
        tank_code="REEF-1",
        detected_on="2026-07-01",
    )
    with pytest.raises(ValidationError, match="negative observation"):
        biosecurity.record_observation(
            store, ACTOR, "OB-1", result="negative", affected_count=2
        )
    with pytest.raises(ConflictError, match="not outbreak tank"):
        biosecurity.record_observation(
            store, ACTOR, "OB-1", result="positive", specimen_code="CLOWN-2"
        )
    with pytest.raises(NotFoundError):
        biosecurity.get_outbreak(store, "OB-99")
    with pytest.raises(ValidationError, match="needs a reason"):
        biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "dismissed")
    dismissed = biosecurity.set_outbreak_status(
        store, ACTOR, "OB-1", "dismissed", reason="salt grains, not ich"
    )
    assert dismissed["status"] == "dismissed"


def test_fallow_period_rules():
    store = seeded()
    seed_tank(store, code="EMPTY-1", name="Empty Tank")
    with pytest.raises(ConflictError, match="still holds"):
        biosecurity.start_fallow(
            store,
            ACTOR,
            code="FAL-1",
            tank_code="REEF-1",
            threat_code="ICH",
            started_on="2026-07-01",
        )
    fallow = biosecurity.start_fallow(
        store,
        ACTOR,
        code="FAL-1",
        tank_code="EMPTY-1",
        threat_code="ICH",
        started_on="2026-07-01",
    )
    assert fallow["required_days"] == 30
    assert fallow["eligible_on"] == "2026-07-31"
    with pytest.raises(ConflictError, match="already in fallow"):
        biosecurity.start_fallow(
            store,
            ACTOR,
            code="FAL-2",
            tank_code="EMPTY-1",
            threat_code="ICH",
            started_on="2026-07-02",
        )
    with pytest.raises(ConflictError, match="restock into a live threat"):
        biosecurity.complete_fallow(store, ACTOR, "FAL-1", on="2026-07-20")
    done = biosecurity.complete_fallow(store, ACTOR, "FAL-1", on="2026-08-01")
    assert done["status"] == "completed"
    assert biosecurity.list_fallows(store, status="completed")[0]["code"] == "FAL-1"


def test_biosecurity_report():
    store = seeded()
    confirmed_outbreak(store)
    biosecurity.record_treatment(
        store,
        ACTOR,
        "OB-1",
        kind="medication",
        product="copper",
        applied_on="2026-07-02",
        withdrawal_days=21,
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "contained")
    biosecurity.record_observation(
        store, ACTOR, "OB-1", result="negative", observed_on="2026-07-15"
    )
    report = biosecurity.biosecurity_report(store, as_of="2026-08-10")
    assert report["restricted_tanks"] == ["REEF-1"]
    assert report["eradication_candidates"] == ["OB-1"]
    assert report["outbreaks_by_status"] == {"contained": 1}
    assert report["threats_registered"] == 1
    threat = biosecurity.get_threat(store, "ICH")
    assert threat["live_outbreaks"] == 1
    assert biosecurity.list_threats(store, kind="parasite")[0]["code"] == "ICH"
    assert len(biosecurity.list_observations(store, "OB-1")) == 2
    assert len(biosecurity.list_treatments(store, "OB-1")) == 1
