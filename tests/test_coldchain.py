"""Cold chain: units, readings, excursions, quarantine decisions."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import coldchain, feeding, health, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2026-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    feeding.create_feed(
        store,
        ACTOR,
        code="MYSIS",
        name="Frozen mysis",
        kind="frozen",
        stock_grams=5000,
        expires_on="2027-01-01",
    )
    health.create_medication(
        store,
        ACTOR,
        code="PRAZI",
        name="Praziquantel",
        unit="ml",
        stock_amount=500,
        expires_on="2027-01-01",
    )
    coldchain.create_unit(
        store,
        ACTOR,
        code="FREEZER-1",
        name="Feed freezer",
        kind="freezer",
        temp_min_c=-25,
        temp_max_c=-18,
        location="food prep",
        commissioned_on=DAY,
    )
    coldchain.create_unit(
        store,
        ACTOR,
        code="FRIDGE-1",
        name="Medication fridge",
        kind="fridge",
        temp_min_c=2,
        temp_max_c=8,
        location="vet room",
        commissioned_on=DAY,
    )
    return store


def reading(store, unit="FREEZER-1", temp=-20, on=DAY, time="09:00"):
    return coldchain.record_reading(
        store,
        ACTOR,
        unit_code=unit,
        keeper_code="ANA",
        temp_c=temp,
        read_on=on,
        read_time=time,
    )


def store_mysis(store, quantity=2000):
    return coldchain.store_item(
        store,
        ACTOR,
        unit_code="FREEZER-1",
        item_kind="feed",
        feed_code="MYSIS",
        quantity=quantity,
        unit_label="g",
        stored_on=DAY,
    )


def test_unit_creation_band_rails():
    store = seeded()
    unit = coldchain.get_unit(store, "FREEZER-1", as_of=DAY)
    assert unit["status"] == "active"
    assert unit["calibration_due_on"] == "2027-01-30"
    assert unit["check_overdue"] is True  # never checked
    with pytest.raises(ValidationError) as exc:
        coldchain.create_unit(
            store,
            ACTOR,
            code="WARM-1",
            name="Warm freezer",
            kind="freezer",
            temp_min_c=-5,
            temp_max_c=5,
        )
    assert exc.value.code == "implausible_band"
    with pytest.raises(ConflictError):
        coldchain.create_unit(
            store,
            ACTOR,
            code="FREEZER-1",
            name="Again",
            kind="freezer",
            temp_min_c=-25,
            temp_max_c=-18,
        )
    with pytest.raises(NotFoundError):
        coldchain.get_unit(store, "NOPE")


def test_store_item_guards_and_expiry_inheritance():
    store = seeded()
    item = store_mysis(store)
    assert item["label"] == "Frozen mysis"
    assert item["expires_on"] == "2027-01-01"
    assert item["status"] == "stored"
    with pytest.raises(ConflictError) as exc:
        store_mysis(store, quantity=99999)
    assert exc.value.code == "quantity_exceeded"
    with pytest.raises(ValidationError):
        coldchain.store_item(
            store,
            ACTOR,
            unit_code="FREEZER-1",
            item_kind="feed",
            quantity=10,
            unit_label="g",
        )
    with pytest.raises(ValidationError):
        coldchain.store_item(
            store,
            ACTOR,
            unit_code="FRIDGE-1",
            item_kind="other",
            quantity=1,
            unit_label="box",
        )
    other = coldchain.store_item(
        store,
        ACTOR,
        unit_code="FRIDGE-1",
        item_kind="other",
        label="Water test reagents",
        quantity=2,
        unit_label="box",
        stored_on=DAY,
        expires_on="2026-08-10",
    )
    assert other["expired"] is False
    items = coldchain.list_items(store, as_of="2026-08-15")
    reagent = next(row for row in items if row["id"] == other["id"])
    assert reagent["expired"] is True
    removed = coldchain.remove_item(store, ACTOR, other["id"], reason="used up")
    assert removed["status"] == "removed"


def test_in_range_readings_and_due_checks():
    store = seeded()
    result = reading(store)
    assert result["in_range"] == 1
    assert result["excursion_id"] is None
    unit = coldchain.get_unit(store, "FREEZER-1", as_of=DAY)
    assert unit["last_temp_c"] == -20
    assert unit["check_overdue"] is False
    due = coldchain.due_checks(store, as_of=DAY)
    assert [row["code"] for row in due] == ["FRIDGE-1"]
    due = coldchain.due_checks(store, as_of="2026-08-06")
    assert {row["code"] for row in due} == {"FREEZER-1", "FRIDGE-1"}
    with pytest.raises(ValidationError):
        reading(store, on=DAY, time="08:00")


def test_warning_excursion_does_not_quarantine():
    store = seeded()
    store_mysis(store)
    result = reading(store, temp=-17)  # 1C over the band
    assert result["in_range"] == 0
    assert result["items_quarantined"] == 0
    excursions = coldchain.list_excursions(store, as_of=DAY)
    assert len(excursions) == 1
    assert excursions[0]["severity"] == "warning"
    assert excursions[0]["worst_deviation_c"] == 1.0
    assert coldchain.list_items(store, status="quarantined") == []
    # A second bad reading extends the same excursion.
    result = reading(store, temp=-16.5, time="10:00")
    assert result["excursion_id"] == excursions[0]["id"]
    excursions = coldchain.list_excursions(store, as_of=DAY)
    assert len(excursions) == 1
    assert excursions[0]["reading_count"] == 2
    assert excursions[0]["worst_deviation_c"] == 1.5


def test_critical_excursion_quarantines_and_blocks_feeding():
    store = seeded()
    item = store_mysis(store)
    plan = feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="MYSIS",
        ration_grams=100,
        starts_on=DAY,
    )
    feeding.record_feeding(store, ACTOR, plan["id"], fed_on=DAY)
    result = reading(store, temp=-10, on="2026-08-04")  # 8C over
    assert result["items_quarantined"] == 1
    quarantined = coldchain.list_items(store, status="quarantined")
    assert quarantined[0]["id"] == item["id"]
    with pytest.raises(ConflictError) as exc:
        feeding.record_feeding(store, ACTOR, plan["id"], fed_on="2026-08-04")
    assert exc.value.code == "feed_quarantined"
    with pytest.raises(ConflictError):
        coldchain.remove_item(store, ACTOR, item["id"])
    # Releasing the stock unblocks the pool.
    decided = coldchain.decide_quarantined_item(
        store,
        ACTOR,
        item["id"],
        decision="release",
        keeper_code="BEN",
        reason="core temp still -19C, surface reading only",
        decided_on="2026-08-04",
    )
    assert decided["status"] == "stored"
    feeding.record_feeding(store, ACTOR, plan["id"], fed_on="2026-08-05")
    assert ops.domain_violations(store) == []


def test_discard_deducts_stock_pool():
    store = seeded()
    item = store_mysis(store, quantity=2000)
    reading(store, temp=-5, on="2026-08-04")
    decided = coldchain.decide_quarantined_item(
        store,
        ACTOR,
        item["id"],
        decision="discard",
        keeper_code="BEN",
        reason="thawed through, refreeze unsafe",
        decided_on="2026-08-04",
    )
    assert decided["status"] == "discarded"
    assert feeding.get_feed(store, "MYSIS")["stock_grams"] == 3000
    with pytest.raises(ConflictError):
        coldchain.decide_quarantined_item(
            store,
            ACTOR,
            item["id"],
            decision="release",
            keeper_code="BEN",
            reason="changed mind",
        )


def test_medication_quarantine_blocks_dosing():
    store = seeded()
    coldchain.store_item(
        store,
        ACTOR,
        unit_code="FRIDGE-1",
        item_kind="medication",
        medication_code="PRAZI",
        quantity=500,
        unit_label="ml",
        stored_on=DAY,
    )
    course = health.prescribe(
        store,
        ACTOR,
        specimen_code="CLOWNS-1",
        medication_code="PRAZI",
        dose_basis="flat",
        dose_rate=1,
        total_doses=2,
        starts_on=DAY,
    )
    health.administer(store, ACTOR, course["id"], given_on=DAY)
    reading(store, unit="FRIDGE-1", temp=15, on="2026-08-04")
    with pytest.raises(ConflictError) as exc:
        health.administer(store, ACTOR, course["id"], given_on="2026-08-04")
    assert exc.value.code == "medication_quarantined"


def test_excursion_acknowledge_and_resolve_needs_recovery():
    store = seeded()
    store_mysis(store)
    result = reading(store, temp=-10, on="2026-08-04")
    excursion_id = result["excursion_id"]
    with pytest.raises(ConflictError) as exc:
        coldchain.resolve_excursion(
            store,
            ACTOR,
            excursion_id,
            keeper_code="BEN",
            corrective_action="replaced compressor",
            resolved_on="2026-08-04",
        )
    assert exc.value.code == "recovery_unproven"
    acked = coldchain.acknowledge_excursion(
        store,
        ACTOR,
        excursion_id,
        keeper_code="ANA",
        acknowledged_on="2026-08-04",
    )
    assert acked["status"] == "acknowledged"
    reading(store, temp=-20, on="2026-08-04", time="15:00")
    resolved = coldchain.resolve_excursion(
        store,
        ACTOR,
        excursion_id,
        keeper_code="BEN",
        corrective_action="replaced compressor, holding -20C",
        resolved_on="2026-08-04",
    )
    assert resolved["status"] == "resolved"
    # Resolving does not release quarantined stock by itself.
    assert len(coldchain.list_items(store, status="quarantined")) == 1
    with pytest.raises(ConflictError):
        coldchain.resolve_excursion(
            store,
            ACTOR,
            excursion_id,
            keeper_code="BEN",
            corrective_action="again",
            resolved_on="2026-08-05",
        )
    # A later excursion is a new record, not a reopened one.
    result = reading(store, temp=-17, on="2026-08-05")
    assert result["excursion_id"] != excursion_id


def test_unit_status_and_calibration():
    store = seeded()
    item = store_mysis(store)
    with pytest.raises(ConflictError) as exc:
        coldchain.set_unit_status(store, ACTOR, "FREEZER-1", "decommissioned")
    assert exc.value.code == "unit_not_empty"
    coldchain.remove_item(store, ACTOR, item["id"])
    unit = coldchain.set_unit_status(
        store, ACTOR, "FREEZER-1", "maintenance", reason="door seal"
    )
    assert unit["status"] == "maintenance"
    with pytest.raises(ConflictError):
        store_mysis(store)
    coldchain.set_unit_status(store, ACTOR, "FREEZER-1", "active")
    calibrated = coldchain.record_calibration(
        store,
        ACTOR,
        "FREEZER-1",
        keeper_code="ANA",
        calibrated_on="2026-08-10",
    )
    assert calibrated["last_calibrated_on"] == "2026-08-10"
    assert calibrated["calibration_due_on"] == "2027-02-06"
    due = coldchain.due_checks(store, as_of="2027-03-01")
    freezer = next(row for row in due if row["code"] == "FREEZER-1")
    assert "calibration due" in freezer["reason"]


def test_report_rolls_up():
    store = seeded()
    store_mysis(store)
    reading(store, temp=-20, on=DAY)
    reading(store, temp=-10, on="2026-08-04")
    reading(store, temp=-20, on="2026-08-04", time="15:00")
    report = coldchain.coldchain_report(store, as_of="2026-08-05", days=30)
    assert report["units"] == 2
    assert report["readings"] == 3
    assert report["in_range_percent"] == 66.7
    assert report["excursions"] == 1
    assert report["excursions_critical"] == 1
    assert report["quarantined_items"] == 1
    freezer = next(row for row in report["by_unit"] if row["unit_code"] == "FREEZER-1")
    assert freezer["max_temp_c"] == -10
    assert freezer["quarantined_items"] == 1


def test_cli_coldchain_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]
    assert main(base + ["init"]) == 0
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
                "coldchain",
                "unit-create",
                "FREEZER-1",
                "--name",
                "Feed freezer",
                "--kind",
                "freezer",
                "--temp-min-c",
                "-25",
                "--temp-max-c",
                "-18",
                "--commissioned-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "feed",
                "create",
                "MYSIS",
                "--name",
                "Frozen mysis",
                "--kind",
                "frozen",
                "--stock-grams",
                "5000",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coldchain",
                "store",
                "--unit",
                "FREEZER-1",
                "--kind",
                "feed",
                "--feed",
                "MYSIS",
                "--quantity",
                "2000",
                "--unit-label",
                "g",
                "--stored-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coldchain",
                "reading",
                "--unit",
                "FREEZER-1",
                "--keeper",
                "ANA",
                "--temp-c",
                "-10",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert '"items_quarantined": 1' in out
    assert main(base + ["coldchain", "excursions", "--as-of", DAY]) == 0
    assert (
        main(
            base
            + [
                "coldchain",
                "items",
                "--status",
                "quarantined",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coldchain",
                "decide",
                "1",
                "--decision",
                "discard",
                "--keeper",
                "ANA",
                "--reason",
                "thawed",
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
                "coldchain",
                "reading",
                "--unit",
                "FREEZER-1",
                "--keeper",
                "ANA",
                "--temp-c",
                "-20",
                "--on",
                DAY,
                "--time",
                "15:00",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "coldchain",
                "resolve",
                "1",
                "--keeper",
                "ANA",
                "--corrective-action",
                "new compressor",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    assert main(base + ["coldchain", "units", "--as-of", DAY]) == 0
    assert main(base + ["coldchain", "due", "--as-of", DAY]) == 0
    assert main(base + ["coldchain", "report", "--as-of", DAY]) == 0
    assert main(base + ["coldchain", "unit-show", "NOPE"]) == 1
    assert main(base + ["validate"]) == 0


def test_migration_35_tables_exist():
    store = make_store()
    assert store.schema_version() >= 35
    for table in (
        "storage_units",
        "stored_items",
        "temperature_readings",
        "temperature_excursions",
    ):
        assert store.table_exists(table)
