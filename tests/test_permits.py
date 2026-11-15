"""Permit to work: approval, controls, conflicts and close-out."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import permits
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_permit(store: Store, **overrides: object) -> dict:
    if not store.one("SELECT code FROM tanks WHERE code='REEF-1'"):
        seed_tank(store)
    kwargs: dict = {
        "code": "PTW-1",
        "kind": "hot-work",
        "title": "Weld sump bracket",
        "requested_by": "ana",
        "valid_from": "2023-02-01",
        "valid_to": "2023-02-01",
        "tank_code": "REEF-1",
        "location": "filter room",
        "crew_size": 2,
    }
    kwargs.update(overrides)
    return permits.create_permit(store, ACTOR, **kwargs)


def approved(store: Store, **overrides: object) -> dict:
    permit = make_permit(store, **overrides)
    return permits.approve_permit(
        store,
        ACTOR,
        permit["code"],
        approved_by="manager-max",
        on="2023-01-31",
    )


def test_gas_verdict_bands() -> None:
    assert permits.gas_verdict(20.9, 0, 0, 0) == "pass"
    assert permits.gas_verdict(19.4, 0, 0, 0) == "fail"
    assert permits.gas_verdict(23.6, 0, 0, 0) == "fail"
    assert permits.gas_verdict(20.9, 10, 0, 0) == "fail"
    assert permits.gas_verdict(20.9, 0, 10, 0) == "fail"
    assert permits.gas_verdict(20.9, 0, 0, 35) == "fail"
    assert permits.max_span_days("excavation") == 14


def test_create_defaults_and_place_resolution() -> None:
    store = make_store()
    permit = make_permit(store)
    assert permit["status"] == "draft"
    assert permit["exhibit_code"] == "REEF"  # from the tank
    assert permit["fire_watch_minutes"] == 30
    assert permit["span_days"] == 1
    assert permit["events"][0]["kind"] == "requested"


def test_create_refusals() -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        make_permit(store, valid_to="2023-02-02")
    assert exc.value.code == "permit_span_too_long"
    with pytest.raises(ValidationError) as exc:
        make_permit(store, valid_from="2023-02-02", valid_to="2023-02-01")
    assert exc.value.code == "permit_window_inverted"
    with pytest.raises(ValidationError) as exc:
        make_permit(store, fire_watch_minutes=10)
    assert "at least 30" in str(exc.value)
    with pytest.raises(NotFoundError):
        make_permit(store, tank_code="NOPE-1")
    with pytest.raises(NotFoundError):
        make_permit(store, exhibit_code="NOPE", tank_code=None)
    make_permit(store)
    with pytest.raises(ConflictError) as exc:
        make_permit(store)
    assert exc.value.code == "permit_exists"


def test_rescue_plan_and_crew_rules() -> None:
    store = make_store()
    with pytest.raises(ValidationError) as exc:
        make_permit(store, kind="confined-space", rescue_plan="", crew_size=3)
    assert exc.value.code == "rescue_plan_required"
    with pytest.raises(ValidationError) as exc:
        make_permit(
            store,
            kind="confined-space",
            rescue_plan="tripod + winch",
            crew_size=1,
        )
    assert exc.value.code == "crew_too_small"
    with pytest.raises(ValidationError):
        make_permit(store, kind="working-at-height", rescue_plan="")


def test_self_approval_refused_and_activation_window() -> None:
    store = make_store()
    make_permit(store)
    with pytest.raises(ValidationError) as exc:
        permits.approve_permit(store, ACTOR, "PTW-1", approved_by="ana")
    assert exc.value.code == "self_approval_refused"
    permits.approve_permit(
        store, ACTOR, "PTW-1", approved_by="manager-max", on="2023-01-31"
    )
    with pytest.raises(ValidationError) as exc:
        permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-02")
    assert exc.value.code == "permit_outside_validity"
    active = permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    assert active["status"] == "active"
    assert active["activated_on"] == "2023-02-01"
    with pytest.raises(ConflictError):
        permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")


def test_hot_work_close_needs_fire_watch_and_restored_area() -> None:
    store = make_store()
    approved(store)
    permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    with pytest.raises(ValidationError) as exc:
        permits.close_permit(
            store,
            ACTOR,
            "PTW-1",
            on="2023-02-01",
            area_restored=False,
            fire_watch_observed_minutes=45,
        )
    assert exc.value.code == "area_not_restored"
    with pytest.raises(ValidationError) as exc:
        permits.close_permit(
            store,
            ACTOR,
            "PTW-1",
            on="2023-02-01",
            area_restored=True,
            fire_watch_observed_minutes=15,
        )
    assert exc.value.code == "fire_watch_short"
    closed = permits.close_permit(
        store,
        ACTOR,
        "PTW-1",
        on="2023-02-01",
        area_restored=True,
        fire_watch_observed_minutes=45,
        notes="bracket welded",
    )
    assert closed["status"] == "closed"
    assert closed["fire_watch_observed_minutes"] == 45


def confined(store: Store, code: str = "PTW-C") -> dict:
    return approved(
        store,
        code=code,
        kind="confined-space",
        title="Enter filter pit",
        crew_size=3,
        rescue_plan="tripod, winch, attendant at hatch",
    )


def gas(store: Store, code: str, **overrides: object) -> dict:
    kwargs: dict = {
        "oxygen_percent": 20.9,
        "lel_percent": 0,
        "h2s_ppm": 1,
        "co_ppm": 2,
        "tested_by": "ana",
        "on": "2023-02-01",
    }
    kwargs.update(overrides)
    return permits.record_gas_test(store, ACTOR, code, **kwargs)


def test_confined_space_gas_gate_and_auto_suspend() -> None:
    store = make_store()
    confined(store)
    with pytest.raises(ValidationError) as exc:
        permits.activate_permit(store, ACTOR, "PTW-C", on="2023-02-01")
    assert exc.value.code == "gas_test_required"
    assert gas(store, "PTW-C", h2s_ppm=40)["verdict"] == "fail"
    with pytest.raises(ValidationError):
        permits.activate_permit(store, ACTOR, "PTW-C", on="2023-02-01")
    assert gas(store, "PTW-C")["verdict"] == "pass"
    permits.activate_permit(store, ACTOR, "PTW-C", on="2023-02-01")
    bad = gas(store, "PTW-C", oxygen_percent=18.0)
    assert bad["permit_suspended"] is True
    assert permits.get_permit(store, "PTW-C")["status"] == "suspended"
    with pytest.raises(ValidationError):
        permits.resume_permit(store, ACTOR, "PTW-C", on="2023-02-01")
    gas(store, "PTW-C")
    resumed = permits.resume_permit(store, ACTOR, "PTW-C", on="2023-02-01")
    assert resumed["status"] == "active"
    assert resumed["last_gas_verdict"] == "pass"


def test_electrical_isolation_lifecycle() -> None:
    store = make_store()
    approved(
        store,
        kind="electrical",
        title="Replace pump breaker",
        valid_to="2023-02-03",
    )
    with pytest.raises(ValidationError) as exc:
        permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    assert exc.value.code == "isolation_required"
    lock = permits.add_isolation(
        store,
        ACTOR,
        "PTW-1",
        point="DB-2 breaker 4",
        lock_number="L-17",
        isolated_by="ana",
        on="2023-02-01",
    )
    with pytest.raises(ConflictError) as exc:
        permits.add_isolation(
            store,
            ACTOR,
            "PTW-1",
            point="DB-2 breaker 5",
            lock_number="L-17",
            isolated_by="ana",
            on="2023-02-01",
        )
    assert exc.value.code == "lock_in_use"
    permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    with pytest.raises(ConflictError) as exc:
        permits.remove_isolation(
            store, ACTOR, lock["id"], removed_by="ana", on="2023-02-01"
        )
    assert exc.value.code == "last_isolation_locked"
    permits.suspend_permit(
        store, ACTOR, "PTW-1", on="2023-02-02", reason="parts delayed"
    )
    with pytest.raises(ValidationError) as exc:
        permits.close_permit(store, ACTOR, "PTW-1", on="2023-02-02", area_restored=True)
    assert exc.value.code == "isolations_still_applied"
    removed = permits.remove_isolation(
        store, ACTOR, lock["id"], removed_by="ana", on="2023-02-02"
    )
    assert removed["removed_on"] == "2023-02-02"
    with pytest.raises(ConflictError):
        permits.remove_isolation(
            store, ACTOR, lock["id"], removed_by="ana", on="2023-02-02"
        )
    closed = permits.close_permit(
        store, ACTOR, "PTW-1", on="2023-02-02", area_restored=True
    )
    assert closed["open_isolations"] == 0
    assert closed["isolations"] == 1


def test_incompatible_permits_conflict_in_same_place() -> None:
    store = make_store()
    approved(store)  # hot work on REEF-1
    permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    approved(
        store,
        code="PTW-2",
        kind="chemical-handling",
        title="Acid wash",
        valid_to="2023-02-02",
    )
    with pytest.raises(ConflictError) as exc:
        permits.activate_permit(store, ACTOR, "PTW-2", on="2023-02-01")
    assert exc.value.code == "permit_conflict"
    # Same kind elsewhere is fine.
    approved(
        store,
        code="PTW-3",
        kind="chemical-handling",
        title="Acid wash annex",
        tank_code=None,
        exhibit_code=None,
        location="annex",
        valid_to="2023-02-02",
    )
    assert (
        permits.activate_permit(store, ACTOR, "PTW-3", on="2023-02-01")["status"]
        == "active"
    )


def test_extend_cancel_and_due_report() -> None:
    store = make_store()
    approved(
        store,
        kind="working-at-height",
        title="Rig light bar",
        rescue_plan="harness + rescue kit",
        valid_to="2023-02-03",
    )
    with pytest.raises(ValidationError) as exc:
        permits.extend_permit(
            store,
            ACTOR,
            "PTW-1",
            valid_to="2023-02-03",
            reason="same",
            on="2023-02-01",
        )
    assert exc.value.code == "extension_not_later"
    with pytest.raises(ValidationError) as exc:
        permits.extend_permit(
            store,
            ACTOR,
            "PTW-1",
            valid_to="2023-02-20",
            reason="weather",
            on="2023-02-01",
        )
    assert exc.value.code == "permit_span_too_long"
    extended = permits.extend_permit(
        store,
        ACTOR,
        "PTW-1",
        valid_to="2023-02-07",
        reason="weather",
        on="2023-02-01",
    )
    assert extended["valid_to"] == "2023-02-07"
    permits.activate_permit(store, ACTOR, "PTW-1", on="2023-02-01")
    due = permits.permits_due(store, as_of="2023-02-08")
    assert [p["code"] for p in due["overdue_close"]] == ["PTW-1"]
    report = permits.permits_report(store, as_of="2023-02-08")
    assert report["active"] == 1
    assert report["overdue_close"] == 1
    assert report["live_permits_by_kind"] == {"working-at-height": 1}
    make_permit(store, code="PTW-9", valid_from="2023-02-09", valid_to="2023-02-09")
    cancelled = permits.cancel_permit(
        store, ACTOR, "PTW-9", on="2023-02-08", reason="postponed"
    )
    assert cancelled["status"] == "cancelled"
    listed = permits.list_permits(store, status="active")
    assert [p["code"] for p in listed] == ["PTW-1"]
    with pytest.raises(NotFoundError):
        permits.get_permit(store, "PTW-NOPE")
