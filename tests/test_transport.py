"""Transport: packing water, travel fitness, journeys and acclimation."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import (
    biosecurity,
    cli,
    collection,
    compliance,
    health,
    specimens,
    transport,
)
from reefly.errors import ConflictError, NotFoundError, ValidationError

PACK = {"temperature_c": 25.0, "ph": 8.1, "salinity_ppt": 34.0}


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="QT-1", name="Quarantine 1", status="quarantine")
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="male",
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="REEF-1",
        sex="female",
    )
    collection.create_institution(
        store, ACTOR, code="BAYAQ", name="Bay Aquarium", country="EG"
    )
    compliance.create_permit(
        store,
        ACTOR,
        code="MOVE-1",
        name="Animal movement",
        kind="transport",
        authority="City Council",
        reference_number="MV-1",
        issued_on="2026-01-01",
        expires_on="2027-01-01",
    )
    transport.create_container(
        store,
        ACTOR,
        code="BOX-1",
        name="Insulated box 1",
        volume_litres=40,
        max_animals=4,
        oxygen_system="oxygen",
        insulated=True,
    )
    return store


def plan_outbound(store, code="SHIP-1", **overrides):
    kwargs = {
        "code": code,
        "direction": "outbound",
        "purpose": "loan",
        "institution_code": "BAYAQ",
        "departs_on": "2026-07-10",
        "expected_arrival_on": "2026-07-11",
        "permit_code": "MOVE-1",
        "carrier": "AquaMove",
        "transport_cost": "120.50",
    }
    kwargs.update(overrides)
    return transport.plan_shipment(store, ACTOR, **kwargs)


def packed_shipment(store, code="SHIP-1"):
    plan_outbound(store, code=code)
    transport.add_animal(store, ACTOR, code, "CLOWN-1")
    transport.pack_animal(
        store,
        ACTOR,
        code,
        "CLOWN-1",
        container_code="BOX-1",
        packed_on="2026-07-10",
        **PACK,
    )
    return transport.mark_packed(store, ACTOR, code)


def test_outbound_journey_end_to_end():
    store = seeded()
    shipment = packed_shipment(store)
    assert shipment["status"] == "packed"
    assert shipment["animal_count"] == 1
    assert shipment["transport_cost_cents"] == 12050
    assert transport.get_container(store, "BOX-1")["status"] == "in-use"
    with pytest.raises(ConflictError) as exc:
        transport.set_container_status(store, ACTOR, "BOX-1", "maintenance")
    assert exc.value.code == "container_in_use"

    departed = transport.depart(store, ACTOR, "SHIP-1", on="2026-07-10")
    assert departed["status"] == "in-transit"
    clown = specimens.get_specimen(store, "CLOWN-1")
    assert clown["status"] == "transferred-out"
    assert clown["tank_code"] is None

    checkpoint = transport.record_checkpoint(
        store,
        ACTOR,
        "SHIP-1",
        location="Cairo airport",
        temperature_c=25.5,
        on="2026-07-10",
    )
    assert checkpoint["excursion"] == 0
    hot = transport.record_checkpoint(
        store,
        ACTOR,
        "SHIP-1",
        location="tarmac",
        temperature_c=31.0,
        on="2026-07-11",
    )
    assert hot["excursion"] == 1
    overdue = transport.get_shipment(store, "SHIP-1", as_of="2026-07-14")
    assert overdue["overdue"] is True
    assert overdue["days_overdue"] == 3
    assert overdue["excursion_count"] == 1

    arrived = transport.arrive(store, ACTOR, "SHIP-1", on="2026-07-11")
    assert arrived["status"] == "arrived"
    with pytest.raises(ConflictError) as exc:
        transport.complete(store, ACTOR, "SHIP-1", on="2026-07-11")
    assert exc.value.code == "arrival_condition_required"
    transport.record_arrival_condition(
        store, ACTOR, "SHIP-1", "CLOWN-1", condition="good"
    )
    done = transport.complete(store, ACTOR, "SHIP-1", on="2026-07-11")
    assert done["status"] == "completed"
    assert transport.get_container(store, "BOX-1")["status"] == "available"
    report = transport.transport_report(store, as_of="2026-07-12")
    assert report["arrival_conditions"] == {"good": 1}
    assert report["checkpoint_excursions"] == 1
    assert report["transport_cost_cents"] == 12050


def test_packing_water_and_container_capacity():
    store = seeded()
    plan_outbound(store)
    transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    with pytest.raises(ConflictError) as exc:
        transport.pack_animal(
            store,
            ACTOR,
            "SHIP-1",
            "CLOWN-1",
            container_code="BOX-1",
            temperature_c=20.0,
            ph=8.1,
            salinity_ppt=34.0,
        )
    assert exc.value.code == "packing_water"
    with pytest.raises(ConflictError) as exc:
        transport.pack_animal(
            store,
            ACTOR,
            "SHIP-1",
            "CLOWN-1",
            container_code="BOX-1",
            ammonia_mg_l=2.0,
            **PACK,
        )
    assert exc.value.code == "packing_water"
    with pytest.raises(ConflictError) as exc:
        transport.pack_animal(
            store,
            ACTOR,
            "SHIP-1",
            "CLOWN-1",
            container_code="BOX-1",
            dissolved_oxygen_mg_l=3.0,
            **PACK,
        )
    assert exc.value.code == "packing_water"
    # A 4-litre bag cannot hold the 5.5L a clownfish needs.
    transport.create_container(
        store,
        ACTOR,
        code="BAG-1",
        name="Small bag",
        kind="bag",
        volume_litres=4,
        max_animals=1,
    )
    with pytest.raises(ConflictError) as exc:
        transport.pack_animal(
            store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BAG-1", **PACK
        )
    assert exc.value.code == "container_volume"
    species = store.one("SELECT * FROM species WHERE code = 'CLOWN'")
    assert transport.required_litres(species, 2) == 11.0
    with pytest.raises(ConflictError) as exc:
        transport.mark_packed(store, ACTOR, "SHIP-1")
    assert exc.value.code == "not_all_packed"
    transport.pack_animal(
        store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BOX-1", **PACK
    )
    with pytest.raises(ConflictError) as exc:
        transport.pack_animal(
            store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BOX-1", **PACK
        )
    assert exc.value.code == "already_packed"


def test_unfit_animals_do_not_travel():
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-Q",
        species_code="CLOWN",
        tank_code="QT-1",
        quarantine_days=30,
    )
    plan_outbound(store)
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-Q")
    assert exc.value.code == "specimen_in_quarantine"

    health.record_check(
        store, ACTOR, "CLOWN-1", condition="poor", checked_on="2026-07-09"
    )
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    assert exc.value.code == "specimen_unfit"
    health.record_check(
        store, ACTOR, "CLOWN-1", condition="good", checked_on="2026-07-10"
    )
    transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    assert exc.value.code == "duplicate_animal"
    plan_outbound(store, code="SHIP-2")
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-2", "CLOWN-1")
    assert exc.value.code == "already_shipping"
    # Fitness is re-checked at departure, not only at manifest time.
    transport.pack_animal(
        store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BOX-1", **PACK
    )
    transport.mark_packed(store, ACTOR, "SHIP-1")
    health.record_check(
        store, ACTOR, "CLOWN-1", condition="critical", checked_on="2026-07-11"
    )
    with pytest.raises(ConflictError) as exc:
        transport.depart(store, ACTOR, "SHIP-1", on="2026-07-11")
    assert exc.value.code == "specimen_unfit"


def test_biosecurity_restricted_tank_blocks_manifest():
    store = seeded()
    biosecurity.create_threat(
        store,
        ACTOR,
        code="ICH",
        name="Marine ich",
        kind="parasite",
        fallow_days=30,
    )
    biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-1",
        threat_code="ICH",
        tank_code="REEF-1",
        detected_on="2026-07-01",
    )
    biosecurity.record_observation(
        store,
        ACTOR,
        "OB-1",
        result="positive",
        observed_on="2026-07-01",
        specimen_code="CLOWN-1",
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "confirmed", on="2026-07-01")
    plan_outbound(store)
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-2")
    assert exc.value.code == "tank_restricted"


def test_plan_guards_permit_institution_and_dates():
    store = seeded()
    with pytest.raises(ValidationError):
        plan_outbound(store, expected_arrival_on="2026-07-09")
    with pytest.raises(ValidationError):
        plan_outbound(store, purpose="return")
    with pytest.raises(NotFoundError):
        plan_outbound(store, institution_code="NOPE")
    compliance.create_permit(
        store,
        ACTOR,
        code="FOOD-1",
        name="Cafe licence",
        kind="food-service",
        authority="City Council",
        reference_number="FD-1",
        issued_on="2026-01-01",
        expires_on="2027-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        plan_outbound(store, permit_code="FOOD-1")
    assert exc.value.code == "permit_wrong_kind"
    compliance.create_permit(
        store,
        ACTOR,
        code="OLD-1",
        name="Old movement permit",
        kind="transport",
        authority="City Council",
        reference_number="MV-0",
        issued_on="2025-01-01",
        expires_on="2025-12-31",
    )
    with pytest.raises(ConflictError) as exc:
        plan_outbound(store, permit_code="OLD-1")
    assert exc.value.code == "permit_not_valid"
    collection.set_institution_status(
        store, ACTOR, "BAYAQ", "suspended", reason="paperwork"
    )
    with pytest.raises(ConflictError) as exc:
        plan_outbound(store)
    assert exc.value.code == "institution_not_active"


def test_return_journey_acclimates_into_quarantine():
    store = seeded()
    packed_shipment(store)
    transport.depart(store, ACTOR, "SHIP-1", on="2026-07-10")
    transport.arrive(store, ACTOR, "SHIP-1", on="2026-07-11")
    transport.record_arrival_condition(
        store, ACTOR, "SHIP-1", "CLOWN-1", condition="excellent"
    )
    transport.complete(store, ACTOR, "SHIP-1", on="2026-07-11")

    with pytest.raises(ValidationError):
        transport.plan_shipment(
            store,
            ACTOR,
            code="SHIP-R",
            direction="return",
            purpose="return",
            institution_code="BAYAQ",
            departs_on="2026-09-01",
            expected_arrival_on="2026-09-02",
        )
    with pytest.raises(ConflictError) as exc:
        transport.plan_shipment(
            store,
            ACTOR,
            code="SHIP-R",
            direction="return",
            purpose="return",
            institution_code="BAYAQ",
            departs_on="2026-09-01",
            expected_arrival_on="2026-09-02",
            destination_tank_code="REEF-1",
        )
    assert exc.value.code == "tank_not_quarantine"
    transport.plan_shipment(
        store,
        ACTOR,
        code="SHIP-R",
        direction="return",
        purpose="return",
        institution_code="BAYAQ",
        departs_on="2026-09-01",
        expected_arrival_on="2026-09-02",
        destination_tank_code="QT-1",
        permit_code="MOVE-1",
    )
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-R", "CLOWN-2")
    assert exc.value.code == "specimen_not_away"
    transport.add_animal(store, ACTOR, "SHIP-R", "CLOWN-1")
    transport.pack_animal(
        store, ACTOR, "SHIP-R", "CLOWN-1", container_code="BOX-1", **PACK
    )
    transport.mark_packed(store, ACTOR, "SHIP-R")
    transport.depart(store, ACTOR, "SHIP-R", on="2026-09-01")
    arrived = transport.arrive(store, ACTOR, "SHIP-R", on="2026-09-02")
    assert arrived["status"] == "acclimating"
    transport.record_arrival_condition(
        store, ACTOR, "SHIP-R", "CLOWN-1", condition="stressed"
    )
    with pytest.raises(ConflictError) as exc:
        transport.complete(store, ACTOR, "SHIP-R", on="2026-09-02")
    assert exc.value.code == "acclimation_required"
    step = transport.record_acclimation(
        store,
        ACTOR,
        "SHIP-R",
        "CLOWN-1",
        bag_temperature_c=23.0,
        tank_temperature_c=25.0,
        bag_salinity_ppt=30.0,
        tank_salinity_ppt=34.0,
        minutes=20,
        on="2026-09-02",
    )
    assert step["within_tolerance"] == 0
    assert step["temperature_delta_c"] == 2.0
    with pytest.raises(ConflictError) as exc:
        transport.complete(store, ACTOR, "SHIP-R", on="2026-09-02")
    assert exc.value.code == "acclimation_incomplete"
    step = transport.record_acclimation(
        store,
        ACTOR,
        "SHIP-R",
        "CLOWN-1",
        bag_temperature_c=24.8,
        tank_temperature_c=25.0,
        bag_salinity_ppt=33.5,
        tank_salinity_ppt=34.0,
        minutes=90,
        on="2026-09-02",
    )
    assert step["within_tolerance"] == 1
    done = transport.complete(
        store, ACTOR, "SHIP-R", on="2026-09-02", quarantine_days=21
    )
    assert done["status"] == "completed"
    clown = specimens.get_specimen(store, "CLOWN-1")
    assert clown["status"] == "quarantine"
    assert clown["tank_code"] == "QT-1"
    case = store.one(
        "SELECT * FROM quarantine_cases WHERE specimen_code = 'CLOWN-1'"
        " AND status = 'observing'"
    )
    assert case["observation_days"] == 21
    assert len(transport.list_acclimation(store, "SHIP-R")) == 2


def test_linked_deaccession_advances_with_shipment():
    store = seeded()
    deaccession = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="loan-out",
        institution_code="BAYAQ",
        reason="breeding loan",
        return_due_on="2026-12-01",
        proposed_on="2026-07-01",
    )
    with pytest.raises(ConflictError) as exc:
        plan_outbound(store, deaccession_code=deaccession["code"])
    assert exc.value.code == "deaccession_not_ready"
    collection.decide_deaccession(
        store, "curator-sam", deaccession["id"], approve=True, on="2026-07-02"
    )
    plan_outbound(store, deaccession_code=deaccession["code"])
    with pytest.raises(ConflictError) as exc:
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-2")
    assert exc.value.code == "deaccession_mismatch"
    transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    transport.pack_animal(
        store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BOX-1", **PACK
    )
    transport.mark_packed(store, ACTOR, "SHIP-1")
    transport.depart(store, ACTOR, "SHIP-1", on="2026-07-10")
    row = collection.get_deaccession(store, deaccession["id"])
    assert row["status"] == "departed"
    assert row["departed_on"] == "2026-07-10"


def test_cancel_releases_container_and_manifest_rules():
    store = seeded()
    plan_outbound(store)
    transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-1")
    transport.pack_animal(
        store, ACTOR, "SHIP-1", "CLOWN-1", container_code="BOX-1", **PACK
    )
    with pytest.raises(ValidationError):
        transport.cancel(store, ACTOR, "SHIP-1", reason="")
    cancelled = transport.cancel(
        store, ACTOR, "SHIP-1", reason="flight cancelled", on="2026-07-10"
    )
    assert cancelled["status"] == "cancelled"
    assert transport.get_container(store, "BOX-1")["status"] == "available"
    with pytest.raises(ConflictError):
        transport.add_animal(store, ACTOR, "SHIP-1", "CLOWN-2")
    # The animal is free to ship on a fresh plan after cancellation.
    plan_outbound(store, code="SHIP-9")
    transport.add_animal(store, ACTOR, "SHIP-9", "CLOWN-1")
    removed = transport.remove_animal(store, ACTOR, "SHIP-9", "CLOWN-1")
    assert removed["animal_count"] == 0
    with pytest.raises(NotFoundError):
        transport.remove_animal(store, ACTOR, "SHIP-9", "CLOWN-1")
    with pytest.raises(ConflictError) as exc:
        transport.mark_packed(store, ACTOR, "SHIP-9")
    assert exc.value.code == "manifest_empty"


def test_death_in_transit_records_mortality():
    store = seeded()
    packed_shipment(store)
    transport.depart(store, ACTOR, "SHIP-1", on="2026-07-10")
    transport.arrive(store, ACTOR, "SHIP-1", on="2026-07-11")
    transport.record_arrival_condition(
        store,
        ACTOR,
        "SHIP-1",
        "CLOWN-1",
        condition="deceased",
        notes="found dead on opening",
    )
    transport.complete(store, ACTOR, "SHIP-1", on="2026-07-11")
    clown = specimens.get_specimen(store, "CLOWN-1")
    assert clown["status"] == "deceased"
    mortality = store.one(
        "SELECT * FROM mortality_records WHERE specimen_code = 'CLOWN-1'"
    )
    assert "SHIP-1" in mortality["cause"]


def test_cli_transport_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*args):
        assert cli.main([*base, *args]) == 0
        return capsys.readouterr().out

    run("init")
    run(
        "exhibit",
        "create",
        "REEF",
        "--name",
        "Reef Gallery",
        "--visitor-capacity",
        "400",
    )
    run(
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
        "--temp-min-c",
        "23",
        "--temp-max-c",
        "27",
        "--bioload-capacity-kg",
        "250",
    )
    run(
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
        "semi-aggressive",
        "--adult-size-cm",
        "11",
        "--min-group-size",
        "1",
    )
    run("specimen", "create", "CLOWN-1", "--species", "CLOWN", "--tank", "REEF-1")
    run("institution", "create", "BAYAQ", "--name", "Bay Aquarium")
    out = run(
        "transport",
        "container-create",
        "BOX-1",
        "--name",
        "Box",
        "--volume-litres",
        "40",
        "--max-animals",
        "4",
    )
    assert "BOX-1" in out
    run(
        "transport",
        "plan",
        "SHIP-1",
        "--direction",
        "outbound",
        "--purpose",
        "loan",
        "--institution",
        "BAYAQ",
        "--departs-on",
        "2026-07-10",
        "--expected-arrival-on",
        "2026-07-11",
    )
    run("transport", "add", "SHIP-1", "CLOWN-1")
    run(
        "transport",
        "pack",
        "SHIP-1",
        "CLOWN-1",
        "--container",
        "BOX-1",
        "--temperature",
        "25",
        "--ph",
        "8.1",
        "--salinity",
        "34",
    )
    run("transport", "packed", "SHIP-1")
    out = run("--json", "transport", "shipments", "--status", "packed")
    assert "SHIP-1" in out
    out = run("transport", "report", "--as-of", "2026-07-10")
    assert "live_shipments" in out
    # Unknown shipment is a negative answer (exit 1), bad input is 2.
    assert cli.main([*base, "transport", "show", "NOPE-1"]) == 1
    capsys.readouterr()
    assert (
        cli.main(
            [
                *base,
                "transport",
                "plan",
                "SHIP-2",
                "--direction",
                "sideways",
                "--purpose",
                "loan",
                "--institution",
                "BAYAQ",
                "--departs-on",
                "2026-07-10",
                "--expected-arrival-on",
                "2026-07-11",
            ]
        )
        == 2
    )
    capsys.readouterr()
