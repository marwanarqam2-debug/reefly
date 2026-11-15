"""Seawater: mixing, QC gating, allocation, expiry and recall."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import cli, seawater, water, watercare
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)  # REEF-1 marine, 120k L
    seed_tank(
        store,
        code="FRESH-1",
        name="Fresh Tank",
        salinity_class="fresh",
        temp_min_c=20,
        temp_max_c=28,
    )
    watercare.restock_salt(store, ACTOR, kg=2000, reorder_kg=100)
    seawater.create_source(
        store,
        ACTOR,
        code="RO-1",
        name="RO unit",
        kind="ro-di",
        salinity_ppt=0.1,
    )
    seawater.create_source(
        store,
        ACTOR,
        code="SEA-1",
        name="Sea intake",
        kind="sea-intake",
        salinity_ppt=34.5,
    )
    seawater.create_storage(
        store,
        ACTOR,
        code="MIX-1",
        name="Mixing vessel",
        capacity_litres=5000,
        location="plant room",
    )
    seawater.create_storage(
        store,
        ACTOR,
        code="MIX-2",
        name="Second vessel",
        capacity_litres=2000,
        location="plant room",
    )
    return store


def mixed(store, code="SW-1", storage="MIX-1", volume=4000, **overrides):
    kwargs = {
        "code": code,
        "source_code": "RO-1",
        "storage_code": storage,
        "kind": "artificial-seawater",
        "volume_litres": volume,
        "target_salinity_ppt": 35,
        "mixed_on": DAY,
    }
    kwargs.update(overrides)
    return seawater.mix_batch(store, ACTOR, **kwargs)


def good_qc(store, code="SW-1", on="2023-08-04", **overrides):
    readings = {
        "salinity": 35.1,
        "temperature": 25.0,
        "ph": 8.1,
        "ammonia": 0.0,
        "nitrite": 0.0,
        "nitrate": 5.0,
        "alkalinity": 8.5,
        "calcium": 420.0,
        "dissolved_oxygen": 7.0,
    }
    readings.update(overrides)
    return seawater.record_qc(store, ACTOR, code, tested_on=on, **readings)


def released(store, **overrides):
    batch = mixed(store, **overrides)
    good_qc(store, code=batch["code"])
    return seawater.release_batch(store, ACTOR, batch["code"], on="2023-08-05")


def test_source_and_storage_rules():
    store = seeded()
    with pytest.raises(ValidationError, match="membrane"):
        seawater.create_source(
            store,
            ACTOR,
            code="RO-2",
            name="Bad RO",
            kind="ro-di",
            salinity_ppt=3,
        )
    with pytest.raises(ValidationError, match="not seawater"):
        seawater.create_source(
            store,
            ACTOR,
            code="SEA-2",
            name="Weak intake",
            kind="sea-intake",
            salinity_ppt=10,
        )
    with pytest.raises(ConflictError, match="already exists"):
        seawater.create_source(store, ACTOR, code="RO-1", name="Copy", kind="ro-di")
    with pytest.raises(NotFoundError):
        seawater.get_source(store, "NOPE-1")
    with pytest.raises(NotFoundError):
        seawater.get_storage(store, "NOPE-1")
    seawater.set_source_status(
        store, ACTOR, "SEA-1", "inactive", reason="algal bloom at intake"
    )
    with pytest.raises(ConflictError, match="inactive"):
        mixed(
            store,
            source_code="SEA-1",
            kind="natural-seawater",
            target_salinity_ppt=34.5,
        )
    assert len(seawater.list_sources(store, status="active")) == 1
    seawater.set_storage_status(store, ACTOR, "MIX-2", "cleaning")
    with pytest.raises(ConflictError, match="cleaning"):
        mixed(store, storage="MIX-2", volume=1000)
    seawater.set_storage_status(store, ACTOR, "MIX-2", "in-service")
    assert len(seawater.list_storage(store)) == 2


def test_mixing_draws_salt_and_occupies_vessel():
    store = seeded()
    before = watercare.salt_stock(store)["kg"]
    batch = mixed(store)
    # 4000 L from 0.1 ppt to 35 ppt needs 139.6 kg of salt.
    assert batch["salt_kg_used"] == pytest.approx(139.6)
    assert watercare.salt_stock(store)["kg"] == pytest.approx(before - 139.6)
    assert batch["status"] == "mixing"
    assert batch["expires_on"] == "2023-08-17"
    # One live batch per vessel.
    with pytest.raises(ConflictError, match="already holds batch"):
        mixed(store, code="SW-2", volume=100)
    # The vessel cannot be taken out of service while occupied.
    with pytest.raises(ConflictError, match="still holds batch"):
        seawater.set_storage_status(store, ACTOR, "MIX-1", "cleaning")
    # Target outside the kind's band.
    with pytest.raises(ValidationError, match="outside that band"):
        mixed(store, code="SW-3", storage="MIX-2", target_salinity_ppt=20)
    # Volume over vessel capacity.
    with pytest.raises(ConflictError, match="does not fit"):
        mixed(store, code="SW-3", storage="MIX-2", volume=3000)
    # Salt stock cannot cover a huge mix.
    seawater.create_storage(
        store,
        ACTOR,
        code="MIX-3",
        name="Big vessel",
        capacity_litres=200000,
    )
    with pytest.raises(ConflictError, match="kg of salt"):
        mixed(store, code="SW-3", storage="MIX-3", volume=100000)
    # ...unless mixing without drawing stock is explicit.
    batch = mixed(
        store, code="SW-3", storage="MIX-3", volume=100000, use_salt_stock=False
    )
    assert batch["code"] == "SW-3"
    with pytest.raises(NotFoundError):
        seawater.get_batch(store, "NOPE-1")


def test_qc_gating_adjustment_epoch_and_release():
    store = seeded()
    mixed(store)
    # Release before any QC is refused.
    with pytest.raises(ConflictError, match="cannot be released"):
        seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-04")
    # Salinity off target and ammonia present: fail with reasons.
    qc = good_qc(store, salinity=33.0, ammonia=0.2)
    assert qc["outcome"] == "fail"
    assert "salinity" in qc["failures"]
    assert "ammonia" in qc["failures"]
    assert seawater.get_batch(store, "SW-1")["status"] == "qc-pending"
    with pytest.raises(ConflictError, match="latest QC failed"):
        seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-04")
    # Missing measurements fail too.
    qc = seawater.record_qc(store, ACTOR, "SW-1", tested_on="2023-08-04", salinity=35.0)
    assert qc["outcome"] == "fail"
    assert "not measured" in qc["failures"]
    # Correct with salt; that starts a new QC epoch.
    seawater.adjust_batch(
        store,
        ACTOR,
        "SW-1",
        kind="salt",
        amount=8,
        reason="salinity low",
        on="2023-08-04",
    )
    with pytest.raises(ConflictError, match="no QC test since"):
        seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-04")
    qc = good_qc(store, on="2023-08-04")
    assert qc["outcome"] == "pass"
    # A pass goes stale after two days.
    with pytest.raises(ConflictError, match="retest"):
        seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-08")
    batch = seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-05")
    assert batch["status"] == "released"
    assert batch["usable"] is True
    assert len(seawater.list_qc(store, "SW-1")) == 3
    assert len(seawater.list_adjustments(store, "SW-1")) == 1
    # Released batches are no longer adjustable or QC'd.
    with pytest.raises(ConflictError, match="can no longer be adjusted"):
        seawater.adjust_batch(
            store,
            ACTOR,
            "SW-1",
            kind="water",
            amount=10,
            reason="dilute",
        )
    with pytest.raises(ConflictError, match="still being proven"):
        good_qc(store, on="2023-08-05")


def test_allocation_volume_class_and_swing():
    store = seeded()
    released(store)
    # Unreleased water cannot be delivered.
    mixed(store, code="SW-2", storage="MIX-2", volume=1000)
    with pytest.raises(ConflictError, match="only released"):
        seawater.allocate(
            store, ACTOR, "SW-2", "REEF-1", volume_litres=100, on="2023-08-05"
        )
    # Seawater into a freshwater tank is refused.
    with pytest.raises(ConflictError, match="cannot go into"):
        seawater.allocate(
            store, ACTOR, "SW-1", "FRESH-1", volume_litres=100, on="2023-08-05"
        )
    # More than the batch holds.
    with pytest.raises(ConflictError, match="cannot deliver"):
        seawater.allocate(
            store, ACTOR, "SW-1", "REEF-1", volume_litres=5000, on="2023-08-05"
        )
    # Tank salinity is far from the batch: a big change would swing.
    water.record_test(
        store, ACTOR, "REEF-1", tested_on="2023-08-05", salinity=30.0, temperature=25.0
    )
    small = seawater.allocate(
        store, ACTOR, "SW-1", "REEF-1", volume_litres=4000, on="2023-08-05"
    )
    # 4000/120000 of the tank: predicted move is small, allowed.
    assert small["predicted_salinity_ppt"] == pytest.approx(30.167, abs=0.01)
    assert small["batch_remaining_litres"] == 0
    assert seawater.get_batch(store, "SW-1")["status"] == "exhausted"
    # The vessel is free again once the batch is exhausted.
    assert seawater.get_storage(store, "MIX-1")["live_batch"] is None
    allocations = seawater.list_allocations(store, tank_code="REEF-1")
    assert len(allocations) == 1


def test_salinity_swing_refused_for_small_tank():
    store = seeded()
    seed_tank(store, code="SMALL-1", name="Small Marine", volume_litres=2000)
    released(store)
    water.record_test(
        store, ACTOR, "SMALL-1", tested_on="2023-08-05", salinity=30.0, temperature=25.0
    )
    with pytest.raises(ConflictError, match="safe swing"):
        seawater.allocate(
            store, ACTOR, "SW-1", "SMALL-1", volume_litres=2000, on="2023-08-05"
        )
    # A partial change within the swing rail is fine.
    allocation = seawater.allocate(
        store, ACTOR, "SW-1", "SMALL-1", volume_litres=400, on="2023-08-05"
    )
    assert allocation["predicted_salinity_ppt"] == pytest.approx(31.0)
    with pytest.raises(ConflictError, match="more than tank"):
        seawater.allocate(
            store, ACTOR, "SW-1", "SMALL-1", volume_litres=3000, on="2023-08-05"
        )


def test_expiry_sweep_and_stale_release():
    store = seeded()
    mixed(store, shelf_life_days=3)
    good_qc(store, on="2023-08-04")
    with pytest.raises(ConflictError, match="stale water"):
        seawater.release_batch(store, ACTOR, "SW-1", on="2023-08-07")
    batch = seawater.get_batch(store, "SW-1", as_of="2023-08-07")
    assert batch["expired"] is True
    result = seawater.sweep_expired(store, ACTOR, as_of="2023-08-07")
    assert result["expired_batches"] == ["SW-1"]
    assert result["written_off_litres"] == 4000
    assert seawater.get_batch(store, "SW-1")["status"] == "expired"
    # Sweeping again is a no-op; the vessel is free.
    assert (
        seawater.sweep_expired(store, ACTOR, as_of="2023-08-08")["expired_batches"]
        == []
    )
    assert seawater.get_storage(store, "MIX-1")["live_batch"] is None


def test_recall_flags_tanks_until_acknowledged():
    store = seeded()
    seed_tank(store, code="REEF-2", name="Second Reef")
    released(store)
    a1 = seawater.allocate(
        store, ACTOR, "SW-1", "REEF-1", volume_litres=1000, on="2023-08-05"
    )
    a2 = seawater.allocate(
        store, ACTOR, "SW-1", "REEF-2", volume_litres=500, on="2023-08-05"
    )
    recalled = seawater.recall_batch(
        store,
        ACTOR,
        "SW-1",
        reason="salt lot contaminated with copper",
        on="2023-08-06",
    )
    assert recalled["status"] == "recalled"
    assert recalled["affected_tanks"] == ["REEF-1", "REEF-2"]
    assert recalled["affected_litres"] == 1500
    assert recalled["flagged_allocations"] == 2
    outstanding = seawater.list_allocations(store, recall_outstanding=True)
    assert len(outstanding) == 2
    # Recalled water cannot be delivered further.
    with pytest.raises(ConflictError, match="only released"):
        seawater.allocate(
            store, ACTOR, "SW-1", "REEF-1", volume_litres=100, on="2023-08-06"
        )
    acked = seawater.acknowledge_recall(
        store,
        ACTOR,
        a1["id"],
        action="50% water change with SW-9, copper tested clear",
        on="2023-08-06",
    )
    assert acked["recall_acknowledged_on"] == "2023-08-06"
    with pytest.raises(ConflictError, match="already acknowledged"):
        seawater.acknowledge_recall(store, ACTOR, a1["id"], action="again")
    with pytest.raises(NotFoundError):
        seawater.acknowledge_recall(store, ACTOR, 9999, action="x")
    report = seawater.seawater_report(store, as_of="2023-08-06")
    assert report["recall_outstanding_count"] == 1
    assert report["allocations_by_tank"]["REEF-2"] == 500
    seawater.acknowledge_recall(
        store,
        ACTOR,
        a2["id"],
        action="animals moved, tank drained",
        on="2023-08-07",
    )
    assert seawater.list_allocations(store, recall_outstanding=True) == []
    # Discarding the recalled remainder frees the vessel.
    discarded = seawater.discard_batch(
        store, ACTOR, "SW-1", reason="recalled batch disposed"
    )
    assert discarded["written_off_litres"] == 2500
    assert seawater.get_storage(store, "MIX-1")["live_batch"] is None


def test_quarantine_ro_water_and_report():
    store = seeded()
    batch = mixed(
        store,
        code="RO-B1",
        kind="ro-water",
        target_salinity_ppt=0.1,
        volume=1000,
    )
    assert batch["salt_kg_used"] == 0
    qc = seawater.record_qc(
        store,
        ACTOR,
        "RO-B1",
        tested_on="2023-08-04",
        salinity=0.1,
        ph=7.0,
        ammonia=0.0,
        nitrite=0.0,
    )
    assert qc["outcome"] == "pass"
    seawater.quarantine_batch(store, ACTOR, "RO-B1", reason="membrane integrity doubt")
    with pytest.raises(ConflictError, match="only released"):
        seawater.allocate(
            store,
            ACTOR,
            "RO-B1",
            "REEF-1",
            volume_litres=100,
            purpose="top-off",
            on="2023-08-05",
        )
    # A quarantined batch with a fresh pass can still be released.
    seawater.release_batch(store, ACTOR, "RO-B1", on="2023-08-05")
    # RO top-off is allowed into a marine tank.
    allocation = seawater.allocate(
        store,
        ACTOR,
        "RO-B1",
        "REEF-1",
        volume_litres=200,
        purpose="top-off",
        on="2023-08-05",
    )
    assert allocation["purpose"] == "top-off"
    report = seawater.seawater_report(store, as_of="2023-08-05")
    assert report["available_litres"] == 800
    assert report["available_litres_by_kind"] == {"ro-water": 800}
    assert report["qc_pass_percent"] == 100.0
    usable = seawater.list_batches(store, usable_only=True, as_of="2023-08-05")
    assert [b["code"] for b in usable] == ["RO-B1"]


def test_cli_seawater_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]

    def run(*argv):
        assert cli.main([*base, *argv]) == 0
        return capsys.readouterr().out

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef Gallery")
    run(
        "tank",
        "create",
        "REEF-1",
        "--exhibit",
        "REEF",
        "--name",
        "Main Reef",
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
    run("salt", "restock", "--kg", "2000", "--reorder-kg", "100")
    run(
        "seawater",
        "source-create",
        "RO-1",
        "--name",
        "RO unit",
        "--kind",
        "ro-di",
        "--salinity-ppt",
        "0.1",
    )
    assert "RO-1" in run("seawater", "sources")
    run(
        "seawater",
        "storage-create",
        "MIX-1",
        "--name",
        "Mixing vessel",
        "--capacity-litres",
        "5000",
        "--location",
        "plant room",
    )
    out = run(
        "seawater",
        "mix",
        "SW-1",
        "--source",
        "RO-1",
        "--storage",
        "MIX-1",
        "--kind",
        "artificial-seawater",
        "--volume-litres",
        "4000",
        "--target-salinity-ppt",
        "35",
        "--mixed-on",
        DAY,
    )
    assert "SW-1" in out
    out = run(
        "seawater",
        "qc-record",
        "SW-1",
        "--tested-on",
        "2023-08-04",
        "--salinity",
        "35.1",
        "--ph",
        "8.1",
        "--ammonia",
        "0",
        "--nitrite",
        "0",
        "--nitrate",
        "5",
        "--alkalinity",
        "8.5",
        "--calcium",
        "420",
        "--dissolved-oxygen",
        "7",
    )
    assert "pass" in out
    assert "pass" in run("seawater", "qc", "SW-1")
    run("seawater", "release", "SW-1", "--on", "2023-08-05")
    assert "SW-1" in run("seawater", "batches", "--usable", "--as-of", "2023-08-05")
    run(
        "seawater",
        "allocate",
        "SW-1",
        "REEF-1",
        "--volume-litres",
        "1000",
        "--on",
        "2023-08-05",
    )
    assert "REEF-1" in run("seawater", "allocations", "--batch", "SW-1")
    assert "available_litres" in run("seawater", "report", "--as-of", "2023-08-05")
    run("seawater", "recall", "SW-1", "--reason", "bad salt lot", "--on", "2023-08-06")
    assert "REEF-1" in run("seawater", "allocations", "--recall-outstanding")
    run(
        "seawater",
        "recall-ack",
        "1",
        "--action-taken",
        "water changed",
        "--on",
        "2023-08-06",
    )
    assert "SW-1" in run("seawater", "show", "SW-1")
    assert "MIX-1" in run("seawater", "storage")
