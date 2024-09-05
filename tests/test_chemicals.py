"""Chemicals: segregation, dispensing, spills, counts, disposal."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import chemicals, keepers, ops, safety
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    chemicals.create_area(
        store,
        ACTOR,
        code="STORE-A",
        name="Acid store",
        location="plant room",
        ventilated=True,
        bunded=True,
        max_temp_c=25,
    )
    chemicals.create_area(
        store,
        ACTOR,
        code="STORE-B",
        name="General store",
        location="back of house",
        ventilated=True,
        bunded=True,
        max_temp_c=30,
    )
    chemicals.create_area(
        store, ACTOR, code="SHELF", name="Open shelf", location="corridor"
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="HCL",
        name="Hydrochloric acid 10%",
        hazard_class="corrosive-acid",
        unit="litre",
        signal_word="danger",
        ppe="goggles, gloves",
        sds_reference="SDS-HCL-2023",
        sds_reviewed_on=DAY,
        reorder_level=5,
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="NAOH",
        name="Sodium hydroxide",
        hazard_class="corrosive-alkali",
        unit="kg",
        signal_word="danger",
        sds_reviewed_on=DAY,
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="HYPO",
        name="Sodium hypochlorite",
        hazard_class="oxidiser",
        unit="litre",
        sds_reviewed_on=DAY,
        max_storage_temp_c=25,
    )
    chemicals.create_chemical(
        store,
        ACTOR,
        code="BUFFER",
        name="Alkalinity buffer",
        hazard_class="general",
        unit="kg",
        signal_word="none",
        sds_reviewed_on=DAY,
    )
    return store


def receive_acid(store, quantity=20):
    return chemicals.receive_container(
        store,
        ACTOR,
        chemical_code="HCL",
        area_code="STORE-A",
        quantity=quantity,
        received_on=DAY,
        expires_on="2024-08-03",
        cost_cents=6000,
    )


def test_chemical_validation_and_sds():
    store = seeded()
    with pytest.raises(ValidationError):
        chemicals.create_chemical(
            store,
            ACTOR,
            code="BAD",
            name="Mystery acid",
            hazard_class="corrosive-acid",
            unit="litre",
            signal_word="none",
        )
    chemical = chemicals.get_chemical(store, "HCL", as_of=DAY)
    assert chemical["sds_overdue"] is False
    assert chemical["sds_review_due_on"] == "2024-08-02"
    later = chemicals.get_chemical(store, "HCL", as_of="2024-09-01")
    assert later["sds_overdue"] is True
    reviewed = chemicals.record_sds_review(
        store, ACTOR, "HCL", keeper_code="ANA", reviewed_on="2024-09-02"
    )
    assert reviewed["sds_overdue"] is False
    with pytest.raises(NotFoundError):
        chemicals.get_chemical(store, "NOPE")


def test_segregation_and_facility_rules():
    store = seeded()
    receive_acid(store)
    # Alkali cannot join the acid store.
    with pytest.raises(ConflictError) as exc:
        chemicals.receive_container(
            store,
            ACTOR,
            chemical_code="NAOH",
            area_code="STORE-A",
            quantity=10,
            received_on=DAY,
        )
    assert exc.value.code == "segregation_violation"
    # Oxidiser cannot join acid either.
    with pytest.raises(ConflictError):
        chemicals.receive_container(
            store,
            ACTOR,
            chemical_code="HYPO",
            area_code="STORE-A",
            quantity=10,
            received_on=DAY,
        )
    # Corrosive needs bunding: the open shelf refuses.
    with pytest.raises(ConflictError) as exc:
        chemicals.receive_container(
            store,
            ACTOR,
            chemical_code="NAOH",
            area_code="SHELF",
            quantity=10,
            received_on=DAY,
        )
    assert exc.value.code == "bund_required"
    # Hypochlorite max 25C; STORE-B reaches 30C.
    with pytest.raises(ConflictError) as exc:
        chemicals.receive_container(
            store,
            ACTOR,
            chemical_code="HYPO",
            area_code="STORE-B",
            quantity=10,
            received_on=DAY,
        )
    assert exc.value.code == "storage_too_warm"
    # General buffer can live anywhere, including with acid.
    buffer = chemicals.receive_container(
        store,
        ACTOR,
        chemical_code="BUFFER",
        area_code="STORE-A",
        quantity=25,
        received_on=DAY,
    )
    assert buffer["status"] == "in-stock"
    assert ops.domain_violations(store) == []


def test_dispense_return_and_expiry():
    store = seeded()
    container = receive_acid(store)
    dispensed = chemicals.dispense(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        quantity=2.5,
        moved_on="2023-08-04",
        tank_code="REEF-1",
    )
    assert dispensed["quantity"] == 17.5
    assert dispensed["status"] == "in-use"
    assert dispensed["opened_on"] == "2023-08-04"
    with pytest.raises(ConflictError):
        chemicals.dispense(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            quantity=99,
            moved_on="2023-08-04",
        )
    returned = chemicals.return_to_container(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        quantity=1,
        moved_on="2023-08-04",
    )
    assert returned["quantity"] == 18.5
    with pytest.raises(ConflictError) as exc:
        chemicals.return_to_container(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            quantity=2,
            moved_on="2023-08-04",
        )
    assert exc.value.code == "over_return"
    with pytest.raises(ConflictError) as exc:
        chemicals.dispense(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            quantity=1,
            moved_on="2024-08-04",
        )
    assert exc.value.code == "container_expired"
    movements = chemicals.list_movements(store, container_id=container["id"])
    assert [m["kind"] for m in movements] == ["return", "dispense"]


def test_spill_quarantines_and_raises_incident():
    store = seeded()
    container = receive_acid(store)
    result = chemicals.record_spill(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        quantity=6,
        moved_on="2023-08-05",
        description="drum knocked over",
    )
    assert result["quantity"] == 14
    assert result["status"] == "quarantined"
    incident = safety.get_incident(store, result["incident_id"])
    assert incident["kind"] == "chemical-spill"
    assert incident["severity"] == "critical"
    assert incident["regulatory_required"] is True
    with pytest.raises(ConflictError) as exc:
        chemicals.dispense(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            quantity=1,
            moved_on="2023-08-06",
        )
    assert exc.value.code == "container_quarantined"
    cleared = chemicals.clear_quarantine(
        store,
        ACTOR,
        container["id"],
        keeper_code="BEN",
        reason="inspected, drum sound",
    )
    assert cleared["status"] == "in-use"
    assert ops.domain_violations(store) == []


def test_transfer_and_disposal_rules():
    store = seeded()
    container = receive_acid(store)
    alkali = chemicals.receive_container(
        store,
        ACTOR,
        chemical_code="NAOH",
        area_code="STORE-B",
        quantity=10,
        received_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        chemicals.transfer_container(
            store,
            ACTOR,
            alkali["id"],
            keeper_code="ANA",
            to_area_code="STORE-A",
            moved_on="2023-08-04",
        )
    assert exc.value.code == "segregation_violation"
    with pytest.raises(ConflictError) as exc:
        chemicals.dispose_container(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            method="diluted-drain",
            moved_on="2023-08-04",
        )
    assert exc.value.code == "drain_forbidden"
    disposed = chemicals.dispose_container(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        method="licensed-waste",
        moved_on="2023-08-04",
        reason="contaminated",
    )
    assert disposed["status"] == "disposed"
    assert disposed["quantity"] == 0
    # General chemical may go to drain.
    buffer = chemicals.receive_container(
        store,
        ACTOR,
        chemical_code="BUFFER",
        area_code="SHELF",
        quantity=5,
        received_on=DAY,
    )
    chemicals.dispose_container(
        store,
        ACTOR,
        buffer["id"],
        keeper_code="ANA",
        method="diluted-drain",
        moved_on="2023-08-04",
    )
    assert ops.domain_violations(store) == []


def test_count_reconciliation():
    store = seeded()
    container = receive_acid(store)
    with pytest.raises(ValidationError) as exc:
        chemicals.count_container(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            counted_quantity=15,
            moved_on="2023-08-10",
        )
    assert exc.value.code == "reason_required"
    counted = chemicals.count_container(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        counted_quantity=15,
        moved_on="2023-08-10",
        reason="evaporation and decanting losses",
    )
    assert counted["quantity"] == 15
    assert counted["variance"] == -5
    with pytest.raises(ConflictError):
        chemicals.count_container(
            store,
            ACTOR,
            container["id"],
            keeper_code="ANA",
            counted_quantity=25,
            moved_on="2023-08-11",
            reason="miscount",
        )


def test_retire_close_and_due_report():
    store = seeded()
    container = receive_acid(store, quantity=3)
    with pytest.raises(ConflictError):
        chemicals.retire_chemical(store, ACTOR, "HCL", reason="switching")
    with pytest.raises(ConflictError):
        chemicals.close_area(store, ACTOR, "STORE-A", reason="refit")
    due = chemicals.due_chemicals(store, as_of=DAY)
    assert any(row["code"] == "HCL" and "reorder" in row["reason"] for row in due)
    chemicals.dispense(
        store,
        ACTOR,
        container["id"],
        keeper_code="ANA",
        quantity=3,
        moved_on=DAY,
    )
    retired = chemicals.retire_chemical(
        store, ACTOR, "HCL", reason="switched to citric"
    )
    assert retired["status"] == "retired"
    closed = chemicals.close_area(store, ACTOR, "STORE-A", reason="refit")
    assert closed["status"] == "closed"
    report = chemicals.chemical_report(store, as_of=DAY)
    assert report["containers_on_site"] == 0
    assert report["movements_by_kind"][0]["kind"] == "dispense"


def test_expiring_container_due():
    store = seeded()
    chemicals.receive_container(
        store,
        ACTOR,
        chemical_code="BUFFER",
        area_code="SHELF",
        quantity=5,
        received_on=DAY,
        expires_on="2023-08-20",
    )
    due = chemicals.due_chemicals(store, as_of=DAY)
    assert any("expires in 17" in row["reason"] for row in due)
    due = chemicals.due_chemicals(store, as_of="2023-08-21")
    assert any("expired on" in row["reason"] for row in due)


def test_cli_chemical_flow(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    assert (
        main(base + ["keeper", "create", "ANA", "--name", "Ana", "--role", "keeper"])
        == 0
    )
    assert (
        main(
            base
            + [
                "chemical",
                "area-create",
                "STORE-A",
                "--name",
                "Acid store",
                "--ventilated",
                "--bunded",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "chemical",
                "create",
                "HCL",
                "--name",
                "Hydrochloric acid",
                "--hazard-class",
                "corrosive-acid",
                "--unit",
                "litre",
                "--signal-word",
                "danger",
                "--sds-reviewed-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "chemical",
                "receive",
                "--chemical",
                "HCL",
                "--area",
                "STORE-A",
                "--quantity",
                "20",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "chemical",
                "dispense",
                "1",
                "--keeper",
                "ANA",
                "--quantity",
                "2",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(base + ["--json", "chemical", "report"]) == 0
    assert "containers_on_site" in capsys.readouterr().out
    assert main(base + ["chemical", "due", "--as-of", DAY]) == 0
    assert main(base + ["validate"]) == 0
