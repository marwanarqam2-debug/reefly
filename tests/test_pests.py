"""Pests: profiles, zones, monitors, sightings, treatments, due."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import chemicals, exhibits, keepers, ops, pests
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_exhibit(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    pests.create_profile(
        store,
        ACTOR,
        code="RAT",
        name="Brown rat",
        category="rodent",
        risk="high",
    )
    pests.create_profile(
        store,
        ACTOR,
        code="DRAINFLY",
        name="Drain fly",
        category="insect",
        risk="low",
    )
    pests.create_zone(
        store,
        ACTOR,
        code="REEF-HALL",
        name="Reef hall",
        sensitivity="animal-area",
        exhibit_code="REEF",
    )
    pests.create_zone(
        store,
        ACTOR,
        code="CAFE",
        name="Cafe store",
        sensitivity="food-area",
    )
    pests.create_zone(
        store,
        ACTOR,
        code="PLANT",
        name="Plant room",
        sensitivity="plant-room",
    )
    pests.create_monitor(
        store,
        ACTOR,
        code="TRAP-1",
        zone_code="REEF-HALL",
        kind="snap-trap",
        installed_on=DAY,
        check_interval_days=7,
    )
    pests.create_monitor(
        store,
        ACTOR,
        code="BAIT-1",
        zone_code="PLANT",
        kind="bait-station",
        installed_on=DAY,
        check_interval_days=14,
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="PYRETHRIN",
        name="Pyrethrin spray",
        hazard_class="toxic",
        unit="litre",
        signal_word="danger",
        sds_reviewed_on=DAY,
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="HCL",
        name="Hydrochloric acid",
        hazard_class="corrosive-acid",
        unit="litre",
        signal_word="danger",
        sds_reviewed_on=DAY,
    )
    return store


def test_profile_validation_and_retirement() -> None:
    store = seeded()
    with pytest.raises(ConflictError):
        pests.create_profile(store, ACTOR, code="RAT", name="Again", category="rodent")
    with pytest.raises(ValidationError):
        pests.create_profile(store, ACTOR, code="X1", name="X", category="alien")
    with pytest.raises(NotFoundError):
        pests.get_profile(store, "NOPE")
    sighting = pests.report_sighting(
        store,
        ACTOR,
        zone_code="CAFE",
        reported_by="ANA",
        description="droppings by the flour",
        severity="high",
        pest_code="RAT",
        reported_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        pests.retire_profile(store, ACTOR, "RAT", reason="gone")
    assert exc.value.code == "open_sightings"
    pests.close_sighting(
        store,
        ACTOR,
        sighting["id"],
        keeper_code="BEN",
        resolution="proofed and trapped out",
        closed_on="2023-08-05",
    )
    retired = pests.retire_profile(store, ACTOR, "RAT", reason="eradicated")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        pests.retire_profile(store, ACTOR, "RAT", reason="again")
    with pytest.raises(ConflictError) as exc:
        pests.report_sighting(
            store,
            ACTOR,
            zone_code="CAFE",
            reported_by="ANA",
            description="another",
            pest_code="RAT",
            reported_on=DAY,
        )
    assert exc.value.code == "pest_retired"
    assert [p["code"] for p in pests.list_profiles(store, status="active")] == [
        "DRAINFLY"
    ]
    assert pests.list_profiles(store, category="rodent")[0]["code"] == "RAT"
    assert pests.list_profiles(store, risk="low")[0]["code"] == "DRAINFLY"


def test_zone_rules() -> None:
    store = seeded()
    with pytest.raises(NotFoundError):
        pests.create_zone(
            store,
            ACTOR,
            code="NOWHERE",
            name="Nowhere",
            sensitivity="public",
            exhibit_code="NOPE",
        )
    with pytest.raises(ConflictError):
        pests.create_zone(store, ACTOR, code="CAFE", name="Again", sensitivity="public")
    with pytest.raises(ValidationError):
        pests.create_zone(store, ACTOR, code="Z1", name="Z", sensitivity="secret")
    with pytest.raises(ConflictError) as exc:
        pests.close_zone(store, ACTOR, "REEF-HALL", reason="refit")
    assert exc.value.code == "monitors_deployed"
    pests.remove_monitor(
        store, ACTOR, "TRAP-1", reason="refit", removed_on="2023-08-04"
    )
    sighting = pests.report_sighting(
        store,
        ACTOR,
        zone_code="REEF-HALL",
        reported_by="ANA",
        description="flies",
        reported_on="2023-08-04",
    )
    with pytest.raises(ConflictError) as exc:
        pests.close_zone(store, ACTOR, "REEF-HALL", reason="refit")
    assert exc.value.code == "open_sightings"
    pests.close_sighting(
        store,
        ACTOR,
        sighting["id"],
        keeper_code="ANA",
        resolution="drains cleaned",
        closed_on="2023-08-05",
    )
    closed = pests.close_zone(store, ACTOR, "REEF-HALL", reason="refit")
    assert closed["status"] == "closed"
    with pytest.raises(ConflictError):
        pests.close_zone(store, ACTOR, "REEF-HALL", reason="again")
    with pytest.raises(ConflictError) as exc:
        pests.create_monitor(
            store, ACTOR, code="TRAP-9", zone_code="REEF-HALL", kind="snap-trap"
        )
    assert exc.value.code == "zone_closed"
    with pytest.raises(ConflictError):
        pests.report_sighting(
            store,
            ACTOR,
            zone_code="REEF-HALL",
            reported_by="ANA",
            description="x",
        )
    with pytest.raises(ConflictError):
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="REEF-HALL",
            keeper_code="ANA",
            method="proofing",
        )
    zones = pests.list_zones(store, sensitivity="food-area")
    assert [z["code"] for z in zones] == ["CAFE"]
    assert zones[0]["unmonitored"] is True
    assert pests.list_zones(store, exhibit_code="REEF")[0]["code"] == "REEF-HALL"
    assert pests.list_zones(store, status="closed")[0]["code"] == "REEF-HALL"
    with pytest.raises(NotFoundError):
        pests.get_zone(store, "NOPE")


def test_monitor_and_inspection_rules() -> None:
    store = seeded()
    monitor = pests.get_monitor(store, "TRAP-1", as_of=DAY)
    assert monitor["next_due_on"] == "2023-08-10"
    assert monitor["overdue"] is False
    assert pests.get_monitor(store, "TRAP-1", as_of="2023-08-11")["overdue"]
    with pytest.raises(ConflictError):
        pests.create_monitor(
            store, ACTOR, code="TRAP-1", zone_code="CAFE", kind="glue-board"
        )
    with pytest.raises(ValidationError):
        pests.create_monitor(
            store,
            ACTOR,
            code="TRAP-2",
            zone_code="CAFE",
            kind="glue-board",
            check_interval_days=0,
        )
    with pytest.raises(ValidationError) as exc:
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="catch",
            inspected_on="2023-08-04",
        )
    assert exc.value.code == "catch_count_required"
    with pytest.raises(ValidationError) as exc:
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="catch",
            inspected_on="2023-08-04",
            catch_count=2,
        )
    assert exc.value.code == "catch_pest_required"
    with pytest.raises(ValidationError) as exc:
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="clear",
            inspected_on="2023-08-04",
            catch_count=1,
        )
    assert exc.value.code == "catch_count_not_allowed"
    with pytest.raises(ValidationError) as exc:
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="damaged",
            inspected_on="2023-08-04",
            pest_code="RAT",
        )
    assert exc.value.code == "catch_pest_not_allowed"
    with pytest.raises(ValidationError):
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="clear",
            inspected_on="2023-08-01",
        )
    catch = pests.record_inspection(
        store,
        ACTOR,
        "TRAP-1",
        keeper_code="ANA",
        result="catch",
        inspected_on="2023-08-04",
        catch_count=2,
        pest_code="RAT",
    )
    assert catch["catch_count"] == 2
    with pytest.raises(ValidationError):
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="clear",
            inspected_on="2023-08-03",
        )
    pests.record_inspection(
        store,
        ACTOR,
        "TRAP-1",
        keeper_code="BEN",
        result="damaged",
        inspected_on="2023-08-06",
        notes="sprung and chewed",
    )
    monitor = pests.get_monitor(store, "TRAP-1", as_of="2023-08-06")
    assert monitor["needs_attention"] is True
    assert monitor["total_catches"] == 2
    assert monitor["inspections"] == 2
    profile = pests.get_profile(store, "RAT", as_of="2023-08-06")
    assert profile["total_catches"] == 2
    assert profile["caught_recently"] is True
    assert profile["last_catch_on"] == "2023-08-04"
    with pytest.raises(ValidationError):
        pests.remove_monitor(
            store, ACTOR, "TRAP-1", reason="x", removed_on="2023-08-05"
        )
    removed = pests.remove_monitor(
        store, ACTOR, "TRAP-1", reason="replaced", removed_on="2023-08-07"
    )
    assert removed["status"] == "removed"
    with pytest.raises(ConflictError) as exc:
        pests.record_inspection(
            store,
            ACTOR,
            "TRAP-1",
            keeper_code="ANA",
            result="clear",
            inspected_on="2023-08-08",
        )
    assert exc.value.code == "monitor_removed"
    with pytest.raises(ConflictError):
        pests.remove_monitor(store, ACTOR, "TRAP-1", reason="again")
    rows = pests.list_inspections(store, zone_code="REEF-HALL", result="catch")
    assert len(rows) == 1 and rows[0]["zone_code"] == "REEF-HALL"
    assert pests.list_inspections(store, pest_code="RAT")[0]["id"] == catch["id"]
    assert pests.list_monitors(store, kind="bait-station")[0]["code"] == "BAIT-1"
    assert pests.list_monitors(store, status="removed")[0]["code"] == "TRAP-1"
    assert pests.list_monitors(store, zone_code="PLANT")[0]["code"] == "BAIT-1"
    with pytest.raises(NotFoundError):
        pests.get_monitor(store, "NOPE")


def test_sighting_lifecycle() -> None:
    store = seeded()
    keepers.set_keeper_status(store, ACTOR, "BEN", "on-leave")
    with pytest.raises(ConflictError) as exc:
        pests.report_sighting(
            store,
            ACTOR,
            zone_code="CAFE",
            reported_by="BEN",
            description="x",
            reported_on=DAY,
        )
    assert exc.value.code == "keeper_not_active"
    keepers.set_keeper_status(store, ACTOR, "BEN", "active")
    sighting = pests.report_sighting(
        store,
        ACTOR,
        zone_code="CAFE",
        reported_by="ANA",
        description="rat by the bins",
        severity="critical",
        pest_code="RAT",
        reported_on=DAY,
    )
    assert sighting["overdue"] is False
    later = pests.get_sighting(store, sighting["id"], as_of="2023-08-04")
    assert later["age_days"] == 1 and later["overdue"] is True
    with pytest.raises(ConflictError) as exc:
        pests.close_sighting(
            store,
            ACTOR,
            sighting["id"],
            keeper_code="ANA",
            resolution="sorted",
            closed_on="2023-08-04",
        )
    assert exc.value.code == "independent_closure_required"
    with pytest.raises(ValidationError):
        pests.close_sighting(
            store,
            ACTOR,
            sighting["id"],
            keeper_code="BEN",
            resolution="sorted",
            closed_on="2023-08-01",
        )
    closed = pests.close_sighting(
        store,
        ACTOR,
        sighting["id"],
        keeper_code="BEN",
        resolution="trapped, bins replaced",
        closed_on="2023-08-04",
    )
    assert closed["status"] == "closed" and closed["age_days"] == 1
    with pytest.raises(ConflictError):
        pests.close_sighting(
            store,
            ACTOR,
            sighting["id"],
            keeper_code="BEN",
            resolution="again",
        )
    with pytest.raises(NotFoundError):
        pests.get_sighting(store, 999)
    rows = pests.list_sightings(store, severity="critical", status="closed")
    assert len(rows) == 1
    assert pests.list_sightings(store, pest_code="RAT")[0]["id"] == sighting["id"]
    assert pests.list_sightings(store, zone_code="CAFE")[0]["id"] == sighting["id"]


def test_treatment_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="spraying",
            treated_on=DAY,
        )
    assert exc.value.code == "chemical_required"
    with pytest.raises(ValidationError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="proofing",
            treated_on=DAY,
            chemical_code="PYRETHRIN",
        )
    assert exc.value.code == "chemical_not_allowed"
    with pytest.raises(ValidationError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="spraying",
            treated_on=DAY,
            chemical_code="HCL",
        )
    assert exc.value.code == "not_a_pesticide"
    with pytest.raises(NotFoundError):
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="spraying",
            treated_on=DAY,
            chemical_code="NOPE",
        )
    with pytest.raises(ConflictError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="CAFE",
            keeper_code="ANA",
            method="baiting",
            treated_on=DAY,
        )
    assert exc.value.code == "no_bait_station"
    baited = pests.record_treatment(
        store,
        ACTOR,
        zone_code="PLANT",
        keeper_code="ANA",
        method="baiting",
        treated_on=DAY,
        notes="blocks refreshed",
    )
    assert baited["method"] == "baiting"
    # Animal area: spraying needs closure, then a closed exhibit.
    with pytest.raises(ConflictError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="REEF-HALL",
            keeper_code="ANA",
            method="spraying",
            treated_on=DAY,
            chemical_code="PYRETHRIN",
        )
    assert exc.value.code == "area_must_be_closed"
    # Exhibit REEF starts open to visitors.
    with pytest.raises(ConflictError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="REEF-HALL",
            keeper_code="ANA",
            method="spraying",
            treated_on=DAY,
            chemical_code="PYRETHRIN",
            area_closed=True,
        )
    assert exc.value.code == "exhibit_open"
    exhibits.set_exhibit_status(store, ACTOR, "REEF", "maintenance")
    sprayed = pests.record_treatment(
        store,
        ACTOR,
        zone_code="REEF-HALL",
        keeper_code="ANA",
        method="spraying",
        treated_on=DAY,
        chemical_code="PYRETHRIN",
        area_closed=True,
    )
    assert sprayed["area_closed"] == 1
    # Sighting linkage marks actioned; mismatched zone refuses.
    sighting = pests.report_sighting(
        store,
        ACTOR,
        zone_code="CAFE",
        reported_by="ANA",
        description="flies over fruit",
        pest_code="DRAINFLY",
        reported_on=DAY,
    )
    with pytest.raises(ValidationError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="sanitation",
            treated_on=DAY,
            sighting_id=sighting["id"],
        )
    assert exc.value.code == "sighting_zone_mismatch"
    pests.record_treatment(
        store,
        ACTOR,
        zone_code="CAFE",
        keeper_code="BEN",
        method="sanitation",
        treated_on="2023-08-04",
        sighting_id=sighting["id"],
    )
    assert pests.get_sighting(store, sighting["id"])["status"] == "actioned"
    pests.close_sighting(
        store,
        ACTOR,
        sighting["id"],
        keeper_code="ANA",
        resolution="drains jetted",
        closed_on="2023-08-05",
    )
    with pytest.raises(ConflictError):
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="CAFE",
            keeper_code="ANA",
            method="sanitation",
            treated_on="2023-08-06",
            sighting_id=sighting["id"],
        )
    rows = pests.list_treatments(store, zone_code="PLANT", method="baiting")
    assert len(rows) == 1
    # Retired chemical cannot be sprayed.
    chemicals.retire_chemical(store, ACTOR, "PYRETHRIN", reason="superseded")
    with pytest.raises(ConflictError) as exc:
        pests.record_treatment(
            store,
            ACTOR,
            zone_code="PLANT",
            keeper_code="ANA",
            method="fumigation",
            treated_on=DAY,
            chemical_code="PYRETHRIN",
        )
    assert exc.value.code == "chemical_retired"


def test_due_and_report() -> None:
    store = seeded()
    pests.record_inspection(
        store,
        ACTOR,
        "TRAP-1",
        keeper_code="ANA",
        result="catch",
        inspected_on="2023-08-04",
        catch_count=3,
        pest_code="RAT",
    )
    pests.record_inspection(
        store,
        ACTOR,
        "BAIT-1",
        keeper_code="ANA",
        result="activity",
        inspected_on="2023-08-04",
        pest_code="RAT",
    )
    sighting = pests.report_sighting(
        store,
        ACTOR,
        zone_code="CAFE",
        reported_by="ANA",
        description="droppings",
        severity="high",
        pest_code="RAT",
        reported_on=DAY,
    )
    due = pests.due_pests(store, as_of="2023-08-20")
    kinds = {(row["kind"], row["code"]) for row in due}
    assert ("monitor-check", "TRAP-1") in kinds
    assert ("monitor-check", "BAIT-1") in kinds
    assert ("sighting", str(sighting["id"])) in kinds
    assert ("zone-unmonitored", "CAFE") in kinds
    assert all(row["overdue"] for row in due)
    report = pests.pest_report(store, as_of="2023-08-20", days=30)
    assert report["inspections"] == 2
    assert report["catches"] == 3
    assert report["catch_rate_percent"] == 50.0
    assert report["catches_by_pest"][0]["pest_code"] == "RAT"
    assert report["catches_by_zone"][0]["zone_code"] == "REEF-HALL"
    assert report["sightings_reported"] == 1
    assert report["sightings_open"] == 1
    assert report["active_monitors"] == 2
    assert report["overdue_monitors"] == 2
    assert report["unmonitored_zones"] == 1
    with pytest.raises(ValidationError):
        pests.pest_report(store, days=0)


def test_import_invariants() -> None:
    store = seeded()
    pests.record_inspection(
        store,
        ACTOR,
        "TRAP-1",
        keeper_code="ANA",
        result="catch",
        inspected_on="2023-08-04",
        catch_count=1,
        pest_code="RAT",
    )
    assert ops.domain_violations(store) == []
    exported = ops.export_data(store)
    fresh = make_store()
    result = ops.import_data(fresh, ACTOR, exported)
    assert result["counts"]["pest_inspections"] == 1
    assert ops.domain_violations(fresh) == []
    # A hand-corrupted export is refused whole.
    bad = ops.export_data(store)
    bad["tables"]["pest_inspections"][0]["catch_count"] = 0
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
            "pest",
            "profile-create",
            "RAT",
            "--name",
            "Brown rat",
            "--category",
            "rodent",
            "--risk",
            "high",
        )
        == 0
    )
    assert (
        run(
            "pest",
            "zone-create",
            "PLANT",
            "--name",
            "Plant room",
            "--sensitivity",
            "plant-room",
        )
        == 0
    )
    assert (
        run(
            "pest",
            "monitor-create",
            "BAIT-1",
            "--zone",
            "PLANT",
            "--kind",
            "bait-station",
            "--installed-on",
            DAY,
        )
        == 0
    )
    assert (
        run(
            "pest",
            "inspect",
            "BAIT-1",
            "--keeper",
            "ANA",
            "--result",
            "catch",
            "--on",
            "2023-08-04",
            "--catch-count",
            "2",
            "--pest",
            "RAT",
        )
        == 0
    )
    assert run("pest", "profiles") == 0
    assert run("pest", "profile-show", "RAT") == 0
    assert run("pest", "zones") == 0
    assert run("pest", "monitors") == 0
    assert run("pest", "monitor-show", "BAIT-1") == 0
    assert run("pest", "inspections") == 0
    assert (
        run(
            "pest",
            "sighting-report",
            "--zone",
            "PLANT",
            "--keeper",
            "ANA",
            "--description",
            "droppings",
            "--severity",
            "high",
            "--pest",
            "RAT",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("pest", "sightings") == 0
    assert (
        run(
            "pest",
            "treat",
            "--zone",
            "PLANT",
            "--keeper",
            "ANA",
            "--method",
            "baiting",
            "--on",
            "2023-08-04",
            "--sighting",
            "1",
        )
        == 0
    )
    assert run("pest", "treatments") == 0
    assert run("pest", "due", "--as-of", "2023-09-01") == 0
    assert run("pest", "report", "--as-of", "2023-09-01") == 0
    assert (
        run(
            "pest",
            "monitor-remove",
            "BAIT-1",
            "--reason",
            "moved",
            "--on",
            "2023-08-05",
        )
        == 0
    )
    assert run("validate") == 0
    out = capsys.readouterr().out
    assert '"valid": true' in out
