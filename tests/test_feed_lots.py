"""Feed lot traceability: FIFO consumption, quarantine, recall, exposure."""

from __future__ import annotations

import json
import sqlite3

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import feeding, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError
from reefly.schema import MIGRATIONS
from reefly.store import Store


def seeded() -> Store:
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2")
    seed_species(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-B",
        species_code="CLOWN",
        tank_code="REEF-2",
        quantity=2,
    )
    return store


def make_feed(store: Store, code: str = "PELLET", **kwargs: object) -> dict:
    defaults: dict = {
        "code": code,
        "name": "Marine pellet",
        "kind": "pellet",
        "stock_grams": 100,
        "lot_code": "LOT-A",
        "received_on": "2023-01-01",
        "expires_on": "2023-02-01",
    }
    defaults.update(kwargs)
    return feeding.create_feed(store, ACTOR, **defaults)  # type: ignore[arg-type]


def plan(store: Store, tank: str = "REEF-1", feed: str = "PELLET", ration: float = 50):
    return feeding.create_plan(
        store,
        ACTOR,
        tank_code=tank,
        feed_code=feed,
        ration_grams=ration,
        starts_on="2023-01-01",
    )


def assert_invariant(store: Store, code: str = "PELLET") -> None:
    feed = feeding.get_feed(store, code)
    total = store.scalar(
        "SELECT COALESCE(SUM(remaining_grams), 0) FROM feed_lots"
        " WHERE feed_code = ?",
        (code,),
    )
    assert float(feed["stock_grams"]) == pytest.approx(float(total))
    assert ops.domain_violations(store) == []


def test_migration_61_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 61
    assert store.table_exists("feed_lots")
    assert store.table_exists("feeding_event_lots")


def test_create_and_restock_make_lots() -> None:
    store = seeded()
    feed = make_feed(store)
    assert feed["stock_grams"] == 100
    assert feed["expires_on"] == "2023-02-01"
    lot = feeding.get_lot(store, "PELLET", "LOT-A")
    assert lot["status"] == "active"
    assert lot["remaining_grams"] == 100
    assert lot["received_on"] == "2023-01-01"

    row = feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=50,
        expires_on="2023-03-01",
        received_on="2023-01-05",
    )
    assert row["lot_code"] == "LOT-2023-01-05-1"
    assert row["stock_grams"] == 150
    # Feed expiry stays the earliest active lot expiry.
    assert row["expires_on"] == "2023-02-01"
    again = feeding.restock_feed(
        store, ACTOR, "PELLET", grams=10, received_on="2023-01-05"
    )
    assert again["lot_code"] == "LOT-2023-01-05-2"

    with pytest.raises(ConflictError) as exc:
        feeding.restock_feed(store, ACTOR, "PELLET", grams=10, lot_code="LOT-A")
    assert exc.value.code == "duplicate_lot"
    with pytest.raises(NotFoundError) as exc:
        feeding.get_lot(store, "PELLET", "NOPE")
    assert exc.value.code == "lot_not_found"

    report = feeding.stock_report(store, on="2023-01-10")
    item = report["items"][0]
    assert item["active_lot_count"] == 3
    assert item["usable_grams"] == 160
    assert item["quarantined_grams"] == 0
    assert item["recalled_grams"] == 0
    assert_invariant(store)


def test_fifo_by_expiry_null_last_and_allocations() -> None:
    store = seeded()
    make_feed(store)
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=100,
        lot_code="LOT-B",
        received_on="2023-01-02",
        expires_on="2023-03-01",
    )
    feeding.restock_feed(
        store, ACTOR, "PELLET", grams=100, lot_code="LOT-C", received_on="2022-12-01"
    )
    p = plan(store)
    event = feeding.record_feeding(
        store, ACTOR, p["id"], grams=120, fed_on="2023-01-10"
    )
    assert [(a["lot_code"], a["grams"]) for a in event["lots"]] == [
        ("LOT-A", 100),
        ("LOT-B", 20),
    ]
    assert feeding.get_lot(store, "PELLET", "LOT-A")["status"] == "depleted"
    assert feeding.get_lot(store, "PELLET", "LOT-B")["remaining_grams"] == 80
    # No-expiry lot is untouched despite being received first.
    assert feeding.get_lot(store, "PELLET", "LOT-C")["remaining_grams"] == 100
    assert feeding.get_feed(store, "PELLET")["expires_on"] == "2023-03-01"
    rows = store.all(
        "SELECT lot_id, grams FROM feeding_event_lots WHERE event_id = ?"
        " ORDER BY grams DESC",
        (event["id"],),
    )
    assert [r["grams"] for r in rows] == [100, 20]

    # A later delivery expiring sooner jumps the queue.
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=30,
        lot_code="LOT-D",
        received_on="2023-01-11",
        expires_on="2023-02-15",
    )
    event = feeding.record_feeding(store, ACTOR, p["id"], grams=40, fed_on="2023-01-12")
    assert [(a["lot_code"], a["grams"]) for a in event["lots"]] == [
        ("LOT-D", 30),
        ("LOT-B", 10),
    ]
    assert_invariant(store)


def test_expired_lot_skipped_and_all_expired_refused() -> None:
    store = seeded()
    make_feed(store, expires_on="2023-01-05")
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=100,
        lot_code="LOT-B",
        received_on="2023-01-06",
        expires_on="2024-01-01",
    )
    p = plan(store)
    event = feeding.record_feeding(store, ACTOR, p["id"], grams=10, fed_on="2023-01-10")
    assert [a["lot_code"] for a in event["lots"]] == ["LOT-B"]
    assert feeding.get_lot(store, "PELLET", "LOT-A")["remaining_grams"] == 100

    make_feed(
        store,
        code="OLD",
        lot_code="LEGACY",
        received_on="2022-01-01",
        expires_on="2022-06-01",
        stock_grams=10,
    )
    old_plan = plan(store, tank="REEF-2", feed="OLD", ration=5)
    with pytest.raises(ConflictError) as exc:
        feeding.record_feeding(store, ACTOR, old_plan["id"], fed_on="2023-01-10")
    assert exc.value.code == "feed_expired"
    assert "expired" in exc.value.message
    assert_invariant(store, "OLD")


def test_quarantine_blocks_and_release_restores() -> None:
    store = seeded()
    make_feed(store)
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=100,
        lot_code="LOT-B",
        received_on="2023-01-02",
        expires_on="2023-03-01",
    )
    lot = feeding.quarantine_lot(
        store, ACTOR, "PELLET", "LOT-A", reason="suspect contamination"
    )
    assert lot["status"] == "quarantined"
    assert "suspect contamination" in lot["notes"]
    # Quarantined lot no longer sets the feed expiry.
    assert feeding.get_feed(store, "PELLET")["expires_on"] == "2023-03-01"
    with pytest.raises(ConflictError) as exc:
        feeding.quarantine_lot(store, ACTOR, "PELLET", "LOT-A", reason="again")
    assert exc.value.code == "invalid_transition"

    p = plan(store)
    event = feeding.record_feeding(store, ACTOR, p["id"], grams=10, fed_on="2023-01-10")
    assert [a["lot_code"] for a in event["lots"]] == ["LOT-B"]
    assert feeding.list_lots(store, feed_code="PELLET", status="quarantined")

    released = feeding.release_lot(store, ACTOR, "PELLET", "LOT-A", on="2023-01-11")
    assert released["status"] == "active"
    assert feeding.get_feed(store, "PELLET")["expires_on"] == "2023-02-01"
    event = feeding.record_feeding(store, ACTOR, p["id"], grams=10, fed_on="2023-01-12")
    assert [a["lot_code"] for a in event["lots"]] == ["LOT-A"]
    with pytest.raises(ConflictError):
        feeding.release_lot(store, ACTOR, "PELLET", "LOT-A")
    assert_invariant(store)


def test_release_of_expired_lot_refused() -> None:
    store = seeded()
    make_feed(store, expires_on="2023-01-05")
    feeding.quarantine_lot(store, ACTOR, "PELLET", "LOT-A", reason="check")
    with pytest.raises(ConflictError) as exc:
        feeding.release_lot(store, ACTOR, "PELLET", "LOT-A", on="2023-01-10")
    assert exc.value.code == "feed_expired"


def test_insufficient_message_distinguishes_held_grams() -> None:
    store = seeded()
    make_feed(store, stock_grams=10, expires_on="2024-01-01")
    feeding.restock_feed(
        store, ACTOR, "PELLET", grams=50, lot_code="LOT-Q", expires_on="2024-01-01"
    )
    feeding.quarantine_lot(store, ACTOR, "PELLET", "LOT-Q", reason="suspect")
    feeding.restock_feed(
        store, ACTOR, "PELLET", grams=30, lot_code="LOT-R", expires_on="2024-01-01"
    )
    feeding.recall_lot(
        store, ACTOR, "PELLET", "LOT-R", by_keeper="ANA", reason="supplier recall"
    )
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=20,
        lot_code="LOT-E",
        received_on="2022-01-01",
        expires_on="2022-06-01",
    )
    p = plan(store, ration=100)
    with pytest.raises(ConflictError) as exc:
        feeding.record_feeding(store, ACTOR, p["id"], fed_on="2023-01-10")
    assert exc.value.code == "insufficient_stock"
    message = exc.value.message
    assert "10g usable" in message
    assert "50g quarantined" in message
    assert "30g recalled" in message
    assert "20g expired" in message
    report = feeding.stock_report(store, on="2023-01-10")
    item = report["items"][0]
    assert item["quarantined_grams"] == 50
    assert item["recalled_grams"] == 30
    assert item["expired_grams"] == 20
    assert item["active_lot_count"] == 2
    assert_invariant(store)


def test_recall_exposure_tasks_and_never_fed_again() -> None:
    store = seeded()
    make_feed(store, stock_grams=500)
    feeding.restock_feed(
        store,
        ACTOR,
        "PELLET",
        grams=500,
        lot_code="LOT-B",
        received_on="2023-01-02",
        expires_on="2023-03-01",
    )
    p1 = plan(store)
    p2 = plan(store, tank="REEF-2")
    feeding.record_feeding(store, ACTOR, p1["id"], grams=60, fed_on="2023-01-10")
    feeding.record_feeding(store, ACTOR, p1["id"], grams=40, fed_on="2023-01-11")
    feeding.record_feeding(store, ACTOR, p2["id"], grams=25, fed_on="2023-01-11")

    exposure = feeding.lot_exposure(store, "PELLET", "LOT-A")
    assert exposure["status"] == "active"
    assert exposure["exposed_tank_count"] == 2
    assert exposure["total_fed_grams"] == 125
    assert exposure["total_feedings"] == 3
    reef1 = exposure["exposed_tanks"][0]
    assert reef1["tank_code"] == "REEF-1"
    assert reef1["grams"] == 100
    assert reef1["feedings"] == 2
    assert reef1["first_fed_on"] == "2023-01-10"
    assert reef1["last_fed_on"] == "2023-01-11"
    assert reef1["resident_specimens"] == ["CLOWNS-A"]
    assert reef1["resident_count"] == 4

    with pytest.raises(ConflictError) as exc:
        feeding.recall_lot(
            store, ACTOR, "PELLET", "LOT-A", by_keeper="EVE", reason="bad batch"
        )
    assert exc.value.code == "recall_senior_required"

    report = feeding.recall_lot(
        store,
        ACTOR,
        "PELLET",
        "LOT-A",
        by_keeper="ANA",
        reason="supplier recall",
        on="2023-01-12",
    )
    assert report["status"] == "recalled"
    assert report["recalled_on"] == "2023-01-12"
    assert report["recall_reason"] == "supplier recall"
    assert report["recalled_by"] == "ANA"
    assert len(report["task_ids"]) == 2
    tasks = store.all(
        "SELECT * FROM keeper_tasks WHERE id IN (?, ?) ORDER BY tank_code",
        tuple(report["task_ids"]),
    )
    assert [t["tank_code"] for t in tasks] == ["REEF-1", "REEF-2"]
    assert all(t["priority"] == "urgent" and t["status"] == "open" for t in tasks)
    assert all("LOT-A" in t["title"] for t in tasks)
    lot = feeding.get_lot(store, "PELLET", "LOT-A")
    assert lot["status"] == "recalled"
    assert lot["remaining_grams"] == 375
    audit = store.all("SELECT * FROM audit_log WHERE action = 'lot_recall'")
    assert len(audit) == 1
    assert "ANA" in audit[0]["detail"]

    with pytest.raises(ConflictError) as exc:
        feeding.recall_lot(
            store, ACTOR, "PELLET", "LOT-A", by_keeper="ANA", reason="again"
        )
    assert exc.value.code == "invalid_transition"

    # The recalled remainder is never fed; LOT-B serves instead.
    event = feeding.record_feeding(
        store, ACTOR, p1["id"], grams=10, fed_on="2023-01-13"
    )
    assert [a["lot_code"] for a in event["lots"]] == ["LOT-B"]
    assert feeding.get_lot(store, "PELLET", "LOT-A")["remaining_grams"] == 375
    assert_invariant(store)


def test_ops_invariant_catches_tampered_stock_and_allocations() -> None:
    store = seeded()
    make_feed(store)
    p = plan(store)
    event = feeding.record_feeding(store, ACTOR, p["id"], grams=10, fed_on="2023-01-10")
    assert ops.domain_violations(store) == []

    store.conn.execute(
        "UPDATE feed_items SET stock_grams = stock_grams + 5 WHERE code = 'PELLET'"
    )
    violations = ops.domain_violations(store)
    assert any("does not match its lots" in v for v in violations)
    store.conn.execute(
        "UPDATE feed_items SET stock_grams = stock_grams - 5 WHERE code = 'PELLET'"
    )
    assert ops.domain_violations(store) == []

    store.conn.execute(
        "UPDATE feeding_event_lots SET grams = grams + 1 WHERE event_id = ?",
        (event["id"],),
    )
    violations = ops.domain_violations(store)
    assert any("allocations sum" in v for v in violations)
    store.conn.execute(
        "UPDATE feeding_event_lots SET grams = grams - 1 WHERE event_id = ?",
        (event["id"],),
    )

    # A lot fed after its recall date is a violation.
    store.conn.execute(
        "UPDATE feed_lots SET status = 'recalled', recalled_on = '2023-01-09',"
        " recall_reason = 'tampered' WHERE lot_code = 'LOT-A'"
    )
    violations = ops.domain_violations(store)
    assert any("fed after its recall" in v for v in violations)


def test_migration_61_backfills_legacy_lots(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (60)")
    for version, sql in MIGRATIONS:
        if version <= 60:
            conn.executescript(sql)
    conn.execute(
        "INSERT INTO feed_items (code, name, kind, stock_grams,"
        " reorder_grams, expires_on, supplier, notes, created_at,"
        " updated_at) VALUES ('PELLET', 'Pellet', 'pellet', 750, 100,"
        " '2023-06-01', 'OceanCo', '', '2023-01-03T00:00:00Z',"
        " '2023-01-04T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO feed_items (code, name, kind, stock_grams,"
        " reorder_grams, expires_on, supplier, notes, created_at,"
        " updated_at) VALUES ('EMPTY', 'Empty', 'flake', 0, 0, NULL,"
        " '', '', '2023-01-03T00:00:00Z', '2023-01-03T00:00:00Z')"
    )
    conn.commit()
    conn.close()

    with Store(path) as store:
        assert store.schema_version() >= 61
        lots = feeding.list_lots(store)
        assert len(lots) == 1
        lot = lots[0]
        assert lot["feed_code"] == "PELLET"
        assert lot["lot_code"] == "LEGACY"
        assert lot["quantity_grams"] == 750
        assert lot["remaining_grams"] == 750
        assert lot["expires_on"] == "2023-06-01"
        assert lot["received_on"] == "2023-01-03"
        assert lot["status"] == "active"
        assert lot["supplier"] == "OceanCo"
        assert ops.domain_violations(store) == []


def test_cli_lot_commands(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")

    def run(*argv: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *argv])

    assert (
        run("keeper", "create", "ANA", "--name", "Ana", "--role", "senior-keeper") == 0
    )
    assert (
        run(
            "feed",
            "create",
            "PELLET",
            "--name",
            "Pellet",
            "--kind",
            "pellet",
            "--stock-grams",
            "100",
            "--lot",
            "LOT-A",
            "--received-on",
            "2023-01-01",
            "--expires-on",
            "2024-01-01",
        )
        == 0
    )
    assert (
        run(
            "feed",
            "restock",
            "PELLET",
            "--grams",
            "50",
            "--lot",
            "LOT-B",
            "--received-on",
            "2023-01-02",
        )
        == 0
    )
    capsys.readouterr()
    assert main(["--db", db, "--json", "feeding", "lots", "--feed", "PELLET"]) == 0
    lots = json.loads(capsys.readouterr().out)
    assert [lot["lot_code"] for lot in lots] == ["LOT-A", "LOT-B"]

    assert (
        run("feeding", "quarantine-lot", "PELLET", "LOT-B", "--reason", "suspect") == 0
    )
    assert run("feeding", "release-lot", "PELLET", "LOT-B") == 0
    capsys.readouterr()
    assert main(["--db", db, "--json", "feeding", "exposure", "PELLET", "LOT-A"]) == 0
    exposure = json.loads(capsys.readouterr().out)
    assert exposure["exposed_tank_count"] == 0

    assert (
        run(
            "feeding",
            "recall",
            "PELLET",
            "LOT-A",
            "--by",
            "ANA",
            "--reason",
            "supplier recall",
            "--on",
            "2023-01-12",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "recalled" in out
    # Unknown lot is a negative answer; bad status filter is unusable.
    assert run("feeding", "exposure", "PELLET", "NOPE") == 1
    assert run("feeding", "lots", "--status", "bogus") == 2
