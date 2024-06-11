"""Welfare indicator profiles, assessments and action plans (mig. 55)."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, specimens, welfare
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_live(store) -> None:  # type: ignore[no-untyped-def]
    seed_tank(store)
    seed_species(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
        acquired_on="2026-01-01",
    )
    welfare.create_profile(
        store,
        ACTOR,
        code="CLOWN-W",
        name="Clownfish welfare",
        species_code="CLOWN",
        weights="body-condition=2,appetite=2",
        assessment_interval_days=30,
    )


def assess(store, code: str = "WA-1", **overrides: object) -> dict:  # type: ignore[no-untyped-def]
    kwargs: dict = {
        "code": code,
        "profile_code": "CLOWN-W",
        "assessor_code": "ANA",
        "specimen_code": "CLOWNS-1",
        "body_condition": 5,
        "behaviour": 5,
        "appetite": 5,
        "social_interaction": 5,
        "environment_use": 5,
        "on": "2026-02-01",
    }
    kwargs.update(overrides)
    return welfare.record_indicator_assessment(store, ACTOR, **kwargs)


def test_migration_55_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 55
    for table in (
        "welfare_profiles",
        "welfare_profile_indicators",
        "welfare_indicator_assessments",
        "welfare_action_plans",
    ):
        assert store.table_exists(table)


def test_weight_and_band_math() -> None:
    weights = welfare.parse_indicator_weights("body-condition=2,appetite=2")
    assert weights == {
        "body-condition": 2.0,
        "behaviour": 1.0,
        "appetite": 2.0,
        "social-interaction": 1.0,
        "environment-use": 1.0,
    }
    scores = {indicator: 4 for indicator in welfare.INDICATORS}
    assert welfare.indicator_weighted_score(scores, weights) == 4.0
    scores["body-condition"] = 1
    # (2*1 + 4 + 2*4 + 4 + 4) / 7 = 22/7
    assert welfare.indicator_weighted_score(scores, weights) == 3.14
    assert welfare.indicator_band(3.14, scores) == "concern"
    perfect_but_one = {indicator: 5 for indicator in welfare.INDICATORS}
    perfect_but_one["appetite"] = 1
    assert welfare.indicator_band(4.8, perfect_but_one) == "concern"
    assert welfare.indicator_band(4.2, {i: 5 for i in welfare.INDICATORS}) == "good"
    assert welfare.indicator_band(3.4, {i: 4 for i in welfare.INDICATORS}) == "watch"
    assert welfare.indicator_band(2.6, {i: 3 for i in welfare.INDICATORS}) == "concern"
    assert (
        welfare.indicator_band(2.59, {i: 3 for i in welfare.INDICATORS}) == "critical"
    )
    with pytest.raises(ValidationError) as exc:
        welfare.parse_indicator_weights("luck=2")
    assert exc.value.code == "invalid_weights"
    with pytest.raises(ValidationError):
        welfare.parse_indicator_weights("appetite=0")
    with pytest.raises(ValidationError):
        welfare.parse_indicator_weights("appetite=2,appetite=3")


def test_profile_scope_and_uniqueness() -> None:
    store = make_store()
    seed_live(store)
    with pytest.raises(ConflictError) as exc:
        welfare.create_profile(
            store, ACTOR, code="CLOWN-2", name="Again", species_code="CLOWN"
        )
    assert exc.value.code == "active_profile_exists"
    with pytest.raises(ValidationError) as exc:
        welfare.create_profile(store, ACTOR, code="BOTH-1", name="Both")
    assert exc.value.code == "profile_scope"
    with pytest.raises(ValidationError):
        welfare.create_profile(
            store,
            ACTOR,
            code="BOTH-2",
            name="Both",
            species_code="CLOWN",
            group_label="reef fish",
        )
    group = welfare.create_profile(
        store, ACTOR, code="REEF-W", name="Reef fish", group_label="Reef Fish"
    )
    assert group["species_code"] is None
    with pytest.raises(ConflictError):
        welfare.create_profile(
            store, ACTOR, code="REEF-2", name="Again", group_label="reef fish"
        )
    retired = welfare.retire_profile(store, ACTOR, "CLOWN-W", reason="replaced")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError) as exc:
        assess(store)
    assert exc.value.code == "profile_retired"
    # Retiring frees the species for a successor profile.
    welfare.create_profile(
        store, ACTOR, code="CLOWN-2", name="Clownfish v2", species_code="CLOWN"
    )
    with pytest.raises(NotFoundError) as exc:
        welfare.get_profile(store, "NOPE-1")
    assert exc.value.code == "profile_not_found"


def test_good_assessment_opens_no_plan() -> None:
    store = make_store()
    seed_live(store)
    result = assess(store)
    assert result["weighted_score"] == 5.0
    assert result["band"] == "good"
    assert result["plan_action"] is None
    assert result["action_plan_code"] is None
    assert welfare.list_action_plans(store) == []
    assert ops.domain_violations(store) == []


def test_concern_opens_plan_and_critical_escalates_it() -> None:
    store = make_store()
    seed_live(store)
    concern = assess(
        store,
        body_condition=2,
        behaviour=3,
        appetite=2,
        social_interaction=3,
        environment_use=3,
        plan_owner_code="EVE",
    )
    # (2*2 + 3 + 2*2 + 3 + 3) / 7 = 17/7
    assert concern["weighted_score"] == 2.43
    assert concern["band"] == "critical"
    assert concern["plan_action"] == "created"
    plan = welfare.get_action_plan(store, concern["action_plan_code"])
    assert plan["status"] == "open"
    assert plan["owner_code"] == "EVE"
    assert plan["due_on"] == "2026-02-08"  # critical: 7 days
    assert "body condition" in plan["required_actions"]
    # A second poor assessment extends/escalates the same plan.
    worse = assess(
        store,
        "WA-2",
        body_condition=1,
        behaviour=2,
        appetite=1,
        social_interaction=2,
        environment_use=2,
        on="2026-02-05",
    )
    assert worse["band"] == "critical"
    assert worse["plan_action"] == "escalated"
    assert worse["action_plan_code"] == plan["code"]
    assert len(welfare.list_action_plans(store)) == 1
    plan = welfare.get_action_plan(store, plan["code"], as_of="2026-02-20")
    assert plan["status"] == "escalated"
    assert plan["escalation_count"] == 1
    assert plan["due_on"] == "2026-02-08"  # pulled in, never pushed out
    assert "[2026-02-05 critical]" in plan["required_actions"]
    assert plan["overdue"] is True
    assert plan["days_overdue"] == 12
    assert ops.domain_violations(store) == []


def test_plan_state_machine() -> None:
    store = make_store()
    seed_live(store)
    result = assess(
        store,
        body_condition=3,
        behaviour=3,
        appetite=3,
        social_interaction=3,
        environment_use=3,
    )
    assert result["band"] == "concern"  # 3.0 weighted
    code = result["action_plan_code"]
    plan = welfare.get_action_plan(store, code)
    assert plan["due_on"] == "2026-02-15"  # concern: 14 days
    # Cannot resolve straight from open, nor without an outcome.
    with pytest.raises(ConflictError) as exc:
        welfare.set_action_plan_status(
            store, ACTOR, code, status="resolved", outcome="done", on="2026-02-03"
        )
    assert exc.value.code == "invalid_transition"
    welfare.set_action_plan_status(
        store, ACTOR, code, status="in-progress", on="2026-02-03"
    )
    with pytest.raises(ValidationError) as exc:
        welfare.set_action_plan_status(
            store, ACTOR, code, status="resolved", on="2026-02-04"
        )
    assert exc.value.code == "outcome_required"
    with pytest.raises(ValidationError) as exc:
        welfare.set_action_plan_status(
            store, ACTOR, code, status="escalated", on="2026-02-04"
        )
    assert exc.value.code == "reason_required"
    welfare.set_action_plan_status(
        store,
        ACTOR,
        code,
        status="escalated",
        reason="no improvement",
        on="2026-02-04",
    )
    welfare.set_action_plan_status(
        store, ACTOR, code, status="in-progress", on="2026-02-05"
    )
    resolved = welfare.set_action_plan_status(
        store,
        ACTOR,
        code,
        status="resolved",
        outcome="appetite restored, re-assessed watch",
        on="2026-02-10",
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_on"] == "2026-02-10"
    with pytest.raises(ConflictError):
        welfare.assign_action_plan(store, ACTOR, code, owner_code="EVE")
    assert ops.domain_violations(store) == []


def test_assessor_and_subject_rules() -> None:
    store = make_store()
    seed_live(store)
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave")
    with pytest.raises(ConflictError) as exc:
        assess(store, assessor_code="EVE")
    assert exc.value.code == "keeper_not_active"
    with pytest.raises(NotFoundError):
        assess(store, assessor_code="NOPE-1")
    with pytest.raises(ValidationError) as exc:
        assess(store, body_condition=6)
    assert exc.value.code == "validation_error"
    with pytest.raises(ValidationError) as exc:
        assess(store, on="2999-01-01")
    assert exc.value.code == "date_order"
    # Species mismatch: a second species under the clownfish profile.
    seed_species(
        store,
        "TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        adult_size_cm=30,
        bioload_kg=0.2,
        min_group_size=1,
    )
    specimens.create_specimen(
        store, ACTOR, code="TANG-1", species_code="TANG", tank_code="REEF-1"
    )
    with pytest.raises(ConflictError) as exc:
        assess(store, specimen_code="TANG-1")
    assert exc.value.code == "profile_species_mismatch"
    # Dead animals are not assessed.
    specimens.record_death(store, ACTOR, "CLOWNS-1", quantity=2, cause="age")
    with pytest.raises(ConflictError) as exc:
        assess(store)
    assert exc.value.code == "specimen_not_live"


def test_group_subject_assessment() -> None:
    store = make_store()
    seed_live(store)
    result = assess(
        store,
        subject_kind="group",
        specimen_code=None,
        species_code="CLOWN",
        tank_code="REEF-1",
        body_condition=4,
        behaviour=4,
        appetite=4,
        social_interaction=4,
        environment_use=4,
    )
    assert result["subject_label"] == "CLOWN@REEF-1"
    assert result["quantity"] == 2
    assert result["band"] == "watch"
    with pytest.raises(ValidationError) as exc:
        assess(store, "WA-2", subject_kind="group", species_code="CLOWN")
    assert exc.value.code == "subject_shape"
    # Empty cohort: tang profile, no tangs in the tank.
    seed_species(
        store,
        "TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        adult_size_cm=30,
        bioload_kg=0.2,
    )
    welfare.create_profile(
        store, ACTOR, code="TANG-W", name="Tang welfare", species_code="TANG"
    )
    with pytest.raises(ConflictError) as exc:
        assess(
            store,
            "WA-3",
            profile_code="TANG-W",
            subject_kind="group",
            specimen_code=None,
            species_code="TANG",
            tank_code="REEF-1",
        )
    assert exc.value.code == "group_empty"


def test_superseding_assessment_is_immutable_correction() -> None:
    store = make_store()
    seed_live(store)
    original = assess(store, appetite=1)  # capped at concern, plan opens
    assert original["band"] == "concern"
    corrected = assess(store, "WA-2", on="2026-02-02", supersedes_code="WA-1")
    assert corrected["band"] == "good"
    assert corrected["supersedes_code"] == "WA-1"
    # The original is untouched and points at its correction.
    fetched = welfare.get_indicator_assessment(store, "WA-1")
    assert fetched["appetite"] == 1
    assert fetched["superseded_by_code"] == "WA-2"
    current = welfare.list_indicator_assessments(store, include_superseded=False)
    assert [row["code"] for row in current] == ["WA-2"]
    with pytest.raises(ConflictError) as exc:
        assess(store, "WA-3", on="2026-02-03", supersedes_code="WA-1")
    assert exc.value.code == "already_superseded"
    with pytest.raises(ValidationError) as exc:
        assess(store, "WA-4", on="2026-01-01", supersedes_code="WA-2")
    assert exc.value.code == "date_order"
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = make_store()
    seed_live(store)
    # Never assessed: acquired 2026-01-01 + 30-day interval.
    due = welfare.welfare_due(store, as_of="2026-02-15")
    assert [(row["code"], row["kind"]) for row in due] == [
        ("CLOWNS-1", "never-assessed")
    ]
    assert due[0]["due_on"] == "2026-01-31"
    assess(
        store,
        body_condition=2,
        behaviour=2,
        appetite=2,
        social_interaction=2,
        environment_use=2,
    )
    due = welfare.welfare_due(store, as_of="2026-03-10")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("WP-WA-1", "overdue-plan") in kinds
    assert ("CLOWNS-1", "assessment-due") in kinds
    report = welfare.indicator_report(store, as_of="2026-03-10")
    assert report["bands"] == {"good": 0, "watch": 0, "concern": 0, "critical": 1}
    assert report["bands_by_tank"]["REEF-1"]["critical"] == 1
    assert report["bands_by_exhibit"]["REEF"]["critical"] == 1
    assert report["overdue_plans"] == ["WP-WA-1"]
    assert report["coverage"]["live_specimens"] == 1
    assert report["coverage"]["with_active_profile"] == 1
    assert report["coverage"]["assessed_within_interval"] == 0
    # The five-domain report carries the indicator section too.
    full = welfare.welfare_report(store, as_of="2026-03-10")
    assert full["indicator"]["bands"]["critical"] == 1


def test_import_validate_invariants() -> None:
    store = make_store()
    seed_live(store)
    assess(store, appetite=1)
    payload = ops.export_data(store)
    other = make_store()
    assert ops.import_data(other, ACTOR, payload)["domain_violations"] == []
    # Corrupt: a good band on a collapsed score.
    store.conn.execute(
        "UPDATE welfare_indicator_assessments SET band = 'watch' WHERE code = 'WA-1'"
    )
    violations = ops.domain_violations(store)
    assert any("band watch disagrees" in v for v in violations)


def test_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["exhibit", "create", "REEF", "--name", "Reef"]) == 0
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
                "Main",
                "--volume-litres",
                "120000",
                "--salinity-class",
                "marine",
                "--temp-min",
                "23",
                "--temp-max",
                "27",
                "--bioload-capacity-kg",
                "250",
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
                "--temp-min",
                "24",
                "--temp-max",
                "26",
                "--ph-min",
                "7.9",
                "--ph-max",
                "8.4",
                "--salinity-min",
                "30",
                "--salinity-max",
                "36",
                "--diet",
                "omnivore",
                "--temperament",
                "semi-aggressive",
                "--adult-size-cm",
                "11",
            ]
        )
        == 0
    )
    assert main(base + ["keeper", "create", "ANA", "--name", "Ana"]) == 0
    assert (
        main(
            base
            + [
                "specimen",
                "create",
                "CLOWNS-1",
                "--species",
                "CLOWN",
                "--tank",
                "REEF-1",
                "--quantity",
                "2",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "welfare",
                "profile-create",
                "CLOWN-W",
                "--name",
                "Clownfish",
                "--species",
                "CLOWN",
                "--weights",
                "appetite=2",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "welfare",
                "indicator-assess",
                "WA-1",
                "--profile",
                "CLOWN-W",
                "--assessor",
                "ANA",
                "--specimen",
                "CLOWNS-1",
                "--body-condition",
                "2",
                "--behaviour",
                "2",
                "--appetite",
                "2",
                "--social-interaction",
                "2",
                "--environment-use",
                "2",
            ]
        )
        == 0
    )
    assert main(base + ["welfare", "profile-list"]) == 0
    assert main(base + ["welfare", "indicator-assessments"]) == 0
    assert main(base + ["welfare", "indicator-show", "WA-1"]) == 0
    assert main(base + ["welfare", "plan-list"]) == 0
    assert main(base + ["welfare", "plan-show", "WP-WA-1"]) == 0
    assert (
        main(base + ["welfare", "plan-status", "WP-WA-1", "--status", "in-progress"])
        == 0
    )
    assert (
        main(
            base
            + [
                "welfare",
                "plan-status",
                "WP-WA-1",
                "--status",
                "resolved",
                "--outcome",
                "feeding restored",
            ]
        )
        == 0
    )
    assert main(base + ["--json", "welfare", "due"]) == 0
    assert main(base + ["--json", "welfare", "report"]) == 0
    out = capsys.readouterr().out
    assert "critical" in out
    assert main(base + ["welfare", "plan-show", "WP-404"]) == 1
