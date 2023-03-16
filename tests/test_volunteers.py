"""Volunteers: checks, eligibility, rostering, hours, recognition."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import cli, events, keepers, volunteers
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2026-08-03"  # a Monday
FAR = "2027-08-01"


def seeded():
    store = make_store()
    seed_exhibit(store)
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben Keeper")
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana Keeper")
    events.create_event(
        store,
        ACTOR,
        code="FEED-1",
        title="Reef feeding",
        kind="feeding-show",
        event_date=DAY,
        start_time="11:00",
        duration_minutes=45,
        exhibit_code="REEF",
        presenter="Ben",
    )
    return store


def add_volunteer(
    store, code="VOL-1", role="guide", *, activate=True, expires=FAR, **overrides
):
    volunteers.create_volunteer(
        store,
        ACTOR,
        code=code,
        name=f"Volunteer {code}",
        role=role,
        joined_on="2026-07-01",
        **overrides,
    )
    for kind in volunteers.requirements_for(role):
        volunteers.record_check(
            store,
            ACTOR,
            code,
            kind=kind,
            completed_on="2026-07-15",
            expires_on=None if kind == "induction" else expires,
            reference=f"REF-{kind}",
        )
    if activate:
        volunteers.set_volunteer_status(store, ACTOR, code, "active", on="2026-07-20")
    return volunteers.get_volunteer(store, code, as_of=DAY)


def roster(store, code="VOL-1", **overrides):
    kwargs = {
        "supervisor_keeper_code": "BEN",
        "shift_date": DAY,
        "start_time": "09:00",
        "end_time": "13:00",
        "exhibit_code": "REEF",
    }
    kwargs.update(overrides)
    return volunteers.roster_shift(store, ACTOR, code, **kwargs)


def test_activation_requires_core_and_role_checks():
    store = seeded()
    volunteers.create_volunteer(
        store,
        ACTOR,
        code="DIVER-1",
        name="Dana Diver",
        role="diver",
        joined_on="2026-07-01",
    )
    with pytest.raises(ConflictError, match="cannot be activated"):
        volunteers.set_volunteer_status(
            store, ACTOR, "DIVER-1", "active", on="2026-07-20"
        )
    for kind in ("induction", "safeguarding", "background-check"):
        volunteers.record_check(
            store,
            ACTOR,
            "DIVER-1",
            kind=kind,
            completed_on="2026-07-15",
            expires_on=None if kind == "induction" else FAR,
        )
    # Core checks alone are not enough for a diver.
    with pytest.raises(ConflictError, match="dive-cert"):
        volunteers.set_volunteer_status(
            store, ACTOR, "DIVER-1", "active", on="2026-07-20"
        )
    for kind in ("dive-cert", "first-aid"):
        volunteers.record_check(
            store,
            ACTOR,
            "DIVER-1",
            kind=kind,
            completed_on="2026-07-16",
            expires_on=FAR,
        )
    volunteer = volunteers.set_volunteer_status(
        store, ACTOR, "DIVER-1", "active", on="2026-07-20"
    )
    assert volunteer["status"] == "active"
    assert volunteer["eligible"] is True
    summary = {c["kind"]: c for c in volunteer["checks"]}
    assert summary["dive-cert"]["state"] == "valid"
    assert summary["food-hygiene"]["state"] == "not-held"
    with pytest.raises(ConflictError, match="already active"):
        volunteers.set_volunteer_status(store, ACTOR, "DIVER-1", "active")
    with pytest.raises(NotFoundError):
        volunteers.get_volunteer(store, "NOPE-1")
    with pytest.raises(ConflictError, match="already exists"):
        volunteers.create_volunteer(store, ACTOR, code="DIVER-1", name="Copy")
    with pytest.raises(ValidationError, match="valid address"):
        volunteers.create_volunteer(
            store, ACTOR, code="VOL-X", name="Bad Email", email="nope"
        )


def test_check_record_rules_and_failed_check_suspends():
    store = seeded()
    add_volunteer(store)
    with pytest.raises(ValidationError, match="does not expire"):
        volunteers.record_check(
            store,
            ACTOR,
            "VOL-1",
            kind="induction",
            completed_on="2026-07-15",
            expires_on=FAR,
        )
    with pytest.raises(ValidationError, match="needs an expiry"):
        volunteers.record_check(
            store,
            ACTOR,
            "VOL-1",
            kind="first-aid",
            completed_on="2026-07-15",
        )
    with pytest.raises(ValidationError, match="after completed_on"):
        volunteers.record_check(
            store,
            ACTOR,
            "VOL-1",
            kind="first-aid",
            completed_on="2026-07-15",
            expires_on="2026-07-15",
        )
    failed = volunteers.record_check(
        store,
        ACTOR,
        "VOL-1",
        kind="safeguarding",
        outcome="failed",
        completed_on="2026-08-01",
    )
    assert failed["volunteer_suspended"] is True
    assert volunteers.get_volunteer(store, "VOL-1")["status"] == "suspended"
    # Suspended volunteers cannot be rostered.
    with pytest.raises(ConflictError, match="suspended"):
        roster(store)
    # Reinstatement needs a reason, then works because the earlier
    # passed safeguarding check is still the latest passed record.
    with pytest.raises(ValidationError, match="needs a reason"):
        volunteers.set_volunteer_status(store, ACTOR, "VOL-1", "active")
    volunteers.set_volunteer_status(
        store,
        ACTOR,
        "VOL-1",
        "active",
        reason="failure was a paperwork error, rechecked",
        on=DAY,
    )
    assert roster(store)["status"] == "rostered"
    assert len(volunteers.list_checks(store, "VOL-1")) == 4


def test_rostering_eligibility_on_shift_date():
    store = seeded()
    # Safeguarding expires before the shift date: blocked today.
    add_volunteer(store, expires="2026-08-01")
    with pytest.raises(ConflictError, match="expired on 2026-08-01"):
        roster(store)
    # Renewing the expiring checks unblocks the same shift.
    for kind in ("safeguarding", "background-check"):
        volunteers.record_check(
            store,
            ACTOR,
            "VOL-1",
            kind=kind,
            completed_on="2026-08-02",
            expires_on=FAR,
        )
    assert roster(store)["status"] == "rostered"
    # A guide cannot cover a diver shift without diver checks.
    with pytest.raises(ConflictError, match="dive-cert"):
        roster(
            store,
            shift_date="2026-08-04",
            role="diver",
            start_time="09:00",
            end_time="11:00",
        )
    expiring = volunteers.expiring_checks(store, within_days=400, as_of=DAY)
    assert expiring  # renewed checks expire within the wide window
    assert all("days_until_expiry" in row for row in expiring)
    # Inactive volunteers cannot be rostered either.
    volunteers.set_volunteer_status(
        store, ACTOR, "VOL-1", "inactive", reason="away for a term"
    )
    with pytest.raises(ConflictError, match="inactive"):
        roster(store, shift_date="2026-08-05")


def test_shift_clash_weekly_cap_and_supervisor():
    store = seeded()
    add_volunteer(store, max_weekly_hours=10)
    roster(store)
    with pytest.raises(ConflictError, match="already has shift"):
        roster(store, start_time="12:00", end_time="14:00")
    # Back-to-back is fine, but the week cap bites at 10 hours.
    roster(store, start_time="13:00", end_time="16:00")
    with pytest.raises(ConflictError, match="hour cap"):
        roster(
            store,
            shift_date="2026-08-04",
            start_time="09:00",
            end_time="13:00",
        )
    roster(
        store,
        shift_date="2026-08-04",
        start_time="09:00",
        end_time="12:00",
    )
    # Supervisor must exist and be active.
    keepers.set_keeper_status(store, ACTOR, "ANA", "on-leave")
    add_volunteer(store, code="VOL-2")
    with pytest.raises(ConflictError, match="cannot supervise"):
        roster(
            store,
            code="VOL-2",
            supervisor_keeper_code="ANA",
            start_time="09:00",
            end_time="10:00",
        )
    with pytest.raises(ValidationError, match="exhibit, an event"):
        roster(
            store, code="VOL-2", exhibit_code=None, start_time="09:00", end_time="10:00"
        )
    with pytest.raises(ValidationError, match="after start_time"):
        roster(store, code="VOL-2", start_time="10:00", end_time="09:00")


def test_event_shift_rules():
    store = seeded()
    add_volunteer(store)
    shift = roster(
        store,
        exhibit_code=None,
        event_code="FEED-1",
        start_time="10:30",
        end_time="12:00",
    )
    assert shift["event_code"] == "FEED-1"
    with pytest.raises(ConflictError, match="runs on"):
        roster(
            store,
            shift_date="2026-08-04",
            exhibit_code=None,
            event_code="FEED-1",
            start_time="10:30",
            end_time="12:00",
        )
    add_volunteer(store, code="VOL-2")
    with pytest.raises(ConflictError, match="does not overlap"):
        roster(
            store,
            code="VOL-2",
            exhibit_code=None,
            event_code="FEED-1",
            start_time="15:00",
            end_time="17:00",
        )
    events.cancel_event(store, ACTOR, "FEED-1", reason="tank closed")
    with pytest.raises(ConflictError, match="cancelled"):
        roster(
            store,
            code="VOL-2",
            exhibit_code=None,
            event_code="FEED-1",
            start_time="10:30",
            end_time="12:00",
        )


def test_shift_needs_fill_and_cancel():
    store = seeded()
    add_volunteer(store)
    add_volunteer(store, code="VOL-2")
    add_volunteer(store, code="VOL-3")
    need = volunteers.create_need(
        store,
        ACTOR,
        code="NEED-1",
        role="guide",
        supervisor_keeper_code="BEN",
        shift_date=DAY,
        start_time="09:00",
        end_time="13:00",
        exhibit_code="REEF",
        slots=2,
    )
    assert need["unfilled"] == 2
    roster(store, need_code="NEED-1")
    with pytest.raises(ConflictError, match="does not match need"):
        roster(
            store,
            code="VOL-2",
            need_code="NEED-1",
            start_time="10:00",
            end_time="13:00",
        )
    roster(store, code="VOL-2", need_code="NEED-1")
    assert volunteers.get_need(store, "NEED-1")["unfilled"] == 0
    with pytest.raises(ConflictError, match="already filled"):
        roster(store, code="VOL-3", need_code="NEED-1")
    assert volunteers.list_needs(store, unfilled_only=True) == []
    volunteers.create_need(
        store,
        ACTOR,
        code="NEED-2",
        role="guide",
        supervisor_keeper_code="BEN",
        shift_date="2026-08-04",
        start_time="09:00",
        end_time="13:00",
        exhibit_code="REEF",
        slots=1,
    )
    roster(
        store,
        code="VOL-3",
        need_code="NEED-2",
        shift_date="2026-08-04",
    )
    cancelled = volunteers.cancel_need(
        store, ACTOR, "NEED-2", reason="gallery closed that day"
    )
    assert cancelled["shifts_released"] == 1
    shifts = volunteers.list_shifts(store, volunteer_code="VOL-3")
    assert shifts[0]["status"] == "cancelled"
    with pytest.raises(NotFoundError):
        volunteers.get_need(store, "NOPE-1")


def test_hours_recognition_and_report():
    store = seeded()
    add_volunteer(store)
    add_volunteer(store, code="VOL-2", role="educator")
    # 13 four-hour shifts across weeks = 52 hours, past the first
    # milestone. Dates step a week apart to stay under the cap.
    from datetime import date, timedelta

    first = date(2026, 8, 3)
    for week in range(13):
        day = (first + timedelta(days=7 * week)).isoformat()
        shift = roster(store, shift_date=day)
        done = volunteers.complete_shift(store, ACTOR, shift["id"])
    assert done["volunteer_total_hours"] == 52.0
    assert done["pending_recognitions"] == [50]
    with pytest.raises(ConflictError, match="not earned"):
        volunteers.award_recognition(
            store, ACTOR, "VOL-1", milestone_hours=100, on="2026-11-03"
        )
    with pytest.raises(ValidationError, match="must be one of"):
        volunteers.award_recognition(store, ACTOR, "VOL-1", milestone_hours=75)
    award = volunteers.award_recognition(
        store, ACTOR, "VOL-1", milestone_hours=50, on="2026-11-03"
    )
    assert award["milestone_hours"] == 50
    with pytest.raises(ConflictError, match="already holds"):
        volunteers.award_recognition(store, ACTOR, "VOL-1", milestone_hours=50)
    # Hours cannot exceed the scheduled shift; partial hours are fine.
    shift = roster(store, code="VOL-2")
    with pytest.raises(ValidationError, match="cannot exceed"):
        volunteers.complete_shift(store, ACTOR, shift["id"], hours=5)
    volunteers.complete_shift(store, ACTOR, shift["id"], hours=3.5)
    with pytest.raises(ConflictError, match="cannot be completed"):
        volunteers.complete_shift(store, ACTOR, shift["id"])
    shift = roster(store, code="VOL-2", shift_date="2026-08-04")
    volunteers.no_show_shift(store, ACTOR, shift["id"], reason="ill")
    report = volunteers.volunteer_report(store, as_of=DAY)
    assert report["active_volunteers"] == 2
    assert report["total_hours"] == 55.5
    assert report["hours_by_role"]["guide"] == 52.0
    assert report["hours_by_exhibit"]["REEF"] == 55.5
    assert report["shifts_no_show"] == 1
    assert report["top_volunteers"][0]["code"] == "VOL-1"
    assert len(volunteers.list_recognitions(store)) == 1
    listed = volunteers.list_volunteers(store, eligible_only=True, as_of=DAY)
    assert len(listed) == 2


def test_supervisor_capacity():
    store = seeded()
    for index in range(volunteers.MAX_PER_SUPERVISOR):
        code = f"VOL-{index + 1}"
        add_volunteer(store, code=code)
        roster(store, code=code, start_time="09:00", end_time="11:00")
    add_volunteer(store, code="VOL-9")
    with pytest.raises(ConflictError, match="already has"):
        roster(store, code="VOL-9", start_time="09:00", end_time="11:00")
    # A different time slot under the same supervisor is fine.
    assert (
        roster(store, code="VOL-9", start_time="13:00", end_time="15:00")["status"]
        == "rostered"
    )


def test_cli_volunteer_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*argv):
        assert cli.main([*base, *argv]) == 0
        return capsys.readouterr().out

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef Gallery")
    run("keeper", "create", "BEN", "--name", "Ben Keeper")
    out = run(
        "volunteer",
        "create",
        "VOL-1",
        "--name",
        "Val Guide",
        "--role",
        "guide",
        "--joined-on",
        "2026-07-01",
    )
    assert "applicant" in out
    run(
        "volunteer",
        "check-record",
        "VOL-1",
        "--kind",
        "induction",
        "--completed-on",
        "2026-07-15",
    )
    for kind in ("safeguarding", "background-check"):
        run(
            "volunteer",
            "check-record",
            "VOL-1",
            "--kind",
            kind,
            "--completed-on",
            "2026-07-15",
            "--expires-on",
            FAR,
        )
    assert "safeguarding" in run("volunteer", "checks", "VOL-1")
    run("volunteer", "status", "VOL-1", "active", "--on", "2026-07-20")
    run(
        "volunteer",
        "need-create",
        "NEED-1",
        "--role",
        "guide",
        "--supervisor",
        "BEN",
        "--date",
        DAY,
        "--start-time",
        "09:00",
        "--end-time",
        "13:00",
        "--exhibit",
        "REEF",
        "--slots",
        "1",
    )
    assert "NEED-1" in run("volunteer", "needs", "--unfilled")
    run(
        "volunteer",
        "roster",
        "VOL-1",
        "--supervisor",
        "BEN",
        "--date",
        DAY,
        "--start-time",
        "09:00",
        "--end-time",
        "13:00",
        "--exhibit",
        "REEF",
        "--need",
        "NEED-1",
    )
    assert "VOL-1" in run("volunteer", "shifts", "--on", DAY)
    out = run("volunteer", "shift-complete", "1", "--hours", "4")
    assert "completed" in out
    assert "VOL-1" in run("volunteer", "list", "--eligible", "--as-of", DAY)
    assert "active_volunteers" in run("volunteer", "report", "--as-of", DAY)
    assert "(none)" in run(
        "volunteer",
        "expiring-checks",
        "--within-days",
        "30",
        "--as-of",
        DAY,
    )
