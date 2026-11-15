"""Collection management: institutions, acquisitions, deaccessions."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import collection, keepers, quarantine, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store

CURATOR = "curator-bob"


def seeded() -> Store:
    store = make_store()
    seed_tank(store)
    seed_tank(
        store,
        "QT-1",
        name="Quarantine 1",
        volume_litres=5_000,
        bioload_capacity_kg=50,
    )
    store.conn.execute("UPDATE tanks SET status = 'quarantine' WHERE code = 'QT-1'")
    seed_species(store)
    collection.create_institution(
        store,
        ACTOR,
        code="BAYAQ",
        name="Bay Aquarium",
        country="US",
        contact_email="curator@bay.example",
        accreditation_expires_on="2030-01-01",
    )
    return store


def propose(store: Store, **overrides: object) -> dict:
    kwargs: dict = {
        "species_code": "CLOWN",
        "quantity": 4,
        "institution_code": "BAYAQ",
        "unit_cost": "25.00",
        "transport_cost": "40.00",
        "destination_tank_code": "REEF-1",
        "quarantine_tank_code": "QT-1",
        "expected_on": "2023-08-01",
        "proposed_on": "2023-07-01",
        "rationale": "rebuild the clown group",
    }
    kwargs.update(overrides)
    return collection.propose_acquisition(store, ACTOR, **kwargs)


def resident_group(store: Store, quantity: int = 6) -> dict:
    return specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=quantity,
        acquired_on="2023-01-01",
    )


def test_institution_lifecycle_and_validation() -> None:
    store = seeded()
    row = collection.get_institution(store, "BAYAQ")
    assert row["status"] == "active"
    with pytest.raises(ConflictError):
        collection.create_institution(store, ACTOR, code="BAYAQ", name="Again")
    with pytest.raises(ValidationError):
        collection.create_institution(
            store, ACTOR, code="BADMAIL", name="Bad", contact_email="nope"
        )
    with pytest.raises(NotFoundError):
        collection.get_institution(store, "NOPE")
    with pytest.raises(ValidationError):
        collection.set_institution_status(store, ACTOR, "BAYAQ", "blocked")
    blocked = collection.set_institution_status(
        store, ACTOR, "BAYAQ", "blocked", reason="welfare audit failed"
    )
    assert blocked["status_reason"] == "welfare audit failed"
    with pytest.raises(ConflictError) as exc:
        propose(store)
    assert exc.value.code == "institution_not_active"
    collection.set_institution_status(store, ACTOR, "BAYAQ", "active")
    assert collection.list_institutions(store, status="active")[0]["code"] == "BAYAQ"


def test_acquisition_happy_path_into_quarantine() -> None:
    store = seeded()
    acq = propose(store)
    assert acq["code"] == "ACQ-0001"
    assert acq["total_cost_cents"] == 4 * 2500 + 4000
    assert acq["needs_four_eyes"] is False
    approved = collection.decide_acquisition(
        store, ACTOR, acq["id"], approve=True, on="2023-07-02"
    )
    assert approved["status"] == "approved"
    collection.order_acquisition(store, ACTOR, acq["id"], on="2023-07-03")
    shipped = collection.ship_acquisition(
        store, ACTOR, acq["id"], on="2023-07-30", expected_on="2023-08-01"
    )
    assert shipped["status"] == "in-transit"
    received = collection.receive_acquisition(
        store, ACTOR, acq["id"], specimen_code="CLOWNS-2", on="2023-08-01"
    )
    assert received["status"] == "arrived"
    assert received["specimen_code"] == "CLOWNS-2"
    specimen = specimens.get_specimen(store, "CLOWNS-2")
    assert specimen["status"] == "quarantine"
    assert specimen["tank_code"] == "QT-1"
    assert "ACQ-0001" in specimen["source"]
    case = quarantine.open_case_for(store, "CLOWNS-2")
    assert case is not None and case["observation_days"] == 30
    with pytest.raises(ConflictError) as exc:
        collection.complete_acquisition(store, ACTOR, acq["id"])
    assert exc.value.code == "still_in_quarantine"
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="vet-tech")
    for kind in quarantine.BASE_PANEL:
        quarantine.record_screening(
            store,
            ACTOR,
            "CLOWNS-2",
            test_kind=kind,
            result="negative",
            performed_by="ANA",
            performed_on="2023-08-30",
        )
    quarantine.clear_case(store, ACTOR, "CLOWNS-2", cleared_on="2023-09-01")
    quarantine.release_case(
        store, ACTOR, "CLOWNS-2", "REEF-1", released_on="2023-09-01"
    )
    done = collection.complete_acquisition(store, ACTOR, acq["id"], on="2023-09-02")
    assert done["status"] == "completed"
    detail = collection.get_acquisition(store, acq["id"])
    assert [e["to_status"] for e in detail["events"]] == [
        "proposed",
        "approved",
        "ordered",
        "in-transit",
        "arrived",
        "completed",
    ]


def test_four_eyes_for_expensive_or_threatened() -> None:
    store = seeded()
    pricey = propose(store, unit_cost="300.00")  # 4 x $300 + transport
    assert pricey["needs_four_eyes"] is True
    with pytest.raises(ConflictError) as exc:
        collection.decide_acquisition(store, ACTOR, pricey["id"], approve=True)
    assert exc.value.code == "four_eyes_required"
    ok = collection.decide_acquisition(store, CURATOR, pricey["id"], approve=True)
    assert ok["decided_by"] == CURATOR

    seed_species(
        store,
        "SEAHORSE",
        common_name="Lined Seahorse",
        scientific_name="Hippocampus erectus",
        conservation_status="vulnerable",
        min_group_size=1,
    )
    threatened = propose(store, species_code="SEAHORSE", quantity=2, unit_cost="1.00")
    assert threatened["needs_four_eyes"] is True
    with pytest.raises(ConflictError):
        collection.decide_acquisition(store, ACTOR, threatened["id"], approve=True)


def test_expired_accreditation_cannot_send_threatened() -> None:
    store = seeded()
    collection.create_institution(
        store,
        ACTOR,
        code="OLDZOO",
        name="Old Zoo",
        kind="zoo",
        accreditation_expires_on="2020-01-01",
    )
    seed_species(
        store,
        "SEAHORSE",
        common_name="Lined Seahorse",
        scientific_name="Hippocampus erectus",
        conservation_status="endangered",
        min_group_size=1,
    )
    with pytest.raises(ConflictError) as exc:
        propose(store, species_code="SEAHORSE", institution_code="OLDZOO")
    assert exc.value.code == "accreditation_expired"
    # Least-concern species may still come from them.
    fine = propose(store, institution_code="OLDZOO")
    assert fine["status"] == "proposed"


def test_projected_bioload_blocks_double_promising() -> None:
    store = seeded()
    seed_species(
        store,
        "SHARK",
        common_name="Blacktip Reef Shark",
        scientific_name="Carcharhinus melanopterus",
        temperament="aggressive",
        adult_size_cm=160,
        min_group_size=1,
        bioload_kg=100,
    )
    first = propose(store, species_code="SHARK", quantity=2, unit_cost="10.00")
    collection.decide_acquisition(store, ACTOR, first["id"], approve=True)
    assert collection.projected_bioload_kg(store, "REEF-1") == pytest.approx(200)
    with pytest.raises(ConflictError) as exc:
        propose(store, species_code="SHARK", quantity=1, unit_cost="10.00")
    assert exc.value.code == "bioload_capacity"
    # Cancelling the committed acquisition frees the headroom again.
    collection.cancel_acquisition(store, ACTOR, first["id"], reason="supplier withdrew")
    second = propose(store, species_code="SHARK", quantity=1, unit_cost="10.00")
    assert second["status"] == "proposed"


def test_acquisition_validation_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        propose(store, source_kind="donation", unit_cost="5.00")
    with pytest.raises(ValidationError):
        propose(store, source_kind="loan-in")
    with pytest.raises(ValidationError):
        propose(store, return_due_on="2024-01-01")
    with pytest.raises(ValidationError):
        propose(store, expected_on="2023-06-01")
    with pytest.raises(ConflictError):
        propose(store, quarantine_tank_code="REEF-1")
    loan = propose(
        store, source_kind="loan-in", unit_cost=None, return_due_on="2023-12-01"
    )
    assert loan["return_due_on"] == "2023-12-01"
    with pytest.raises(ValidationError):
        collection.decide_acquisition(store, ACTOR, loan["id"], approve=False)
    rejected = collection.decide_acquisition(
        store, ACTOR, loan["id"], approve=False, reason="no space this year"
    )
    assert rejected["status"] == "rejected"
    with pytest.raises(ConflictError):
        collection.order_acquisition(store, ACTOR, loan["id"])
    with pytest.raises(NotFoundError):
        collection.get_acquisition(store, 999)


def test_receive_requires_quarantine_tank_and_fresh_code() -> None:
    store = seeded()
    resident_group(store)
    acq = propose(store, quarantine_tank_code=None)
    collection.decide_acquisition(store, ACTOR, acq["id"], approve=True)
    with pytest.raises(ValidationError) as exc:
        collection.receive_acquisition(store, ACTOR, acq["id"], specimen_code="NEW-1")
    assert exc.value.code == "quarantine_tank_required"
    with pytest.raises(ConflictError):
        collection.receive_acquisition(
            store,
            ACTOR,
            acq["id"],
            specimen_code="NEW-1",
            quarantine_tank_code="REEF-1",
        )
    with pytest.raises(ConflictError) as exc:
        collection.receive_acquisition(
            store,
            ACTOR,
            acq["id"],
            specimen_code="CLOWNS-1",
            quarantine_tank_code="QT-1",
        )
    assert exc.value.code == "duplicate"


def test_overdue_arrivals_and_loans_in() -> None:
    store = seeded()
    acq = propose(store)
    collection.decide_acquisition(store, ACTOR, acq["id"], approve=True)
    overdue = collection.list_acquisitions(store, overdue_as_of="2023-08-15")
    assert [a["id"] for a in overdue] == [acq["id"]]
    assert collection.list_acquisitions(store, overdue_as_of="2023-07-15") == []

    loan = propose(
        store, source_kind="loan-in", unit_cost=None, return_due_on="2023-10-01"
    )
    collection.decide_acquisition(store, ACTOR, loan["id"], approve=True)
    collection.receive_acquisition(
        store, ACTOR, loan["id"], specimen_code="LOAN-1", on="2023-08-01"
    )
    report = collection.overdue_loans(store, as_of="2023-10-11")
    assert report["total_overdue"] == 1
    assert report["loans_in_overdue"][0]["days_overdue"] == 10


def test_deaccession_transfer_out_whole_group() -> None:
    store = seeded()
    resident_group(store)
    dea = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        institution_code="BAYAQ",
        reason="surplus breeding group",
        proposed_on="2023-07-01",
    )
    assert dea["code"] == "DEA-0001"
    assert dea["quantity"] == 6
    collection.decide_deaccession(
        store, ACTOR, dea["id"], approve=True, on="2023-07-02"
    )
    collection.schedule_deaccession(store, ACTOR, dea["id"], scheduled_on="2023-07-10")
    departed = collection.depart_deaccession(store, ACTOR, dea["id"], on="2023-07-10")
    assert departed["status"] == "completed"
    specimen = specimens.get_specimen(store, "CLOWNS-1")
    assert specimen["status"] == "transferred-out"
    assert specimen["tank_code"] is None
    history = specimens.specimen_history(store, "CLOWNS-1")
    assert "DEA-0001" in history["transfers"][-1]["reason"]


def test_deaccession_partial_split_and_min_group() -> None:
    store = seeded()
    resident_group(store, quantity=3)
    with pytest.raises(ConflictError) as exc:
        collection.propose_deaccession(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            quantity=2,
            institution_code="BAYAQ",
            reason="split the group",
        )
    assert exc.value.code == "min_group_size"  # would strand 1 of min 2
    dea = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        quantity=1,
        institution_code="BAYAQ",
        reason="one surplus male",
    )
    collection.decide_deaccession(store, ACTOR, dea["id"], approve=True)
    collection.depart_deaccession(store, ACTOR, dea["id"])
    assert specimens.get_specimen(store, "CLOWNS-1")["quantity"] == 2


def test_deaccession_claims_and_validation() -> None:
    store = seeded()
    resident_group(store)
    with pytest.raises(ValidationError):
        collection.propose_deaccession(
            store, ACTOR, specimen_code="CLOWNS-1", reason="nowhere to go"
        )
    with pytest.raises(ValidationError):
        collection.propose_deaccession(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            kind="release",
            institution_code="BAYAQ",
            reason="release with a destination?",
        )
    with pytest.raises(ValidationError):
        collection.propose_deaccession(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            kind="loan-out",
            institution_code="BAYAQ",
            reason="loan without a return date",
        )
    first = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        quantity=4,
        institution_code="BAYAQ",
        reason="first claim",
    )
    with pytest.raises(ConflictError) as exc:
        collection.propose_deaccession(
            store,
            ACTOR,
            specimen_code="CLOWNS-1",
            quantity=3,
            institution_code="BAYAQ",
            reason="overlapping claim",
        )
    assert exc.value.code == "already_claimed"
    collection.cancel_deaccession(store, ACTOR, first["id"], reason="changed mind")
    second = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        quantity=3,
        institution_code="BAYAQ",
        reason="now it fits",
    )
    assert second["status"] == "proposed"
    with pytest.raises(ConflictError):
        collection.depart_deaccession(store, ACTOR, second["id"])


def test_loan_out_and_return_into_quarantine() -> None:
    store = seeded()
    resident_group(store)
    dea = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        kind="loan-out",
        institution_code="BAYAQ",
        reason="breeding loan",
        return_due_on="2023-09-01",
        proposed_on="2023-07-01",
    )
    collection.decide_deaccession(store, ACTOR, dea["id"], approve=True)
    departed = collection.depart_deaccession(store, ACTOR, dea["id"], on="2023-07-05")
    assert departed["status"] == "departed"
    overdue = collection.overdue_loans(store, as_of="2023-09-16")
    assert overdue["loans_out_overdue"][0]["days_overdue"] == 15
    returned = collection.return_loan(
        store, ACTOR, dea["id"], quarantine_tank_code="QT-1", on="2023-09-20"
    )
    assert returned["status"] == "returned"
    specimen = specimens.get_specimen(store, "CLOWNS-1")
    assert specimen["status"] == "quarantine"
    assert specimen["quantity"] == 6
    assert quarantine.open_case_for(store, "CLOWNS-1") is not None
    assert collection.overdue_loans(store, as_of="2023-09-21")["total_overdue"] == 0


def test_partial_loan_return_splits_record() -> None:
    store = seeded()
    resident_group(store)
    dea = collection.propose_deaccession(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        kind="loan-out",
        quantity=2,
        institution_code="BAYAQ",
        reason="pair on loan",
        return_due_on="2023-09-01",
    )
    collection.decide_deaccession(store, ACTOR, dea["id"], approve=True)
    collection.depart_deaccession(store, ACTOR, dea["id"])
    assert specimens.get_specimen(store, "CLOWNS-1")["quantity"] == 4
    collection.return_loan(store, ACTOR, dea["id"], quarantine_tank_code="QT-1")
    returnee = specimens.get_specimen(store, f"CLOWNS-1-R{dea['id']}")
    assert returnee["status"] == "quarantine"
    assert returnee["quantity"] == 2
    assert specimens.get_specimen(store, "CLOWNS-1")["status"] == "resident"


def test_quarantine_and_treatment_block_departure() -> None:
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="QT-FISH",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        acquired_on="2023-07-01",
    )
    with pytest.raises(ConflictError) as exc:
        collection.propose_deaccession(
            store,
            ACTOR,
            specimen_code="QT-FISH",
            institution_code="BAYAQ",
            reason="send from quarantine",
        )
    assert exc.value.code == "specimen_in_quarantine"


def test_collection_report() -> None:
    store = seeded()
    resident_group(store)
    acq = propose(store)
    collection.decide_acquisition(store, ACTOR, acq["id"], approve=True)
    report = collection.collection_report(store, as_of="2023-08-15")
    assert report["committed_cases"] == 1
    assert report["committed_cents"] == 14000
    assert report["resident_animals"] == 6
    assert report["species_held"] == 1
    assert report["late_expected_arrivals"] == 1
    assert report["institutions_active"] == 1
    collection.receive_acquisition(
        store, ACTOR, acq["id"], specimen_code="CLOWNS-2", on="2023-08-16"
    )
    windowed = collection.collection_report(
        store, date_from="2023-08-01", date_to="2023-08-31", as_of="2023-08-31"
    )
    assert windowed["arrivals_in_window"] == 1
    assert windowed["animals_arrived_in_window"] == 4
    assert windowed["acquisition_spend_cents"] == 14000
    assert windowed["quarantine_animals"] == 4
    with pytest.raises(ValidationError):
        collection.collection_report(
            store, date_from="2023-09-01", date_to="2023-08-01"
        )
