"""Touch pools: handling caps, rest days, opening evidence, incidents."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_species

from reefly import touchpools
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_pool(store: Store, **stock_kwargs: object) -> None:
    seed_exhibit(store)
    seed_species(store)
    touchpools.create_pool(
        store,
        ACTOR,
        code="TOUCH-1",
        name="Rockpool Shore",
        exhibit_code="REEF",
        capacity=20,
        max_session_minutes=45,
        rest_minutes_between=30,
    )
    touchpools.stock_species(
        store, ACTOR, pool_code="TOUCH-1", species_code="CLOWN", **stock_kwargs
    )


def schedule(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "pool_code": "TOUCH-1",
        "session_on": "2023-01-05",
        "start_at": "10:00",
        "duration_minutes": 30,
        "visitor_count": 12,
        "staff_count": 1,
    }
    kwargs.update(overrides)
    return touchpools.schedule_session(store, ACTOR, **kwargs)


def test_pool_creation_and_stocking_rules() -> None:
    store = make_store()
    seed_pool(store)
    pool = touchpools.get_pool(store, "TOUCH-1")
    assert pool["species_count"] == 1
    assert pool["temp_band_c"] == [24.0, 26.0]
    with pytest.raises(ConflictError) as exc:
        touchpools.stock_species(
            store, ACTOR, pool_code="TOUCH-1", species_code="CLOWN"
        )
    assert exc.value.code == "species_stocked"
    seed_species(
        store,
        code="SHARK",
        common_name="Blacktip Reef Shark",
        scientific_name="Carcharhinus melanopterus",
        temperament="territorial",
    )
    with pytest.raises(ValidationError) as exc:
        touchpools.stock_species(
            store, ACTOR, pool_code="TOUCH-1", species_code="SHARK"
        )
    assert exc.value.code == "species_unhandleable"


def test_schedule_capacity_staffing_and_length() -> None:
    store = make_store()
    seed_pool(store)
    with pytest.raises(ValidationError) as exc:
        schedule(store, visitor_count=21, staff_count=2)
    assert exc.value.code == "over_capacity"
    with pytest.raises(ValidationError) as exc:
        schedule(store, visitor_count=16, staff_count=1)
    assert exc.value.code == "understaffed"
    assert touchpools.staff_required(16) == 2
    assert touchpools.staff_required(15) == 1
    with pytest.raises(ValidationError) as exc:
        schedule(store, duration_minutes=60)
    assert exc.value.code == "session_too_long"
    session = schedule(store)
    assert session["status"] == "scheduled"
    assert session["planned_end_at"] == "10:30"


def test_schedule_overlap_includes_rest_buffer() -> None:
    store = make_store()
    seed_pool(store)
    schedule(store)
    with pytest.raises(ConflictError) as exc:
        schedule(store, start_at="10:45")
    assert exc.value.code == "session_overlap"
    later = schedule(store, start_at="11:00")
    assert later["start_at"] == "11:00"
    # Cancelling frees the slot, buffer included.
    touchpools.cancel_session(store, ACTOR, int(later["id"]), reason="school late")
    again = schedule(store, start_at="11:00")
    assert again["status"] == "scheduled"


def test_handling_cap_and_rest_days() -> None:
    store = make_store()
    seed_pool(store, max_handling_minutes_per_day=60, rest_days_per_week=2)
    schedule(store)
    schedule(store, start_at="11:00")
    with pytest.raises(ConflictError) as exc:
        schedule(store, start_at="12:00")
    assert exc.value.code == "handling_cap"
    # Five handled days in a week is the most two rest days allow.
    for day in ("2023-01-06", "2023-01-07", "2023-01-08", "2023-01-09"):
        schedule(store, session_on=day)
    with pytest.raises(ConflictError) as exc:
        schedule(store, session_on="2023-01-10")
    assert exc.value.code == "rest_days"
    # A week later the window has moved on.
    schedule(store, session_on="2023-01-12")


def test_opening_evidence_gates() -> None:
    store = make_store()
    seed_pool(store)
    session = schedule(store)
    with pytest.raises(ValidationError) as exc:
        touchpools.open_session(
            store,
            ACTOR,
            int(session["id"]),
            handwash_attested_by="ana",
            water_checked_at="07:00",
            water_temp_c=25.0,
        )
    assert exc.value.code == "water_check_stale"
    with pytest.raises(ValidationError) as exc:
        touchpools.open_session(
            store,
            ACTOR,
            int(session["id"]),
            handwash_attested_by="ana",
            water_checked_at="09:30",
            water_temp_c=27.5,
        )
    assert exc.value.code == "water_out_of_band"
    opened = touchpools.open_session(
        store,
        ACTOR,
        int(session["id"]),
        handwash_attested_by="ana",
        water_checked_at="09:30",
        water_temp_c=25.0,
    )
    assert opened["status"] == "open"
    closed = touchpools.close_session(
        store, ACTOR, int(session["id"]), ended_at="10:40"
    )
    assert closed["overran_minutes"] == 10


def test_incident_follow_up_rules() -> None:
    store = make_store()
    seed_pool(store)
    session = schedule(store)
    with pytest.raises(ConflictError) as exc:
        touchpools.log_incident(
            store,
            ACTOR,
            int(session["id"]),
            kind="scratch",
            severity="minor",
            description="scratched hand",
            first_aid_by="ana",
        )
    assert exc.value.code == "session_not_run"
    touchpools.open_session(
        store,
        ACTOR,
        int(session["id"]),
        handwash_attested_by="ana",
        water_checked_at="09:30",
        water_temp_c=25.0,
    )
    incident = touchpools.log_incident(
        store,
        ACTOR,
        int(session["id"]),
        kind="bite",
        severity="serious",
        description="deep bite, sent to clinic",
        first_aid_by="ana",
        reported_at="10:12",
    )
    assert incident["follow_up_required"] == 1
    with pytest.raises(ValidationError) as exc:
        touchpools.resolve_incident(
            store,
            ACTOR,
            int(incident["id"]),
            resolved_by="Ana",
            resolved_on="2023-01-06",
        )
    assert exc.value.code == "same_person"
    due = touchpools.touchpool_due(store, as_of="2023-01-10")
    assert len(due["overdue_follow_ups"]) == 1
    resolved = touchpools.resolve_incident(
        store,
        ACTOR,
        int(incident["id"]),
        resolved_by="ben",
        resolved_on="2023-01-10",
        resolution="clinic confirmed healing",
    )
    assert resolved["status"] == "resolved"


def test_pool_status_and_unstock_guards() -> None:
    store = make_store()
    seed_pool(store)
    session = schedule(store)
    with pytest.raises(ConflictError) as exc:
        touchpools.unstock_species(
            store, ACTOR, pool_code="TOUCH-1", species_code="CLOWN"
        )
    assert exc.value.code == "sessions_booked"
    touchpools.open_session(
        store,
        ACTOR,
        int(session["id"]),
        handwash_attested_by="ana",
        water_checked_at="09:30",
        water_temp_c=25.0,
    )
    with pytest.raises(ConflictError) as exc:
        touchpools.set_pool_status(store, ACTOR, "TOUCH-1", status="maintenance")
    assert exc.value.code == "session_open"
    touchpools.close_session(store, ACTOR, int(session["id"]), ended_at="10:30")
    pool = touchpools.set_pool_status(store, ACTOR, "TOUCH-1", status="maintenance")
    assert pool["status"] == "maintenance"
    with pytest.raises(ConflictError) as exc:
        schedule(store, session_on="2023-01-06")
    assert exc.value.code == "pool_not_open"


def test_due_report_and_invariants() -> None:
    store = make_store()
    seed_pool(store)
    session = schedule(store)
    touchpools.open_session(
        store,
        ACTOR,
        int(session["id"]),
        handwash_attested_by="ana",
        water_checked_at="09:30",
        water_temp_c=25.0,
    )
    touchpools.log_incident(
        store,
        ACTOR,
        int(session["id"]),
        kind="slip",
        severity="minor",
        description="slipped on wet step",
        first_aid_by="ana",
    )
    touchpools.close_session(store, ACTOR, int(session["id"]), ended_at="10:30")
    schedule(store, session_on="2023-01-05", start_at="12:00")
    due = touchpools.touchpool_due(store, as_of="2023-01-05", at="13:00")
    assert len(due["unopened_sessions"]) == 1
    report = touchpools.touchpool_report(store, as_of="2023-01-05")
    assert report["sessions_run"] == 1
    assert report["visitors_handled"] == 12
    assert report["incidents_by_kind"]["slip"] == 1
    assert report["incident_rate_per_100_visitors"] == 8.33
    assert domain_violations(store) == []
