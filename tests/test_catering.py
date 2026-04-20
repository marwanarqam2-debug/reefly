"""Catering HACCP: temperature bands, allergens, batches, cleaning."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store

from reefly import catering
from reefly.errors import ConflictError, ValidationError
from reefly.ops import domain_violations
from reefly.store import Store


def seed_unit(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "FRIDGE-1",
        "kind": "fridge",
        "location": "cafe kitchen",
        "installed_on": "2026-01-01",
    }
    kwargs.update(overrides)
    return catering.create_unit(store, ACTOR, **kwargs)


def seed_menu(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "SOUP",
        "name": "Tomato soup",
        "category": "main",
        "price": "6.50",
        "allergens": ["celery"],
        "free_from": ["gluten", "milk", "nuts", "peanuts"],
    }
    kwargs.update(overrides)
    return catering.create_menu_item(store, ACTOR, **kwargs)


def test_temperature_bands() -> None:
    assert catering.temperature_verdict("fridge", 0) == "pass"
    assert catering.temperature_verdict("fridge", 5) == "pass"
    assert catering.temperature_verdict("fridge", 5.1) == "fail"
    assert catering.temperature_verdict("fridge", -0.5) == "fail"
    assert catering.temperature_verdict("freezer", -18) == "pass"
    assert catering.temperature_verdict("freezer", -17) == "fail"
    assert catering.temperature_verdict("hot-hold", 63) == "pass"
    assert catering.temperature_verdict("hot-hold", 62) == "fail"
    assert catering.temperature_verdict("cold-display", 8) == "pass"
    assert catering.temperature_verdict("dry-store", 26) == "fail"
    assert catering.excursion_severity("fridge", 7) == "high"
    assert catering.excursion_severity("fridge", 12) == "critical"
    assert catering.excursion_severity("freezer", -10) == "critical"


def test_unit_creation_and_check_clock() -> None:
    store = make_store()
    unit = seed_unit(store)
    assert unit["band_low_c"] == 0.0
    assert unit["band_high_c"] == 5.0
    assert unit["check_due_on"] == "2026-01-02"
    with pytest.raises(ConflictError):
        seed_unit(store)
    due = catering.catering_due(store, as_of="2026-01-05")
    assert [u["code"] for u in due["temp_checks_overdue"]] == ["FRIDGE-1"]
    catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=3, logged_on="2026-01-05"
    )
    due = catering.catering_due(store, as_of="2026-01-05")
    assert due["temp_checks_overdue"] == []
    report = catering.catering_report(store, as_of="2026-01-05")
    assert report["temp_check_compliance_percent"] == 100.0
    assert report["temp_pass_percent"] == 100.0


def test_excursion_opens_action_and_closes_only_on_in_band() -> None:
    store = make_store()
    seed_unit(store)
    log = catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=11, logged_on="2026-01-02"
    )
    assert log["verdict"] == "fail"
    actions = catering.list_actions(store, status="open")
    assert len(actions) == 1
    assert actions[0]["severity"] == "critical"
    assert actions[0]["due_on"] == "2026-01-03"
    # A second bad reading does not duplicate the open action.
    catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=10, logged_on="2026-01-03"
    )
    assert len(catering.list_actions(store, status="open")) == 1
    # Closure on assertion alone is refused.
    with pytest.raises(ConflictError) as exc:
        catering.complete_action(
            store,
            ACTOR,
            actions[0]["id"],
            completed_by="ana",
            evidence="looks fine now",
            completed_on="2026-01-03",
        )
    assert exc.value.code == "in_band_evidence_required"
    # A critical action cannot be cancelled either.
    with pytest.raises(ConflictError) as exc:
        catering.cancel_action(store, ACTOR, actions[0]["id"], reason="ignore it")
    assert exc.value.code == "action_not_cancellable"
    # The unit cannot return to service while the excursion is open.
    catering.set_unit_status(store, ACTOR, "FRIDGE-1", status="out-of-service")
    with pytest.raises(ConflictError) as exc:
        catering.set_unit_status(store, ACTOR, "FRIDGE-1", status="in-service")
    assert exc.value.code == "excursion_open"
    catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=4, logged_on="2026-01-04"
    )
    done = catering.complete_action(
        store,
        ACTOR,
        actions[0]["id"],
        completed_by="ana",
        evidence="compressor repaired, back at 4 C",
        completed_on="2026-01-04",
        cost="120.00",
    )
    assert done["status"] == "completed"
    assert done["cost_cents"] == 12000
    back = catering.set_unit_status(store, ACTOR, "FRIDGE-1", status="in-service")
    assert back["status"] == "in-service"
    assert domain_violations(store) == []


def test_allergen_matrix_rules() -> None:
    store = make_store()
    item = seed_menu(store)
    assert item["allergen_matrix"]["celery"] == "contains"
    assert item["allergen_matrix"]["milk"] == "free"
    assert item["allergen_matrix"]["eggs"] == "unknown"
    assert item["matrix_complete"] is False
    with pytest.raises(ValidationError) as exc:
        seed_menu(store, code="BAD", allergens=["milk"], free_from=["milk"])
    assert exc.value.code == "allergen_contradiction"
    with pytest.raises(ValidationError):
        seed_menu(store, code="BAD2", allergens=["pollen"])
    # Ingredient contradicting a free-from claim is refused.
    with pytest.raises(ConflictError) as exc:
        catering.add_ingredient(
            store, ACTOR, "SOUP", ingredient="cream", allergens=["milk"]
        )
    assert exc.value.code == "free_from_contradicted"
    # Ingredient carrying an undeclared allergen is refused.
    with pytest.raises(ConflictError) as exc:
        catering.add_ingredient(
            store, ACTOR, "SOUP", ingredient="egg noodles", allergens=["eggs"]
        )
    assert exc.value.code == "allergen_undeclared"
    catering.add_ingredient(
        store, ACTOR, "SOUP", ingredient="celery stalk", allergens=["celery"]
    )
    with pytest.raises(ConflictError):
        catering.add_ingredient(
            store, ACTOR, "SOUP", ingredient="Celery Stalk", allergens=["celery"]
        )
    # The matrix cannot claim free-from what an ingredient carries.
    with pytest.raises(ConflictError) as exc:
        catering.update_allergen_matrix(
            store, ACTOR, "SOUP", allergens=[], free_from=["celery"]
        )
    assert exc.value.code == "free_from_contradicted"
    rest = [a for a in catering.ALLERGENS if a != "celery"]
    updated = catering.update_allergen_matrix(
        store, ACTOR, "SOUP", allergens=["celery"], free_from=rest
    )
    assert updated["matrix_complete"] is True
    free = catering.list_menu_items(store, free_from="milk")
    assert [i["code"] for i in free] == ["SOUP"]
    assert domain_violations(store) == []


def test_batch_use_by_and_serving_rules() -> None:
    store = make_store()
    seed_unit(store)
    seed_menu(store)
    batch = catering.create_batch(
        store,
        ACTOR,
        code="B-1",
        product="Tomato soup",
        portions=20,
        use_by_on="2026-01-03",
        menu_code="SOUP",
        unit_code="FRIDGE-1",
        prepared_on="2026-01-01",
        unit_cost="1.50",
    )
    assert batch["remaining_value_cents"] == 3000
    served = catering.serve_batch(
        store, ACTOR, "B-1", portions=5, served_by="ana", served_on="2026-01-02"
    )
    assert served["batch"]["remaining_portions"] == 15
    # Expired food is never served.
    with pytest.raises(ConflictError) as exc:
        catering.serve_batch(
            store, ACTOR, "B-1", portions=1, served_by="ana", served_on="2026-01-04"
        )
    assert exc.value.code == "batch_expired"
    due = catering.catering_due(store, as_of="2026-01-04")
    assert [b["code"] for b in due["batches_expired"]] == ["B-1"]
    waste = catering.record_waste(
        store,
        ACTOR,
        "B-1",
        portions=15,
        wasted_by="ana",
        reason="expired",
        wasted_on="2026-01-04",
    )
    assert waste["value_cents"] == 2250
    assert waste["batch"]["status"] == "exhausted"
    with pytest.raises(ConflictError):
        catering.serve_batch(
            store, ACTOR, "B-1", portions=1, served_by="ana", served_on="2026-01-04"
        )
    report = catering.catering_report(store, as_of="2026-01-04")
    assert report["portions_served"] == 5
    assert report["portions_wasted"] == 15
    assert report["waste_value_cents"] == 2250
    assert domain_violations(store) == []


def test_batch_in_excursion_unit_cannot_be_served() -> None:
    store = make_store()
    seed_unit(store)
    catering.create_batch(
        store,
        ACTOR,
        code="B-2",
        product="Sandwiches",
        portions=10,
        use_by_on="2026-01-10",
        unit_code="FRIDGE-1",
        prepared_on="2026-01-01",
    )
    catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=9, logged_on="2026-01-02"
    )
    with pytest.raises(ConflictError) as exc:
        catering.serve_batch(
            store, ACTOR, "B-2", portions=1, served_by="ana", served_on="2026-01-02"
        )
    assert exc.value.code == "storage_excursion"
    catering.record_temp_log(
        store, ACTOR, "FRIDGE-1", logged_by="ana", temp_c=3, logged_on="2026-01-03"
    )
    action = catering.list_actions(store, status="open")[0]
    catering.complete_action(
        store,
        ACTOR,
        action["id"],
        completed_by="ana",
        evidence="door seal replaced",
        completed_on="2026-01-03",
    )
    served = catering.serve_batch(
        store, ACTOR, "B-2", portions=2, served_by="ana", served_on="2026-01-03"
    )
    assert served["batch"]["remaining_portions"] == 8
    discarded = catering.discard_batch(
        store,
        ACTOR,
        "B-2",
        discarded_by="ana",
        reason="spoiled",
        discarded_on="2026-01-03",
    )
    assert discarded["batch"]["status"] == "discarded"
    assert domain_violations(store) == []


def test_cleaning_schedule_sign_off() -> None:
    store = make_store()
    schedule = catering.create_cleaning_schedule(
        store,
        ACTOR,
        code="CLEAN-1",
        area="cafe kitchen",
        task="degrease extraction hood",
        frequency_days=7,
        responsible="cafe team",
        starts_on="2026-01-01",
    )
    assert schedule["due_on"] == "2026-01-01"
    due = catering.catering_due(store, as_of="2026-01-10")
    assert [s["code"] for s in due["cleaning_overdue"]] == ["CLEAN-1"]
    assert due["cleaning_overdue"][0]["days_overdue"] == 9
    with pytest.raises(ValidationError) as exc:
        catering.sign_off_cleaning(
            store,
            ACTOR,
            "CLEAN-1",
            done_by="ana",
            verified_by="Ana",
            done_on="2026-01-10",
        )
    assert exc.value.code == "self_verification"
    signed = catering.sign_off_cleaning(
        store,
        ACTOR,
        "CLEAN-1",
        done_by="ana",
        verified_by="ben",
        done_on="2026-01-10",
    )
    assert signed["schedule"]["due_on"] == "2026-01-17"
    due = catering.catering_due(store, as_of="2026-01-10")
    assert due["cleaning_overdue"] == []
    report = catering.catering_report(store, as_of="2026-01-10")
    assert report["cleaning_compliance_percent"] == 100.0
    catering.set_cleaning_status(store, ACTOR, "CLEAN-1", status="retired")
    with pytest.raises(ConflictError):
        catering.sign_off_cleaning(
            store, ACTOR, "CLEAN-1", done_by="ana", done_on="2026-01-11"
        )
    assert domain_violations(store) == []


def test_catering_cli_round_trip() -> None:
    from reefly.cli import build_parser, dispatch

    store = make_store()
    parser = build_parser()

    def run(*argv: str) -> object:
        args = parser.parse_args(["--actor", ACTOR, *argv])
        payload, _text = dispatch(store, args)
        return payload

    run(
        "catering",
        "unit-create",
        "FRIDGE-1",
        "--kind",
        "fridge",
        "--location",
        "cafe kitchen",
        "--installed-on",
        "2026-01-01",
    )
    log = run(
        "catering",
        "temp-log",
        "FRIDGE-1",
        "--logged-by",
        "ana",
        "--temp-c",
        "9",
        "--logged-on",
        "2026-01-02",
    )
    assert isinstance(log, dict) and log["verdict"] == "fail"
    run(
        "catering",
        "menu-create",
        "SOUP",
        "--name",
        "Tomato soup",
        "--category",
        "main",
        "--price",
        "6.50",
        "--allergens",
        "celery",
        "--free-from",
        "gluten,milk",
    )
    item = run("catering", "menu-show", "SOUP")
    assert isinstance(item, dict) and item["allergens"] == ["celery"]
    report = run("catering", "report", "--as-of", "2026-01-02")
    assert isinstance(report, dict) and report["actions_open"] == 1
