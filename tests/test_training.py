"""Training: behaviours, plans, criterion progression, welfare caps."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import feeding, keepers, specimens, training
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    seed_species(
        store,
        code="GOBY",
        common_name="Goby",
        scientific_name="Gobiodon okinawae",
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="GOBY-1",
        species_code="GOBY",
        tank_code="REEF-1",
        quantity=1,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="educator")
    feeding.create_feed(
        store, ACTOR, code="PELLET", name="Pellet", kind="pellet", stock_grams=1000
    )
    training.create_behavior(
        store,
        ACTOR,
        code="STATION",
        name="Stationing",
        category="husbandry",
        species_code="CLOWN",
        cue="target stick",
        difficulty=2,
    )
    training.create_behavior(
        store, ACTOR, code="RECALL", name="Recall", category="safety"
    )
    return store


def plan(store, code="PLAN-1", **overrides):
    kwargs = {
        "code": code,
        "specimen_code": "CLOWNS-1",
        "behavior_code": "STATION",
        "trainer_code": "ANA",
        "steps": ["Target", "Hold"],
        "started_on": DAY,
    }
    kwargs.update(overrides)
    return training.create_plan(store, ACTOR, **kwargs)


def session(store, code="PLAN-1", on=DAY, successes=9, **overrides):
    kwargs = {"session_on": on, "trials": 10, "successes": successes}
    kwargs.update(overrides)
    return training.record_session(store, ACTOR, code, **kwargs)


def test_behavior_catalogue_and_species_scope():
    store = seeded()
    assert training.get_behavior(store, "STATION")["live_plans"] == 0
    assert [b["code"] for b in training.list_behaviors(store, species_code="GOBY")] == [
        "RECALL"
    ]
    with pytest.raises(ConflictError) as exc:
        training.create_behavior(
            store, ACTOR, code="STATION", name="Again", category="husbandry"
        )
    assert exc.value.code == "duplicate"
    with pytest.raises(NotFoundError):
        training.create_behavior(
            store,
            ACTOR,
            code="NEW-1",
            name="New",
            category="medical",
            species_code="NOPE",
        )
    with pytest.raises(ValidationError):
        training.create_behavior(
            store, ACTOR, code="NEW-1", name="New", category="party"
        )


def test_plan_creation_rules():
    store = seeded()
    created = plan(store)
    assert created["current_step_title"] == "Target"
    assert created["total_steps"] == 2
    assert created["due"] is True
    with pytest.raises(ConflictError) as exc:
        plan(store, code="PLAN-2")
    assert exc.value.code == "duplicate_plan"
    with pytest.raises(ConflictError) as exc:
        plan(store, code="PLAN-3", specimen_code="GOBY-1")
    assert exc.value.code == "species_mismatch"
    with pytest.raises(ConflictError) as exc:
        plan(
            store,
            code="PLAN-4",
            behavior_code="RECALL",
            specimen_code="GOBY-1",
            trainer_code="EVE",
        )
    assert exc.value.code == "trainer_role"
    with pytest.raises(ValidationError) as exc:
        plan(
            store,
            code="PLAN-5",
            behavior_code="RECALL",
            specimen_code="GOBY-1",
            steps=["Same", "same"],
        )
    assert exc.value.code == "duplicate_step"


def test_quarantine_specimen_cannot_train():
    store = seeded()
    seed_tank(store, code="QT-1", name="Quarantine", status="quarantine")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-2",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        quarantine_days=14,
    )
    with pytest.raises(ConflictError) as exc:
        plan(store, code="PLAN-Q", specimen_code="CLOWNS-2")
    assert exc.value.code == "specimen_not_resident"


def test_progression_is_earned_over_consecutive_sessions():
    store = seeded()
    plan(store)
    assert session(store, on="2023-08-03")["step_passed"] is False
    # A below-criterion session breaks the streak.
    session(store, on="2023-08-05", successes=5)
    session(store, on="2023-08-07")
    assert session(store, on="2023-08-09")["step_passed"] is False
    passed = session(store, on="2023-08-11")
    assert passed["step_passed"] is True
    current = training.get_plan(store, "PLAN-1", as_of="2023-08-11")
    assert current["current_step_title"] == "Hold"
    assert current["progress_percent"] == 50.0
    assert current["next_due_on"] == "2023-08-13"
    # Master the final step.
    session(store, on="2023-08-13")
    session(store, on="2023-08-15")
    final = session(store, on="2023-08-17")
    assert final["mastered"] is True
    assert training.get_plan(store, "PLAN-1")["status"] == "mastered"
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-19")
    assert exc.value.code == "plan_not_active"
    # A mastered specimen may start the behaviour again.
    assert plan(store, code="PLAN-2", started_on="2023-08-20")["status"] == "active"


def test_reward_stock_and_outcome_rules():
    store = seeded()
    plan(store)
    row = session(store, reward_feed_code="PELLET", reward_grams=25, successes=8)
    assert row["success_percent"] == 80.0
    assert feeding.get_feed(store, "PELLET")["stock_grams"] == 975
    with pytest.raises(ValidationError) as exc:
        session(
            store,
            on="2023-08-04",
            outcome="refused",
            trials=0,
            successes=0,
            reward_feed_code="PELLET",
            reward_grams=10,
        )
    assert exc.value.code == "reward_outcome"
    feeding.create_feed(
        store, ACTOR, code="SMALL", name="Small", kind="gel", stock_grams=10
    )
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-04", reward_feed_code="SMALL", reward_grams=50)
    assert exc.value.code == "insufficient_feed"
    feeding.create_feed(
        store,
        ACTOR,
        code="OLD",
        name="Old flakes",
        kind="flake",
        stock_grams=100,
        expires_on="2023-08-01",
    )
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-04", reward_feed_code="OLD", reward_grams=10)
    assert exc.value.code == "feed_expired"
    # Failed sessions rolled back: no stock moved, no rows added.
    assert feeding.get_feed(store, "PELLET")["stock_grams"] == 975
    assert len(training.list_sessions(store, plan_code="PLAN-1")) == 1


def test_daily_welfare_caps_and_clashes():
    store = seeded()
    plan(store)
    plan(
        store,
        code="PLAN-2",
        behavior_code="RECALL",
        trainer_code="BEN",
        steps=["Come"],
    )
    session(store, start_time="09:00", duration_minutes=30)
    with pytest.raises(ConflictError) as exc:
        session(store, code="PLAN-2", start_time="09:15", duration_minutes=10)
    assert exc.value.code == "specimen_clash"
    session(store, code="PLAN-2", start_time="10:00", duration_minutes=30)
    session(store, start_time="11:00", duration_minutes=30)
    # Three sessions and ninety minutes used: both caps now bite.
    with pytest.raises(ConflictError) as exc:
        session(store, start_time="12:00", duration_minutes=1)
    assert exc.value.code == "daily_session_cap"
    with pytest.raises(ConflictError) as exc:
        session(store, on="2023-08-04", duration_minutes=91)
    assert exc.value.code == "invalid_number" or exc.value.code == "daily_minutes_cap"


def test_trainer_clash_across_specimens():
    store = seeded()
    plan(store)
    plan(
        store,
        code="PLAN-2",
        specimen_code="GOBY-1",
        behavior_code="RECALL",
        steps=["Come"],
    )
    session(store, start_time="09:00", duration_minutes=30)
    with pytest.raises(ConflictError) as exc:
        session(store, code="PLAN-2", start_time="09:10", duration_minutes=10)
    assert exc.value.code == "trainer_clash"
    # Abutting sessions do not clash.
    ok = session(store, code="PLAN-2", start_time="09:30", duration_minutes=10)
    assert ok["outcome"] == "completed"


def test_review_flag_and_decisions():
    store = seeded()
    plan(store)
    for day in ("2023-08-03", "2023-08-05"):
        session(store, on=day, successes=4)
    flagged = session(store, on="2023-08-07", successes=3)
    assert flagged["needs_review"] is True
    current = training.get_plan(store, "PLAN-1")
    assert current["needs_review"] == 1
    assert "under 50%" in current["review_reason"]
    assert [p["code"] for p in training.list_plans(store, needs_review=True)] == [
        "PLAN-1"
    ]
    with pytest.raises(ConflictError) as exc:
        training.review_plan(
            store, ACTOR, "PLAN-1", decision="regress", reason="too hard"
        )
    assert exc.value.code == "cannot_regress"
    reviewed = training.review_plan(
        store,
        ACTOR,
        "PLAN-1",
        decision="continue",
        reason="smaller approximations",
        on="2023-08-08",
    )
    assert reviewed["needs_review"] == 0
    with pytest.raises(ConflictError) as exc:
        training.review_plan(
            store, ACTOR, "PLAN-1", decision="continue", reason="again"
        )
    assert exc.value.code == "no_review_needed"


def test_regress_from_second_step():
    store = seeded()
    plan(store, sessions_to_advance=1)
    session(store, on="2023-08-03")
    assert training.get_plan(store, "PLAN-1")["current_step"] == 2
    for day in ("2023-08-05", "2023-08-07", "2023-08-09"):
        session(store, on=day, successes=2)
    reviewed = training.review_plan(
        store, ACTOR, "PLAN-1", decision="regress", reason="hold too long"
    )
    assert reviewed["current_step"] == 1
    assert reviewed["current_step_title"] == "Target"
    assert reviewed["passed_steps"] == 0


def test_pause_resume_end_and_assign():
    store = seeded()
    plan(store)
    paused = training.set_plan_status(
        store, ACTOR, "PLAN-1", "paused", reason="moulting"
    )
    assert paused["status"] == "paused"
    with pytest.raises(ConflictError) as exc:
        session(store)
    assert exc.value.code == "plan_not_active"
    assigned = training.assign_trainer(
        store, ACTOR, "PLAN-1", "BEN", reason="Ana on leave"
    )
    assert assigned["trainer_code"] == "BEN"
    resumed = training.set_plan_status(
        store, ACTOR, "PLAN-1", "active", on="2023-08-10"
    )
    assert resumed["next_due_on"] == "2023-08-10"
    with pytest.raises(ValidationError) as exc:
        training.set_plan_status(store, ACTOR, "PLAN-1", "mastered")
    assert exc.value.code == "invalid_transition"
    with pytest.raises(ValidationError) as exc:
        training.set_plan_status(store, ACTOR, "PLAN-1", "ended")
    assert exc.value.code == "reason_required"
    ended = training.set_plan_status(
        store, ACTOR, "PLAN-1", "ended", reason="behaviour no longer needed"
    )
    assert ended["status"] == "ended"
    with pytest.raises(ConflictError):
        training.set_plan_status(store, ACTOR, "PLAN-1", "active")


def test_retire_behavior_blocked_by_live_plans():
    store = seeded()
    plan(store)
    with pytest.raises(ConflictError) as exc:
        training.retire_behavior(store, ACTOR, "STATION")
    assert exc.value.code == "behavior_in_use"
    training.set_plan_status(store, ACTOR, "PLAN-1", "ended", reason="done")
    retired = training.retire_behavior(store, ACTOR, "STATION", reason="superseded")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError) as exc:
        plan(store, code="PLAN-9")
    assert exc.value.code == "behavior_retired"


def test_due_and_report():
    store = seeded()
    plan(store)
    plan(
        store,
        code="PLAN-2",
        specimen_code="GOBY-1",
        behavior_code="RECALL",
        trainer_code="BEN",
        steps=["Come"],
        session_interval_days=7,
    )
    session(store, on="2023-08-03", reward_feed_code="PELLET", reward_grams=30)
    session(
        store,
        code="PLAN-2",
        on="2023-08-04",
        successes=6,
        trainer_code="ANA",
        start_time="11:00",
    )
    due = training.due_plans(store, as_of="2023-08-06")
    assert [p["code"] for p in due] == ["PLAN-1"]
    assert due[0]["overdue_days"] == 1
    report = training.training_report(store, as_of="2023-08-06", days=7)
    assert report["plans_by_status"] == {"active": 2}
    assert report["specimens_in_training"] == 2
    assert report["sessions_in_window"] == 2
    assert report["success_percent"] == 75.0
    assert report["reward_grams_in_window"] == 30
    assert report["reward_by_feed"][0]["feed_code"] == "PELLET"
    assert report["trainer_consistency_percent"] == 50.0
    assert report["overdue_plans"] == 1


def test_session_validation():
    store = seeded()
    plan(store)
    with pytest.raises(ValidationError) as exc:
        session(store, trials=5, successes=6)
    assert exc.value.code == "invalid_trials"
    with pytest.raises(ValidationError):
        session(store, trials=0, successes=0)
    with pytest.raises(ValidationError) as exc:
        session(store, on="2023-08-01")
    assert exc.value.code == "date_order"
    with pytest.raises(ValidationError):
        session(store, start_time="23:50", duration_minutes=20)
    aborted = session(
        store, outcome="aborted", trials=3, successes=1, start_time="12:00"
    )
    assert aborted["success_percent"] == 33.3
    refused = session(
        store,
        on="2023-08-04",
        outcome="refused",
        trials=0,
        successes=0,
    )
    assert refused["success_percent"] is None


def test_training_cli(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef",
                "--visitor-capacity",
                "100",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "tank",
                "create",
                "REEF-1",
                "--exhibit",
                "REEF",
                "--name",
                "Tank",
                "--volume-litres",
                "10000",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "23",
                "--temp-max-c",
                "27",
                "--bioload-capacity-kg",
                "100",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "species",
                "create",
                "CLOWN",
                "--common-name",
                "Clownfish",
                "--scientific-name",
                "Amphiprion ocellaris",
                "--salinity-class",
                "marine",
                "--temp-min-c",
                "24",
                "--temp-max-c",
                "26",
                "--ph-min",
                "7.9",
                "--ph-max",
                "8.4",
                "--salinity-min-ppt",
                "30",
                "--salinity-max-ppt",
                "36",
                "--diet",
                "omnivore",
                "--temperament",
                "peaceful",
                "--adult-size-cm",
                "11",
                "--min-group-size",
                "1",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "specimen",
                "create",
                "CLOWN-1",
                "--species",
                "CLOWN",
                "--tank",
                "REEF-1",
            ]
        )
        == 0
    )
    assert (
        main(base + ["keeper", "create", "ANA", "--name", "Ana", "--role", "keeper"])
        == 0
    )
    assert (
        main(
            base
            + [
                "training",
                "behavior-create",
                "STATION",
                "--name",
                "Stationing",
                "--category",
                "husbandry",
                "--species",
                "CLOWN",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "training",
                "plan-create",
                "PLAN-1",
                "--specimen",
                "CLOWN-1",
                "--behavior",
                "STATION",
                "--trainer",
                "ANA",
                "--step",
                "Target",
                "--step",
                "Hold",
                "--started-on",
                DAY,
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "training",
                "session-record",
                "PLAN-1",
                "--on",
                DAY,
                "--trials",
                "10",
                "--successes",
                "9",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert '"success_percent": 90.0' in out
    assert main(base + ["training", "plans", "--status", "active"]) == 0
    assert main(base + ["training", "due", "--as-of", "2023-08-10"]) == 0
    assert main(base + ["training", "report", "--as-of", "2023-08-10"]) == 0
    assert main(base + ["training", "show", "NOPE"]) == 1


def test_migration_32_tables_exist():
    store = make_store()
    assert store.schema_version() >= 32
    for table in (
        "training_behaviors",
        "training_plans",
        "training_steps",
        "training_sessions",
    ):
        assert store.table_exists(table)
