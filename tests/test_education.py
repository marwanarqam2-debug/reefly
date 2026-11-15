"""Education programmes: staffing, safeguarding, bookings, attendance."""

from __future__ import annotations

import json

import pytest
from helpers import ACTOR, make_store, seed_exhibit, seed_tank

from reefly import education, exhibits, keepers, ops
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-10"


def seeded():
    store = make_store()
    seed_tank(store)  # REEF-1 in REEF
    seed_tank(store, code="REEF-2", name="Second Reef")
    seed_exhibit(store, code="RIVER")
    seed_tank(store, code="RIVER-1", exhibit_code="RIVER", name="River Tank")
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="educator")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="DAN", name="Dan", role="keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="educator")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    education.create_programme(
        store,
        ACTOR,
        code="REEF-SCHOOL",
        name="Reef explorers",
        audience="school",
        age_min=7,
        age_max=11,
        capacity=30,
        duration_minutes=60,
        fee_cents=500,
        max_children_per_adult=8,
        learning_outcomes="habitats, food webs",
    )
    education.create_programme(
        store,
        ACTOR,
        code="ADULT-TALK",
        name="Ocean after hours",
        audience="adult",
        age_min=18,
        age_max=99,
        capacity=20,
        duration_minutes=45,
        fee_cents=1200,
    )
    return store


def session(store, programme="REEF-SCHOOL", on=DAY, start="10:00", **kwargs):
    kwargs.setdefault("educator_code", "ANA")
    kwargs.setdefault("safeguarding_lead_code", "BEN")
    return education.schedule_session(
        store,
        ACTOR,
        programme,
        exhibit_code="REEF",
        session_on=on,
        start_time=start,
        **kwargs,
    )


def book(store, session_id, group="Elm School", children=16, adults=2, **kwargs):
    kwargs.setdefault("youngest_age", 8)
    kwargs.setdefault("oldest_age", 10)
    kwargs.setdefault("booked_on", "2023-08-01")
    return education.book_group(
        store,
        ACTOR,
        session_id,
        group_name=group,
        children=children,
        adults=adults,
        **kwargs,
    )


def test_programme_validation() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        education.create_programme(
            store,
            ACTOR,
            code="BAD-1",
            name="Bad",
            audience="adult",
            age_min=16,
            age_max=30,
            capacity=10,
            duration_minutes=60,
        )
    with pytest.raises(ValidationError):
        education.create_programme(
            store,
            ACTOR,
            code="BAD-2",
            name="Bad",
            audience="school",
            age_min=7,
            age_max=25,
            capacity=10,
            duration_minutes=60,
        )
    with pytest.raises(ValidationError):
        education.create_programme(
            store,
            ACTOR,
            code="BAD-3",
            name="Bad",
            audience="family",
            age_min=12,
            age_max=5,
            capacity=10,
            duration_minutes=60,
        )
    with pytest.raises(ConflictError):
        education.create_programme(
            store,
            ACTOR,
            code="REEF-SCHOOL",
            name="Again",
            audience="school",
            age_min=7,
            age_max=11,
            capacity=10,
            duration_minutes=60,
        )
    programme = education.get_programme(store, "REEF-SCHOOL")
    assert programme["minors_expected"] is True
    assert education.get_programme(store, "ADULT-TALK")["minors_expected"] is False
    with pytest.raises(NotFoundError):
        education.get_programme(store, "GHOST")
    assert ops.domain_violations(store) == []


def test_session_staffing_and_venue_rules() -> None:
    store = seeded()
    first = session(store, tank_code="REEF-1")
    assert first["start_time"] == "10:00"
    assert first["end_time"] == "11:00"
    # Educator overlap, role, and independence rules.
    with pytest.raises(ConflictError) as exc:
        session(store, start="10:30")
    assert exc.value.code == "educator_overlap"
    assert session(store, start="11:00")["educator_code"] == "ANA"
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-11", educator_code="DAN")
    assert exc.value.code == "educator_role_required"
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-11", educator_code="EVE")
    assert exc.value.code == "keeper_not_active"
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-11", safeguarding_lead_code="ANA")
    assert exc.value.code == "safeguarding_not_independent"
    # Tank must belong to the exhibit and be active.
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-11", tank_code="RIVER-1")
    assert exc.value.code == "tank_exhibit_mismatch"
    from reefly import tanks

    tanks.set_tank_status(store, ACTOR, "REEF-2", "quarantine", reason="intake")
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-11", tank_code="REEF-2")
    assert exc.value.code == "tank_not_active"
    # Closed/maintenance exhibit refuses sessions.
    exhibits.set_exhibit_status(store, ACTOR, "RIVER", "maintenance", reason="works")
    with pytest.raises(ConflictError) as exc:
        education.schedule_session(
            store,
            ACTOR,
            "REEF-SCHOOL",
            exhibit_code="RIVER",
            session_on="2023-08-11",
            start_time="10:00",
            educator_code="ANA",
            safeguarding_lead_code="BEN",
        )
    assert exc.value.code == "exhibit_not_open"
    # Paused programme takes no new sessions.
    education.set_programme_status(
        store, ACTOR, "ADULT-TALK", "paused", reason="staffing", on="2023-08-01"
    )
    with pytest.raises(ConflictError) as exc:
        session(store, programme="ADULT-TALK", on="2023-08-12")
    assert exc.value.code == "programme_not_active"
    assert ops.domain_violations(store) == []


def test_booking_age_ratio_capacity_waitlist() -> None:
    store = seeded()
    run = session(store)
    with pytest.raises(ConflictError) as exc:
        book(store, run["id"], youngest_age=6)
    assert exc.value.code == "age_out_of_range"
    with pytest.raises(ConflictError) as exc:
        book(store, run["id"], oldest_age=12)
    assert exc.value.code == "age_out_of_range"
    with pytest.raises(ConflictError) as exc:
        book(store, run["id"], children=17, adults=2)  # needs 3 adults at 1:8
    assert exc.value.code == "ratio_not_met"
    with pytest.raises(ValidationError):
        book(store, run["id"], youngest_age=None, oldest_age=None)
    first = book(store, run["id"])  # 18 of 30 places
    assert first["status"] == "booked"
    assert first["fee_cents"] == 18 * 500
    second = book(store, run["id"], group="Oak School", children=8, adults=1)
    assert second["status"] == "booked"  # 27 of 30
    waiting = book(store, run["id"], group="Pine School", children=8, adults=1)
    assert waiting["status"] == "waitlisted"
    assert waiting["fee_cents"] == 0
    with pytest.raises(ConflictError) as exc:
        book(
            store,
            run["id"],
            group="No Wait",
            children=8,
            adults=1,
            allow_waitlist=False,
        )
    assert exc.value.code == "session_full"
    enriched = education.get_session(store, run["id"])
    assert enriched["booked_party"] == 27
    assert enriched["waitlisted_groups"] == 1
    assert enriched["ratio_met"] is True
    # Cancelling frees places and promotes the waitlist in order.
    education.cancel_booking(store, ACTOR, second["id"], reason="trip cancelled")
    promoted = education.get_booking(store, waiting["id"])
    assert promoted["status"] == "booked"
    assert promoted["fee_cents"] == 9 * 500
    assert ops.domain_violations(store) == []


def test_adult_and_family_booking_shape() -> None:
    store = seeded()
    run = session(store, programme="ADULT-TALK", start="19:00")
    with pytest.raises(ValidationError):
        education.book_group(
            store,
            ACTOR,
            run["id"],
            group_name="Kids",
            children=2,
            adults=1,
            youngest_age=9,
            oldest_age=10,
            booked_on="2023-08-01",
        )
    booking = education.book_group(
        store,
        ACTOR,
        run["id"],
        group_name="Book club",
        adults=6,
        booked_on="2023-08-01",
    )
    assert booking["fee_cents"] == 6 * 1200
    assert booking["youngest_age"] is None
    assert ops.domain_violations(store) == []


def test_check_in_safeguarding_and_completion_flow() -> None:
    store = seeded()
    run = education.schedule_session(
        store,
        ACTOR,
        "REEF-SCHOOL",
        exhibit_code="REEF",
        session_on=DAY,
        start_time="10:00",
        educator_code="ANA",
    )
    first = book(store, run["id"])
    second = book(store, run["id"], group="Oak School", children=8, adults=1)
    # Minors booked but no safeguarding lead yet.
    with pytest.raises(ConflictError) as exc:
        education.check_in_session(store, ACTOR, run["id"], on=DAY)
    assert exc.value.code == "safeguarding_missing"
    education.assign_session_staff(
        store, ACTOR, run["id"], safeguarding_lead_code="BEN"
    )
    with pytest.raises(ValidationError):
        education.check_in_session(store, ACTOR, run["id"], on="2023-08-09")
    checked = education.check_in_session(store, ACTOR, run["id"], on=DAY)
    assert checked["status"] == "checked-in"
    with pytest.raises(ConflictError):
        education.record_feedback(store, ACTOR, run["id"], score=5, on=DAY)
    education.check_in_booking(store, ACTOR, first["id"])
    with pytest.raises(ValidationError) as exc:
        education.record_attendance(
            store, ACTOR, first["id"], attended_children=17, attended_adults=2
        )
    assert exc.value.code == "attendance_exceeds_booked"
    # Completion waits for attendance on checked-in bookings.
    with pytest.raises(ConflictError) as exc:
        education.complete_session(store, ACTOR, run["id"], on=DAY)
    assert exc.value.code == "attendance_missing"
    education.record_attendance(
        store, ACTOR, first["id"], attended_children=15, attended_adults=2
    )
    completed = education.complete_session(store, ACTOR, run["id"], on=DAY)
    assert completed["status"] == "completed"
    assert completed["attendance_children"] == 15
    assert completed["attendance_adults"] == 2
    # The group that never checked in is a no-show with no fee.
    assert education.get_booking(store, second["id"])["status"] == "no-show"
    assert education.get_booking(store, second["id"])["fee_cents"] == 0
    assert education.get_booking(store, first["id"])["status"] == "completed"
    feedback = education.record_feedback(
        store, ACTOR, run["id"], score=5, comment="loved the reef", on=DAY
    )
    assert feedback["feedback_mean"] == 5.0
    education.record_feedback(store, ACTOR, run["id"], score=3, on=DAY)
    assert education.get_session(store, run["id"])["feedback_mean"] == 4.0
    assert ops.domain_violations(store) == []


def test_no_show_promotes_and_cancel_session() -> None:
    store = seeded()
    run = session(store)
    first = book(store, run["id"], children=24, adults=3)  # 27 of 30
    waiting = book(store, run["id"], group="Oak School", children=8, adults=1)
    assert waiting["status"] == "waitlisted"
    education.mark_no_show(store, ACTOR, first["id"])
    assert education.get_booking(store, waiting["id"])["status"] == "booked"
    cancelled = education.cancel_session(
        store, ACTOR, run["id"], reason="gallery flood", on="2023-08-09"
    )
    assert cancelled["status"] == "cancelled"
    assert education.get_booking(store, waiting["id"])["status"] == "cancelled"
    assert education.get_booking(store, waiting["id"])["fee_cents"] == 0
    with pytest.raises(ConflictError):
        book(store, run["id"], group="Late", children=8, adults=1)
    assert ops.domain_violations(store) == []


def test_retire_programme_cancels_future_sessions() -> None:
    store = seeded()
    future = session(store, on="2023-09-01")
    booking = book(store, future["id"], booked_on="2023-08-01")
    education.set_programme_status(
        store, ACTOR, "REEF-SCHOOL", "retired", reason="replaced", on="2023-08-15"
    )
    assert education.get_session(store, future["id"])["status"] == "cancelled"
    assert education.get_booking(store, booking["id"])["status"] == "cancelled"
    with pytest.raises(ConflictError):
        education.set_programme_status(
            store, ACTOR, "REEF-SCHOOL", "active", reason="back", on="2023-08-16"
        )
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = seeded()
    # Completed session with feedback.
    done = session(store, on="2023-08-03")
    booking = book(store, done["id"], booked_on="2023-07-20")
    education.check_in_session(store, ACTOR, done["id"], on="2023-08-03")
    education.check_in_booking(store, ACTOR, booking["id"])
    education.record_attendance(
        store, ACTOR, booking["id"], attended_children=16, attended_adults=2
    )
    education.complete_session(store, ACTOR, done["id"], on="2023-08-03")
    education.record_feedback(store, ACTOR, done["id"], score=4, on="2023-08-04")
    # Upcoming unfilled, unstaffed session.
    bare = education.schedule_session(
        store,
        ACTOR,
        "REEF-SCHOOL",
        exhibit_code="REEF",
        session_on="2023-08-12",
        start_time="10:00",
    )
    book(store, bare["id"], children=8, adults=1, booked_on="2023-08-05")
    # Past session never completed.
    stale = session(store, on="2023-08-05", start="13:00")
    due = education.due_education(store, as_of=DAY)
    kinds = {(row["session_id"], row["kind"]) for row in due}
    assert (bare["id"], "educator-missing") in kinds
    assert (bare["id"], "safeguarding-missing") in kinds
    assert (bare["id"], "session-unfilled") in kinds
    assert (stale["id"], "session-overdue") in kinds
    report = education.education_report(store, as_of=DAY, days=90)
    assert report["completed_sessions"] == 1
    assert report["attendance"] == 18
    assert report["fill_percent"] == 60.0
    assert report["fees_cents"] >= 18 * 500
    by_programme = {row["programme_code"]: row for row in report["by_programme"]}
    assert by_programme["REEF-SCHOOL"]["attendance"] == 18
    assert by_programme["REEF-SCHOOL"]["feedback_mean"] == 4.0
    by_audience = {row["audience"]: row for row in report["by_audience"]}
    assert by_audience["school"]["feedback_mean"] == 4.0
    assert report["due"] == len(due)
    assert ops.domain_violations(store) == []


def test_cli_education(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*args: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *args])

    assert run("exhibit", "create", "REEF", "--name", "Reef Gallery") == 0
    assert run("keeper", "create", "ANA", "--name", "Ana", "--role", "educator") == 0
    assert (
        run("keeper", "create", "BEN", "--name", "Ben", "--role", "senior-keeper") == 0
    )
    assert (
        run(
            "education",
            "programme-create",
            "REEF-SCHOOL",
            "--name",
            "Reef explorers",
            "--audience",
            "school",
            "--age-min",
            "7",
            "--age-max",
            "11",
            "--capacity",
            "30",
            "--duration-minutes",
            "60",
            "--fee-cents",
            "500",
        )
        == 0
    )
    assert "REEF-SCHOOL" in capsys.readouterr().out
    assert run("education", "programmes", "--audience", "school") == 0
    assert (
        run(
            "education",
            "session-schedule",
            "REEF-SCHOOL",
            "--exhibit",
            "REEF",
            "--on",
            DAY,
            "--start-time",
            "10:00",
            "--educator",
            "ANA",
            "--safeguarding-lead",
            "BEN",
        )
        == 0
    )
    assert (
        run(
            "education",
            "book",
            "1",
            "--group",
            "Elm School",
            "--children",
            "16",
            "--adults",
            "2",
            "--youngest-age",
            "8",
            "--oldest-age",
            "10",
            "--booked-on",
            "2023-08-01",
        )
        == 0
    )
    assert "booked" in capsys.readouterr().out
    assert run("education", "sessions", "--programme", "REEF-SCHOOL") == 0
    assert run("education", "session-show", "1") == 0
    assert run("education", "bookings", "--session", "1") == 0
    assert run("education", "session-check-in", "1", "--on", DAY) == 0
    assert run("education", "booking-check-in", "1") == 0
    assert (
        run(
            "education",
            "booking-attend",
            "1",
            "--attended-children",
            "15",
            "--attended-adults",
            "2",
        )
        == 0
    )
    assert run("education", "session-complete", "1", "--on", DAY) == 0
    assert run("education", "feedback", "1", "--score", "5", "--on", DAY) == 0
    assert run("education", "due", "--as-of", DAY) == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "education",
                "report",
                "--as-of",
                DAY,
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["completed_sessions"] == 1
    assert payload["attendance"] == 17
    assert payload["by_audience"][0]["feedback_mean"] == 5.0
    assert run("education", "programme-show", "GHOST") == 1
    capsys.readouterr()
