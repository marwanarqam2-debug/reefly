"""Waste: streams, contractors, bins, collections, goals, diversion."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import keepers, ops, waste
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_exhibit(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    waste.create_stream(
        store,
        ACTOR,
        code="CARD",
        name="Cardboard and paper",
        category="recycling",
        contamination_limit_percent=10,
    )
    waste.create_stream(
        store,
        ACTOR,
        code="GEN",
        name="General waste",
        category="general",
        contamination_limit_percent=100,
    )
    waste.create_stream(
        store,
        ACTOR,
        code="CHEM",
        name="Chemical waste",
        category="hazardous",
        contamination_limit_percent=0,
    )
    waste.create_stream(
        store,
        ACTOR,
        code="FOOD",
        name="Cafe food waste",
        category="food",
        contamination_limit_percent=5,
    )
    waste.create_contractor(store, ACTOR, code="CITY", name="City Waste Co")
    waste.create_contractor(
        store,
        ACTOR,
        code="HAZCO",
        name="HazCo Ltd",
        licence_ref="HW-2023-114",
        licence_expires_on="2024-01-31",
        licensed_hazardous=True,
    )
    waste.create_bin(
        store,
        ACTOR,
        code="BIN-CARD",
        stream_code="CARD",
        location="back dock",
        capacity_kg=500,
        installed_on=DAY,
        collection_interval_days=7,
    )
    waste.create_bin(
        store,
        ACTOR,
        code="BIN-GEN",
        stream_code="GEN",
        location="back dock",
        capacity_kg=1000,
        installed_on=DAY,
        collection_interval_days=7,
    )
    waste.create_bin(
        store,
        ACTOR,
        code="BIN-CHEM",
        stream_code="CHEM",
        location="chemical store",
        capacity_kg=200,
        installed_on=DAY,
        collection_interval_days=30,
    )
    return store


def test_stream_and_contractor_rules() -> None:
    store = seeded()
    with pytest.raises(ConflictError):
        waste.create_stream(
            store, ACTOR, code="CARD", name="Again", category="recycling"
        )
    with pytest.raises(ValidationError):
        waste.create_stream(store, ACTOR, code="X1", name="X", category="mystery")
    with pytest.raises(ValidationError):
        waste.create_stream(
            store,
            ACTOR,
            code="X2",
            name="X",
            category="general",
            contamination_limit_percent=101,
        )
    with pytest.raises(NotFoundError):
        waste.get_stream(store, "NOPE")
    stream = waste.get_stream(store, "CARD")
    assert stream["diverted"] is True and stream["needs_manifest"] is False
    assert waste.get_stream(store, "CHEM")["needs_manifest"] is True
    with pytest.raises(ConflictError) as exc:
        waste.retire_stream(store, ACTOR, "CARD", reason="done")
    assert exc.value.code == "bins_deployed"
    retired = waste.retire_stream(store, ACTOR, "FOOD", reason="cafe closed")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        waste.retire_stream(store, ACTOR, "FOOD", reason="again")
    with pytest.raises(ConflictError) as exc:
        waste.create_bin(
            store,
            ACTOR,
            code="BIN-FOOD",
            stream_code="FOOD",
            location="cafe",
            capacity_kg=100,
        )
    assert exc.value.code == "stream_retired"
    assert [s["code"] for s in waste.list_streams(store, status="retired")] == ["FOOD"]
    assert waste.list_streams(store, category="hazardous")[0]["code"] == "CHEM"

    with pytest.raises(ValidationError) as exc:
        waste.create_contractor(
            store,
            ACTOR,
            code="NOLIC",
            name="No Licence",
            licensed_hazardous=True,
        )
    assert exc.value.code == "licence_ref_required"
    with pytest.raises(ValidationError) as exc:
        waste.create_contractor(
            store,
            ACTOR,
            code="NOLIC",
            name="No Licence",
            licence_ref="HW-1",
            licensed_hazardous=True,
        )
    assert exc.value.code == "licence_expiry_required"
    with pytest.raises(ConflictError):
        waste.create_contractor(store, ACTOR, code="CITY", name="Again")
    contractor = waste.get_contractor(store, "HAZCO", as_of="2024-01-15")
    assert contractor["licence_expiring"] is True
    assert contractor["licence_expired"] is False
    assert waste.get_contractor(store, "HAZCO", as_of="2024-02-01")["licence_expired"]
    with pytest.raises(ConflictError) as exc:
        waste.set_contractor_status(store, ACTOR, "CITY", "active", reason="same")
    assert exc.value.code == "no_change"
    suspended = waste.set_contractor_status(
        store, ACTOR, "CITY", "suspended", reason="missed collections"
    )
    assert suspended["status"] == "suspended"
    assert waste.list_contractors(store, status="suspended")[0]["code"] == "CITY"
    with pytest.raises(NotFoundError):
        waste.get_contractor(store, "NOPE")


def test_bin_rules() -> None:
    store = seeded()
    waste_bin = waste.get_bin(store, "BIN-CARD", as_of=DAY)
    assert waste_bin["next_due_on"] == "2023-08-10"
    assert waste_bin["overdue"] is False
    assert waste.get_bin(store, "BIN-CARD", as_of="2023-08-11")["overdue"]
    with pytest.raises(ConflictError):
        waste.create_bin(
            store,
            ACTOR,
            code="BIN-CARD",
            stream_code="GEN",
            location="x",
            capacity_kg=10,
        )
    with pytest.raises(NotFoundError):
        waste.create_bin(
            store,
            ACTOR,
            code="BIN-X",
            stream_code="GEN",
            location="x",
            capacity_kg=10,
            exhibit_code="NOPE",
        )
    with pytest.raises(ValidationError):
        waste.create_bin(
            store,
            ACTOR,
            code="BIN-X",
            stream_code="GEN",
            location="x",
            capacity_kg=0,
        )
    with pytest.raises(NotFoundError):
        waste.get_bin(store, "NOPE")
    waste.record_collection(
        store,
        ACTOR,
        "BIN-CARD",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=300,
        collected_on="2023-08-05",
        cost_cents=4500,
    )
    with pytest.raises(ValidationError):
        waste.remove_bin(store, ACTOR, "BIN-CARD", reason="x", removed_on="2023-08-04")
    removed = waste.remove_bin(
        store, ACTOR, "BIN-CARD", reason="replaced", removed_on="2023-08-06"
    )
    assert removed["status"] == "removed"
    assert removed["accepted_kg"] == 300
    with pytest.raises(ConflictError):
        waste.remove_bin(store, ACTOR, "BIN-CARD", reason="again")
    with pytest.raises(ConflictError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=10,
            collected_on="2023-08-07",
        )
    assert exc.value.code == "bin_removed"
    assert waste.list_bins(store, stream_code="GEN")[0]["code"] == "BIN-GEN"
    assert waste.list_bins(store, status="removed")[0]["code"] == "BIN-CARD"


def test_collection_rules() -> None:
    store = seeded()
    with pytest.raises(ConflictError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=400,
            collected_on="2023-08-05",
            contamination_percent=25,
        )
    assert exc.value.code == "contamination_over_limit"
    with pytest.raises(ValidationError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=400,
            collected_on="2023-08-05",
            contamination_percent=25,
            outcome="rejected",
        )
    assert exc.value.code == "rejection_reason_required"
    with pytest.raises(ValidationError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=400,
            collected_on="2023-08-05",
            rejection_reason="should not be here",
        )
    assert exc.value.code == "rejection_reason_not_allowed"
    rejected = waste.record_collection(
        store,
        ACTOR,
        "BIN-CARD",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=400,
        collected_on="2023-08-05",
        contamination_percent=25,
        outcome="rejected",
        rejection_reason="food waste mixed in",
    )
    assert rejected["outcome"] == "rejected"
    with pytest.raises(ValidationError):
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=100,
            collected_on="2023-08-04",
        )
    with pytest.raises(ValidationError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CARD",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=600,
            collected_on="2023-08-06",
        )
    assert exc.value.code == "overfill_reason_required"
    overfilled = waste.record_collection(
        store,
        ACTOR,
        "BIN-CARD",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=600,
        collected_on="2023-08-06",
        contamination_percent=4,
        overfill_reason="holiday weekend, compacted",
        cost_cents=6000,
    )
    assert overfilled["weight_kg"] == 600
    # Hazardous: manifest, licence, expiry.
    with pytest.raises(ValidationError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CHEM",
            contractor_code="HAZCO",
            keeper_code="BEN",
            weight_kg=50,
            collected_on="2023-08-10",
        )
    assert exc.value.code == "manifest_required"
    with pytest.raises(ConflictError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CHEM",
            contractor_code="CITY",
            keeper_code="BEN",
            weight_kg=50,
            collected_on="2023-08-10",
            manifest_ref="MAN-1",
        )
    assert exc.value.code == "contractor_not_licensed"
    with pytest.raises(ConflictError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-CHEM",
            contractor_code="HAZCO",
            keeper_code="BEN",
            weight_kg=50,
            collected_on="2024-02-05",
            manifest_ref="MAN-1",
        )
    assert exc.value.code == "licence_expired"
    haz = waste.record_collection(
        store,
        ACTOR,
        "BIN-CHEM",
        contractor_code="HAZCO",
        keeper_code="BEN",
        weight_kg=50,
        collected_on="2023-08-10",
        manifest_ref="MAN-1",
        cost_cents=25000,
    )
    assert haz["manifest_ref"] == "MAN-1"
    waste.set_contractor_status(store, ACTOR, "CITY", "suspended", reason="audit")
    with pytest.raises(ConflictError) as exc:
        waste.record_collection(
            store,
            ACTOR,
            "BIN-GEN",
            contractor_code="CITY",
            keeper_code="ANA",
            weight_kg=100,
            collected_on="2023-08-11",
        )
    assert exc.value.code == "contractor_suspended"
    rows = waste.list_collections(store, outcome="rejected")
    assert len(rows) == 1 and rows[0]["stream_code"] == "CARD"
    assert (
        waste.list_collections(store, contractor_code="HAZCO")[0]["bin_code"]
        == "BIN-CHEM"
    )
    assert waste.list_collections(store, stream_code="CARD")
    assert waste.list_collections(store, bin_code="BIN-GEN") == []


def test_goals_due_and_report() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        waste.set_goal(
            store,
            ACTOR,
            month="2023-13",
            diversion_target_percent=60,
            keeper_code="ANA",
        )
    assert exc.value.code == "invalid_month"
    waste.set_goal(
        store,
        ACTOR,
        month="2023-08",
        diversion_target_percent=60,
        keeper_code="ANA",
    )
    updated = waste.set_goal(
        store,
        ACTOR,
        month="2023-08",
        diversion_target_percent=50,
        keeper_code="BEN",
        notes="revised after cafe audit",
    )
    assert updated["diversion_target_percent"] == 50
    assert len(waste.list_goals(store)) == 1
    waste.record_collection(
        store,
        ACTOR,
        "BIN-CARD",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=600,
        collected_on="2023-08-06",
        contamination_percent=4,
        overfill_reason="compacted",
        cost_cents=6000,
    )
    waste.record_collection(
        store,
        ACTOR,
        "BIN-GEN",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=400,
        collected_on="2023-08-06",
        cost_cents=9000,
    )
    waste.record_collection(
        store,
        ACTOR,
        "BIN-CARD",
        contractor_code="CITY",
        keeper_code="ANA",
        weight_kg=100,
        collected_on="2023-08-07",
        contamination_percent=40,
        outcome="rejected",
        rejection_reason="wet and soiled",
    )
    report = waste.waste_report(store, as_of="2023-08-31", days=31)
    assert report["accepted_kg"] == 1000
    assert report["diverted_kg"] == 600
    assert report["landfill_kg"] == 400
    assert report["diversion_percent"] == 60.0
    assert report["rejected_loads"] == 1
    assert report["cost_cents"] == 15000
    assert report["cost_per_tonne_cents"] == 15000
    assert report["current_month"]["month"] == "2023-08"
    assert report["current_month"]["target_percent"] == 50
    assert report["current_month"]["target_met"] is True
    assert report["by_stream"][0]["stream_code"] == "CARD"
    due = waste.due_waste(store, as_of="2023-08-31")
    kinds = {(row["kind"], row["code"]) for row in due}
    assert ("bin-collection", "BIN-GEN") in kinds
    assert ("stream-no-bin", "FOOD") in kinds
    due_later = waste.due_waste(store, as_of="2024-01-15")
    assert ("licence-expiring", "HAZCO") in {
        (row["kind"], row["code"]) for row in due_later
    }
    due_expired = waste.due_waste(store, as_of="2024-02-15")
    assert ("licence-expired", "HAZCO") in {
        (row["kind"], row["code"]) for row in due_expired
    }
    with pytest.raises(ValidationError):
        waste.waste_report(store, days=0)


def test_import_invariants() -> None:
    store = seeded()
    waste.record_collection(
        store,
        ACTOR,
        "BIN-CHEM",
        contractor_code="HAZCO",
        keeper_code="BEN",
        weight_kg=50,
        collected_on="2023-08-10",
        manifest_ref="MAN-1",
    )
    assert ops.domain_violations(store) == []
    exported = ops.export_data(store)
    fresh = make_store()
    result = ops.import_data(fresh, ACTOR, exported)
    assert result["counts"]["waste_collections"] == 1
    assert ops.domain_violations(fresh) == []
    bad = ops.export_data(store)
    bad["tables"]["waste_collections"][0]["manifest_ref"] = ""
    with pytest.raises(ValidationError):
        ops.import_data(make_store(), ACTOR, bad)


def test_cli_round_trip(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*args: str) -> int:
        return main([*base, *args])

    assert run("init") == 0
    assert run("keeper", "create", "ANA", "--name", "Ana", "--role", "keeper") == 0
    assert (
        run(
            "waste",
            "stream-create",
            "CARD",
            "--name",
            "Cardboard",
            "--category",
            "recycling",
            "--contamination-limit-percent",
            "10",
        )
        == 0
    )
    assert run("waste", "contractor-create", "CITY", "--name", "City Waste") == 0
    assert (
        run(
            "waste",
            "bin-create",
            "BIN-CARD",
            "--stream",
            "CARD",
            "--location",
            "back dock",
            "--capacity-kg",
            "500",
            "--installed-on",
            DAY,
        )
        == 0
    )
    assert (
        run(
            "waste",
            "collect",
            "BIN-CARD",
            "--contractor",
            "CITY",
            "--keeper",
            "ANA",
            "--weight-kg",
            "300",
            "--on",
            "2023-08-05",
            "--contamination-percent",
            "3",
            "--cost-cents",
            "4500",
        )
        == 0
    )
    assert run("waste", "streams") == 0
    assert run("waste", "stream-show", "CARD") == 0
    assert run("waste", "contractors") == 0
    assert run("waste", "bins") == 0
    assert run("waste", "bin-show", "BIN-CARD") == 0
    assert run("waste", "collections") == 0
    assert (
        run(
            "waste",
            "goal-set",
            "--month",
            "2023-08",
            "--diversion-target-percent",
            "60",
            "--keeper",
            "ANA",
        )
        == 0
    )
    assert run("waste", "goals") == 0
    assert run("waste", "due", "--as-of", "2023-09-01") == 0
    assert run("waste", "report", "--as-of", "2023-08-31") == 0
    assert (
        run(
            "waste",
            "contractor-status",
            "CITY",
            "suspended",
            "--reason",
            "audit",
        )
        == 0
    )
    assert (
        run(
            "waste",
            "bin-remove",
            "BIN-CARD",
            "--reason",
            "replaced",
            "--on",
            "2023-08-06",
        )
        == 0
    )
    assert run("validate") == 0
    out = capsys.readouterr().out
    assert '"valid": true' in out
