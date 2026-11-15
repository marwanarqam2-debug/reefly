"""Acoustics: profiles, budgets, sensors, exceedances, mitigations."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import acoustics, equipment, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2", name="Nursery Tank")
    seed_species(store)
    seed_species(
        store,
        code="SEAHORSE",
        common_name="Lined Seahorse",
        scientific_name="Hippocampus erectus",
        adult_size_cm=15,
        min_group_size=2,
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
        code="HORSES-1",
        species_code="SEAHORSE",
        tank_code="REEF-1",
        quantity=4,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    acoustics.set_profile(
        store,
        ACTOR,
        species_code="CLOWN",
        sensitivity="moderate",
        max_rms_db=130,
        max_peak_db=155,
    )
    acoustics.set_profile(
        store,
        ACTOR,
        species_code="SEAHORSE",
        sensitivity="very-high",
        max_rms_db=112,
        max_peak_db=140,
    )
    acoustics.create_sensor(
        store,
        ACTOR,
        code="HYD-1",
        tank_code="REEF-1",
        name="Reef hydrophone",
        position="behind rockwork",
        installed_on=DAY,
    )
    return store


def test_profile_caps_and_validation():
    store = seeded()
    profile = acoustics.get_profile(store, "SEAHORSE")
    assert profile["sensitivity"] == "very-high"
    assert profile["common_name"] == "Lined Seahorse"
    with pytest.raises(ValidationError) as exc:
        acoustics.set_profile(
            store,
            ACTOR,
            species_code="SEAHORSE",
            sensitivity="very-high",
            max_rms_db=120,
            max_peak_db=145,
        )
    assert exc.value.code == "sensitivity_cap"
    with pytest.raises(ValidationError):
        acoustics.set_profile(
            store,
            ACTOR,
            species_code="CLOWN",
            sensitivity="low",
            max_rms_db=140,
            max_peak_db=139,
        )
    with pytest.raises(ValidationError):
        acoustics.set_profile(
            store,
            ACTOR,
            species_code="CLOWN",
            sensitivity="high",
            max_rms_db=120,
            max_peak_db=165,
        )
    # Updating a profile replaces it in place.
    updated = acoustics.set_profile(
        store,
        ACTOR,
        species_code="CLOWN",
        sensitivity="high",
        max_rms_db=124,
        max_peak_db=150,
        notes="revised after review",
    )
    assert updated["max_rms_db"] == 124
    assert len(acoustics.list_profiles(store)) == 2
    assert len(acoustics.list_profiles(store, sensitivity="high")) == 1
    seed_species(
        store,
        code="TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        adult_size_cm=30,
    )
    with pytest.raises(NotFoundError):
        acoustics.get_profile(store, "TANG")


def test_budget_is_minimum_of_residents():
    store = seeded()
    budget = acoustics.tank_budget(store, "REEF-1")
    assert budget["budget_rms_db"] == 112
    assert budget["budget_peak_db"] == 140
    assert budget["basis"] == "residents"
    assert budget["limiting_species"] == ["SEAHORSE"]
    assert budget["unprofiled_species"] == []
    # Empty tank falls back to the documented default.
    empty = acoustics.tank_budget(store, "REEF-2")
    assert empty["basis"] == "default"
    assert empty["budget_rms_db"] == acoustics.DEFAULT_BUDGET_RMS_DB
    # An unprofiled resident is named, not silently ignored.
    seed_species(
        store,
        code="TANG",
        common_name="Blue Tang",
        scientific_name="Paracanthurus hepatus",
        adult_size_cm=30,
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TANG-1",
        species_code="TANG",
        tank_code="REEF-1",
        quantity=1,
    )
    budget = acoustics.tank_budget(store, "REEF-1")
    assert budget["unprofiled_species"] == ["TANG"]
    unprofiled = acoustics.unprofiled_species(store)
    assert unprofiled[0]["species_code"] == "TANG"
    assert unprofiled[0]["animals"] == 1


def test_sensor_lifecycle_and_calibration():
    store = seeded()
    sensor = acoustics.get_sensor(store, "HYD-1", as_of=DAY)
    assert sensor["status"] == "active"
    assert sensor["next_calibration_due_on"] == "2024-08-03"
    assert sensor["check_overdue"] is False
    later = acoustics.get_sensor(store, "HYD-1", as_of="2023-08-20")
    assert later["check_overdue"] is True
    with pytest.raises(ConflictError):
        acoustics.create_sensor(
            store, ACTOR, code="HYD-1", tank_code="REEF-1", name="dup"
        )
    calibrated = acoustics.record_calibration(
        store, ACTOR, "HYD-1", keeper_code="ANA", calibrated_on="2023-08-10"
    )
    assert calibrated["next_calibration_due_on"] == "2024-08-10"
    with pytest.raises(ValidationError):
        acoustics.record_calibration(
            store,
            ACTOR,
            "HYD-1",
            keeper_code="ANA",
            calibrated_on="2023-08-09",
        )
    acoustics.set_sensor_status(store, ACTOR, "HYD-1", "maintenance")
    with pytest.raises(ConflictError):
        acoustics.record_reading(
            store,
            ACTOR,
            sensor_code="HYD-1",
            keeper_code="ANA",
            rms_db=100,
            peak_db=120,
            read_on=DAY,
        )
    acoustics.set_sensor_status(store, ACTOR, "HYD-1", "active")
    with pytest.raises(ValidationError):
        acoustics.set_sensor_status(store, ACTOR, "HYD-1", "decommissioned")
    retired = acoustics.set_sensor_status(
        store, ACTOR, "HYD-1", "decommissioned", reason="cable fault"
    )
    assert retired["status"] == "decommissioned"
    with pytest.raises(ConflictError):
        acoustics.set_sensor_status(store, ACTOR, "HYD-1", "active")
    with pytest.raises(NotFoundError):
        acoustics.get_sensor(store, "NOPE-1")


def test_readings_open_and_extend_exceedance():
    store = seeded()
    quiet = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=105,
        peak_db=128,
        read_on=DAY,
        read_time="08:00",
    )
    assert quiet["compliant"] is True
    assert quiet["budget_rms_db"] == 112
    loud = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=118,
        peak_db=145,
        read_on=DAY,
        read_time="10:00",
        dominant_source="pump",
    )
    assert loud["compliant"] is False
    exceedance_id = loud["exceedance_id"]
    assert exceedance_id is not None
    worse = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="BEN",
        rms_db=124,
        peak_db=150,
        read_on="2023-08-04",
        dominant_source="pump",
    )
    assert worse["exceedance_id"] == exceedance_id
    exceedance = acoustics.get_exceedance(store, exceedance_id)
    assert exceedance["reading_count"] == 2
    assert exceedance["worst_rms_db"] == 124
    assert exceedance["severity"] == "critical"  # 12 dB over RMS budget
    assert exceedance["rms_over_db"] == 12
    # Chronology is enforced per sensor.
    with pytest.raises(ValidationError):
        acoustics.record_reading(
            store,
            ACTOR,
            sensor_code="HYD-1",
            keeper_code="ANA",
            rms_db=100,
            peak_db=120,
            read_on=DAY,
            read_time="07:00",
        )
    with pytest.raises(ValidationError):
        acoustics.record_reading(
            store,
            ACTOR,
            sensor_code="HYD-1",
            keeper_code="ANA",
            rms_db=120,
            peak_db=110,
            read_on="2023-08-05",
        )
    readings = acoustics.list_readings(store, tank_code="REEF-1")
    assert len(readings) == 3
    assert len(acoustics.list_readings(store, compliant=False)) == 2


def test_reading_equipment_must_serve_tank():
    store = seeded()
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Return pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on=DAY,
        maintenance_interval_days=90,
    )
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-2",
        name="Nursery pump",
        kind="pump",
        tank_code="REEF-2",
        installed_on=DAY,
        maintenance_interval_days=90,
    )
    reading = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=116,
        peak_db=138,
        read_on=DAY,
        dominant_source="pump",
        equipment_code="PUMP-1",
    )
    assert reading["equipment_code"] == "PUMP-1"
    with pytest.raises(ConflictError) as exc:
        acoustics.record_reading(
            store,
            ACTOR,
            sensor_code="HYD-1",
            keeper_code="ANA",
            rms_db=116,
            peak_db=138,
            read_on="2023-08-04",
            dominant_source="pump",
            equipment_code="PUMP-2",
        )
    assert exc.value.code == "equipment_not_in_tank"


def test_resolution_needs_mitigation_and_quiet_proof():
    store = seeded()
    loud = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=125,
        peak_db=148,
        read_on=DAY,
        dominant_source="chiller",
    )
    exceedance_id = loud["exceedance_id"]
    acoustics.acknowledge_exceedance(
        store, ACTOR, exceedance_id, keeper_code="BEN", acknowledged_on=DAY
    )
    with pytest.raises(ConflictError):
        acoustics.acknowledge_exceedance(store, ACTOR, exceedance_id, keeper_code="BEN")
    # Critical: no completed mitigation yet.
    with pytest.raises(ConflictError) as exc:
        acoustics.resolve_exceedance(
            store,
            ACTOR,
            exceedance_id,
            keeper_code="BEN",
            mitigation="fitted mounts",
            resolved_on="2023-08-05",
        )
    assert exc.value.code == "mitigation_required"
    mitigation = acoustics.add_mitigation(
        store,
        ACTOR,
        exceedance_id,
        kind="isolation-mount",
        description="Fit anti-vibration mounts under chiller",
        owner_code="ANA",
        due_on="2023-08-06",
        cost_cents=4500,
    )
    assert (
        acoustics.get_mitigation(store, mitigation["id"], as_of=DAY)["overdue"] is False
    )
    # Mitigation done but tank not yet measured quiet.
    acoustics.complete_mitigation(
        store,
        ACTOR,
        mitigation["id"],
        keeper_code="ANA",
        completed_on="2023-08-05",
    )
    with pytest.raises(ConflictError) as exc:
        acoustics.resolve_exceedance(
            store,
            ACTOR,
            exceedance_id,
            keeper_code="BEN",
            mitigation="fitted mounts",
            resolved_on="2023-08-05",
        )
    assert exc.value.code == "recovery_unproven"
    acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=108,
        peak_db=130,
        read_on="2023-08-06",
    )
    resolved = acoustics.resolve_exceedance(
        store,
        ACTOR,
        exceedance_id,
        keeper_code="BEN",
        mitigation="isolation mounts fitted; tank back under budget",
        resolved_on="2023-08-06",
    )
    assert resolved["status"] == "resolved"
    assert resolved["done_mitigations"] == 1
    with pytest.raises(ConflictError):
        acoustics.add_mitigation(
            store,
            ACTOR,
            exceedance_id,
            kind="barrier",
            description="too late",
            owner_code="ANA",
            due_on="2023-08-07",
        )
    assert ops.domain_violations(store) == []


def test_warning_resolves_without_mitigation_action():
    store = seeded()
    loud = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=115,
        peak_db=142,
        read_on=DAY,
        dominant_source="visitor",
    )
    exceedance = acoustics.get_exceedance(store, loud["exceedance_id"])
    assert exceedance["severity"] == "warning"
    acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=104,
        peak_db=126,
        read_on="2023-08-04",
    )
    resolved = acoustics.resolve_exceedance(
        store,
        ACTOR,
        loud["exceedance_id"],
        keeper_code="BEN",
        mitigation="school group moved on; levels normal",
        resolved_on="2023-08-04",
    )
    assert resolved["status"] == "resolved"


def test_mitigation_cancel_and_overdue():
    store = seeded()
    loud = acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=120,
        peak_db=146,
        read_on=DAY,
    )
    mitigation = acoustics.add_mitigation(
        store,
        ACTOR,
        loud["exceedance_id"],
        kind="pump-service",
        description="Service return pump bearings",
        owner_code="ANA",
        due_on="2023-08-05",
    )
    overdue = acoustics.list_mitigations(store, status="open", as_of="2023-08-09")
    assert overdue[0]["overdue"] is True
    cancelled = acoustics.cancel_mitigation(
        store, ACTOR, mitigation["id"], reason="pump replaced instead"
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(ConflictError):
        acoustics.complete_mitigation(store, ACTOR, mitigation["id"], keeper_code="ANA")
    with pytest.raises(NotFoundError):
        acoustics.get_mitigation(store, 999)


def test_due_checks_and_report():
    store = seeded()
    # REEF-2 has no residents yet: not unmonitored. Add one.
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-2",
        species_code="CLOWN",
        tank_code="REEF-2",
        quantity=2,
    )
    acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=118,
        peak_db=144,
        read_on=DAY,
        dominant_source="pump",
    )
    acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=106,
        peak_db=127,
        read_on="2023-08-04",
    )
    due = acoustics.due_checks(store, as_of="2023-08-20")
    kinds = {row["kind"] for row in due}
    assert "hydrophone" in kinds
    assert "unmonitored-tank" in kinds
    report = acoustics.acoustic_report(store, as_of="2023-08-20", days=30)
    assert report["readings"] == 2
    assert report["compliant_percent"] == 50.0
    assert report["open_exceedances"] == 1
    assert report["exceedance_sources"][0]["dominant_source"] == "pump"
    reef = [t for t in report["tanks"] if t["tank_code"] == "REEF-1"][0]
    assert reef["budget_rms_db"] == 112
    assert reef["limiting_species"] == ["SEAHORSE"]
    assert reef["max_rms_db"] == 118


def test_decommission_blocked_by_open_exceedance():
    store = seeded()
    acoustics.record_reading(
        store,
        ACTOR,
        sensor_code="HYD-1",
        keeper_code="ANA",
        rms_db=119,
        peak_db=143,
        read_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        acoustics.set_sensor_status(
            store, ACTOR, "HYD-1", "decommissioned", reason="swap"
        )
    assert exc.value.code == "open_exceedance"
    assert ops.domain_violations(store) == []


def test_cli_acoustic_flow(tmp_path, capsys):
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
                "Coral Reef Gallery",
                "--visitor-capacity",
                "400",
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
                "Main Reef Tank",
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
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "keeper",
                "create",
                "ANA",
                "--name",
                "Ana",
                "--role",
                "keeper",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "acoustic",
                "sensor-create",
                "HYD-1",
                "--tank",
                "REEF-1",
                "--name",
                "Reef hydrophone",
                "--installed-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "acoustic",
                "reading",
                "--sensor",
                "HYD-1",
                "--keeper",
                "ANA",
                "--rms-db",
                "140",
                "--peak-db",
                "165",
                "--on",
                DAY,
                "--source",
                "construction",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(base + ["--json", "acoustic", "exceedances"]) == 0
    out = capsys.readouterr().out
    assert "critical" in out
    assert main(base + ["acoustic", "budget", "REEF-1"]) == 0
    assert main(base + ["acoustic", "due", "--as-of", "2023-09-01"]) == 0
    assert main(base + ["acoustic", "report", "--as-of", DAY]) == 0
    assert main(base + ["validate"]) == 0
