"""Fire and life safety: inspections, defects, impairments, coverage."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import firesafety
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_asset(store: Store, **overrides: object) -> dict:
    if not store.one("SELECT code FROM exhibits WHERE code='REEF'"):
        seed_exhibit(store)
    kwargs: dict = {
        "code": "EXT-1",
        "kind": "extinguisher",
        "exhibit_code": "REEF",
        "location": "gallery door",
        "spec": "6 kg ABC powder",
        "installed_on": "2023-01-01",
    }
    kwargs.update(overrides)
    return firesafety.create_asset(store, ACTOR, **kwargs)


def test_reading_bands_and_verdict() -> None:
    assert firesafety.reading_in_band("extinguisher", 12) is True
    assert firesafety.reading_in_band("extinguisher", 5) is False
    assert firesafety.reading_in_band("detector", 5) is None
    assert firesafety.reading_in_band("extinguisher", None) is None
    assert firesafety.inspection_verdict("extinguisher", "pass", 12, 0) == "pass"
    assert firesafety.inspection_verdict("extinguisher", "pass", 5, 0) == "fail"
    assert firesafety.inspection_verdict("detector", "pass", None, 1) == "fail"
    assert firesafety.inspection_verdict("detector", "fail", None, 0) == "fail"


def test_create_defaults_and_refusals() -> None:
    store = make_store()
    asset = make_asset(store)
    assert asset["interval_days"] == 30
    assert asset["next_inspection_due_on"] == "2023-01-31"
    assert asset["status"] == "in-service"
    with pytest.raises(ConflictError):
        make_asset(store)
    with pytest.raises(NotFoundError):
        make_asset(store, code="EXT-2", exhibit_code="NOPE")
    panel = make_asset(store, code="PANEL-1", kind="alarm-panel")
    assert panel["interval_days"] == 7


def test_failed_reading_impairs_and_opens_defect() -> None:
    store = make_store()
    make_asset(store)
    result = firesafety.record_inspection(
        store,
        ACTOR,
        "EXT-1",
        inspector="ana",
        result="pass",
        reading=6.0,
        on="2023-01-20",
    )
    assert result["verdict"] == "fail"  # gauge below band
    assert result["asset_status"] == "impaired"
    assert result["defect_id"] is not None
    defects = firesafety.list_defects(store, status="open")
    assert len(defects) == 1
    assert "outside" in defects[0]["description"]
    # Rectify, then a passing re-inspection returns it to service.
    firesafety.rectify_defect(
        store,
        ACTOR,
        defects[0]["id"],
        rectified_by="tech",
        rectification="recharged and resealed",
        on="2023-01-22",
    )
    assert firesafety.get_asset(store, "EXT-1")["status"] == "impaired"
    passed = firesafety.record_inspection(
        store,
        ACTOR,
        "EXT-1",
        inspector="ana",
        reading=12.5,
        on="2023-01-23",
    )
    assert passed["verdict"] == "pass"
    assert passed["asset_status"] == "in-service"


def test_critical_defect_needs_verified_repair() -> None:
    store = make_store()
    make_asset(store, code="DOOR-1", kind="fire-door")
    result = firesafety.record_inspection(
        store,
        ACTOR,
        "DOOR-1",
        inspector="ana",
        result="fail",
        defect_severity="critical",
        defect_description="closer torn from frame",
        on="2023-01-10",
    )
    assert result["asset_status"] == "out-of-service"
    # A pass while the critical defect is open changes nothing.
    passed = firesafety.record_inspection(
        store, ACTOR, "DOOR-1", inspector="ana", on="2023-01-11"
    )
    assert passed["asset_status"] == "out-of-service"
    firesafety.rectify_defect(
        store,
        ACTOR,
        result["defect_id"],
        rectified_by="tech",
        rectification="new closer fitted",
        on="2023-01-12",
    )
    assert firesafety.get_asset(store, "DOOR-1")["status"] == "out-of-service"
    verified = firesafety.record_inspection(
        store, ACTOR, "DOOR-1", inspector="ana", on="2023-01-13"
    )
    assert verified["asset_status"] == "in-service"
    with pytest.raises(ConflictError):
        firesafety.rectify_defect(
            store,
            ACTOR,
            result["defect_id"],
            rectified_by="tech",
            rectification="again",
            on="2023-01-14",
        )


def test_impairment_fire_watch_and_restore() -> None:
    store = make_store()
    make_asset(store, code="SPR-1", kind="sprinkler-zone")
    with pytest.raises(ValidationError) as exc:
        firesafety.impair_asset(
            store,
            ACTOR,
            "SPR-1",
            reason="valve replacement",
            on="2023-02-01",
        )
    assert exc.value.code == "fire_watch_required"
    impairment = firesafety.impair_asset(
        store,
        ACTOR,
        "SPR-1",
        reason="valve replacement",
        fire_watch_by="night-keeper",
        on="2023-02-01",
    )
    assert impairment["restored_on"] is None
    with pytest.raises(ConflictError):
        firesafety.impair_asset(
            store,
            ACTOR,
            "SPR-1",
            reason="again",
            fire_watch_by="x",
            on="2023-02-01",
        )
    due = firesafety.fire_due(store, as_of="2023-02-04")
    assert due["open_impairments"][0]["days_open"] == 3
    assert due["open_impairments"][0]["escalated"] is True
    restored = firesafety.restore_asset(
        store, ACTOR, "SPR-1", restored_by="tech", on="2023-02-04"
    )
    assert restored["status"] == "in-service"
    with pytest.raises(ConflictError):
        firesafety.restore_asset(
            store, ACTOR, "SPR-1", restored_by="tech", on="2023-02-05"
        )


def test_coverage_due_and_report() -> None:
    store = make_store()
    make_asset(store)  # extinguisher in REEF only
    make_asset(
        store,
        code="AED-1",
        kind="aed",
        consumable_expires_on="2023-02-15",
    )
    coverage = firesafety.coverage(store)
    reef = next(c for c in coverage if c["exhibit_code"] == "REEF")
    assert reef["missing_coverage"] == ["detector", "emergency-light"]
    due = firesafety.fire_due(store, as_of="2023-02-10")
    overdue = {a["code"] for a in due["overdue_inspections"]}
    assert "EXT-1" in overdue  # due 2023-01-31
    assert {a["code"] for a in due["consumables_expiring"]} == {"AED-1"}
    assert len(due["coverage_gaps"]) == 1
    firesafety.record_inspection(
        store,
        ACTOR,
        "EXT-1",
        inspector="ana",
        reading=12,
        on="2023-02-10",
    )
    report = firesafety.fire_report(store, as_of="2023-02-10")
    assert report["inspections"] == 1
    assert report["inspection_pass_rate_percent"] == 100.0
    assert report["assets_by_status"] == {"in-service": 2}


def test_decommission_blocked_by_open_defect() -> None:
    store = make_store()
    make_asset(store)
    firesafety.record_inspection(
        store,
        ACTOR,
        "EXT-1",
        inspector="ana",
        result="fail",
        on="2023-01-15",
    )
    with pytest.raises(ConflictError) as exc:
        firesafety.decommission_asset(store, ACTOR, "EXT-1", reason="replaced")
    assert exc.value.code == "open_items_block_decommission"
    defect = firesafety.list_defects(store, status="open")[0]
    firesafety.rectify_defect(
        store,
        ACTOR,
        defect["id"],
        rectified_by="tech",
        rectification="serviced",
        on="2023-01-16",
    )
    gone = firesafety.decommission_asset(
        store, ACTOR, "EXT-1", reason="replaced by EXT-9"
    )
    assert gone["status"] == "decommissioned"
    with pytest.raises(ConflictError):
        firesafety.record_inspection(
            store, ACTOR, "EXT-1", inspector="ana", on="2023-01-17"
        )
    listed = firesafety.list_assets(store, kind="extinguisher")
    assert [a["code"] for a in listed] == ["EXT-1"]
