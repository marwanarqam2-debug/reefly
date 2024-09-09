"""Operations: backup, verify, restore, export/import, audit."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import ops, retail
from reefly.cli import main
from reefly.errors import (
    CheckFailedError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from reefly.schema import LATEST_VERSION
from reefly.store import Store


def seed(store: Store) -> None:
    seed_tank(store)
    seed_species(store)
    retail.create_product(
        store,
        ACTOR,
        sku="PLUSH",
        name="Plush",
        price="20.00",
        cost="8.00",
        stock=5,
    )
    retail.create_sale(store, ACTOR, lines=[("PLUSH", 2)], sold_on="2023-07-09")


def mode(path) -> int:  # type: ignore[no-untyped-def]
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_backup_create_verify_and_manifest(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = Store(tmp_path / "live.db")
    seed(store)
    target = tmp_path / "backups" / "reefly.db"
    manifest = ops.create_backup(store, ACTOR, target)
    assert manifest["schema_version"] == LATEST_VERSION
    assert manifest["table_counts"]["products"] == 1
    assert manifest["table_counts"]["retail_sales"] == 1
    assert len(manifest["sha256"]) == 64
    assert mode(target) == 0o600
    assert mode(tmp_path / "backups" / "reefly.db.manifest.json") == 0o600
    info = ops.verify_backup(target)
    assert info["valid"] is True
    assert info["manifest_checked"] is True
    assert info["total_rows"] == manifest["total_rows"]
    # The backup itself is a working database.
    restored = Store(target)
    assert retail.get_product(restored, "PLUSH")["stock"] == 3
    restored.close()
    # Audit row landed in the source database.
    actions = [r["action"] for r in ops.list_audit(store, entity="database")]
    assert actions == ["backup"]
    with pytest.raises(ConflictError):  # overwrite refusal
        ops.create_backup(store, ACTOR, target)
    ops.create_backup(store, ACTOR, target, force=True)
    with pytest.raises(ValidationError):  # actor required
        ops.create_backup(store, "", tmp_path / "other.db")
    store.close()


def test_backup_verify_failures(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(NotFoundError):
        ops.verify_backup(tmp_path / "missing.db")
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is not sqlite at all" * 10)
    with pytest.raises(CheckFailedError) as exc:
        ops.verify_backup(corrupt)
    assert exc.value.exit_code == 1
    assert exc.value.code == "backup_invalid"
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    with pytest.raises(CheckFailedError):
        ops.verify_backup(empty)
    # Schema from the future.
    store = Store(tmp_path / "live.db")
    seed(store)
    target = tmp_path / "future.db"
    ops.create_backup(store, ACTOR, target)
    conn = sqlite3.connect(str(target))
    conn.execute("UPDATE schema_version SET version = ?", (LATEST_VERSION + 1,))
    conn.commit()
    conn.close()
    with pytest.raises(CheckFailedError) as exc:
        ops.verify_backup(target)
    assert exc.value.code == "schema_too_new"
    store.close()
    # Tampered contents no longer match the manifest.
    store = Store(tmp_path / "live2.db")
    seed(store)
    target2 = tmp_path / "tampered.db"
    ops.create_backup(store, ACTOR, target2)
    conn = sqlite3.connect(str(target2))
    conn.execute("UPDATE products SET stock = 99 WHERE sku = 'PLUSH'")
    conn.commit()
    conn.close()
    with pytest.raises(CheckFailedError) as exc:
        ops.verify_backup(target2)
    assert exc.value.code == "manifest_mismatch"
    store.close()


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_backup_restore_rules(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = Store(tmp_path / "live.db")
    seed(store)
    backup = tmp_path / "backup.db"
    ops.create_backup(store, ACTOR, backup)
    target = tmp_path / "restored.db"
    result = ops.restore_backup(store, ACTOR, backup, target)
    assert result["total_rows"] > 0
    assert mode(target) == 0o600
    restored = Store(target)
    assert retail.sale_summary(restored, 1)["total_cents"] == 4000
    restored.close()
    with pytest.raises(ConflictError):  # non-empty target needs force
        ops.restore_backup(store, ACTOR, backup, target)
    ops.restore_backup(store, ACTOR, backup, target, force=True)
    # An empty target file is fine without force.
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    ops.restore_backup(store, ACTOR, backup, empty)
    with pytest.raises(CheckFailedError):  # corrupt source never restores
        bad = tmp_path / "bad.db"
        bad.write_bytes(b"junk" * 20)
        ops.restore_backup(store, ACTOR, bad, tmp_path / "new.db")
    assert not (tmp_path / "new.db").exists()
    store.close()


def test_export_import_round_trip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    seed(store)
    payload = ops.export_data(store)
    assert payload["format"] == "reefly-export"
    assert payload["schema_version"] == LATEST_VERSION
    assert payload["counts"]["exhibits"] == 1
    assert payload["counts"]["retail_sale_lines"] == 1
    # Deterministic: exporting again differs only in the timestamp.
    again = ops.export_data(store)
    assert again["tables"] == payload["tables"]
    fresh = Store(tmp_path / "fresh.db")
    result = ops.import_data(fresh, ACTOR, payload)
    assert result["total_rows"] == sum(payload["counts"].values())
    assert retail.get_product(fresh, "PLUSH")["stock"] == 3
    assert fresh.one("SELECT code FROM tanks WHERE code = 'REEF-1'") is not None
    # Import left an audit row on top of the imported trail.
    assert ops.list_audit(fresh, action="import")
    fresh.close()
    # Single-table export.
    one = ops.export_data(store, table="products")
    assert list(one["tables"]) == ["products"]
    with pytest.raises(ValidationError):
        ops.export_data(store, table="nope; DROP TABLE products")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_export_file_and_import_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    seed(store)
    target = tmp_path / "export.json"
    summary = ops.write_export(store, target)
    assert summary["total_rows"] > 0
    assert mode(target) == 0o600
    with pytest.raises(ConflictError):
        ops.write_export(store, target)
    ops.write_export(store, target, force=True)
    fresh = Store(tmp_path / "fresh.db")
    result = ops.import_file(fresh, ACTOR, target)
    assert result["source"] == str(target)
    fresh.close()
    with pytest.raises(NotFoundError):
        ops.import_file(make_store(), ACTOR, tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValidationError):
        ops.import_file(make_store(), ACTOR, bad)


def test_import_refusals_and_force_wipe(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    seed(store)
    payload = ops.export_data(store)
    # Non-empty target refused without force, untouched afterwards.
    with pytest.raises(ConflictError):
        ops.import_data(store, ACTOR, payload)
    assert retail.get_product(store, "PLUSH")["stock"] == 3
    # Force wipes and replaces in one transaction.
    retail.restock_product(store, ACTOR, "PLUSH", quantity=10, reason="extra")
    result = ops.import_data(store, ACTOR, payload, force=True)
    assert result["wiped_existing"] is True
    assert retail.get_product(store, "PLUSH")["stock"] == 3
    # Bad payloads.
    for mutate in (
        lambda p: p.update(format="other"),
        lambda p: p.update(format_version=99),
        lambda p: p.update(schema_version=LATEST_VERSION + 1),
        lambda p: p["tables"].update(nope=[]),
        lambda p: p["tables"]["products"][0].update(nope=1),
        lambda p: p["counts"].update(products=99),
    ):
        broken = json.loads(json.dumps(payload))
        mutate(broken)
        with pytest.raises(ValidationError):
            ops.import_data(make_store(), ACTOR, broken)
    # Foreign-key violation rolls back completely.
    broken = json.loads(json.dumps(payload))
    broken["tables"]["retail_sale_lines"][0]["sku"] = "GHOST"
    fresh = Store(tmp_path / "fresh.db")
    with pytest.raises(ValidationError):
        ops.import_data(fresh, ACTOR, broken)
    assert fresh.scalar("SELECT COUNT(*) FROM products") == 0
    fresh.close()


def test_audit_queries() -> None:
    store = make_store()
    seed(store)
    retail.set_product_active(store, "manager-max", "PLUSH", False)
    rows = ops.list_audit(store, actor=ACTOR, entity="product")
    assert rows and all(r["actor"] == ACTOR for r in rows)
    assert ops.list_audit(store, actor="manager-max")[0]["action"] == "deactivate"
    by_code = ops.list_audit(store, code="plush")
    assert by_code and all(r["entity_code"] == "PLUSH" for r in by_code)
    today = rows[0]["at"][:10]
    assert ops.list_audit(store, since=today, until=today)
    assert ops.list_audit(store, since="2999-01-01") == []
    assert ops.list_audit(store, until="2000-01-01") == []
    newest = ops.list_audit(store, limit=1)[0]
    assert ops.get_audit(store, newest["id"])["id"] == newest["id"]
    with pytest.raises(NotFoundError):
        ops.get_audit(store, 999999)
    summary = ops.audit_summary(store)
    assert summary["total"] == len(ops.list_audit(store, limit=1000))
    actors = {r["key"]: r["entries"] for r in summary["by_actor"]}
    assert actors["manager-max"] == 1
    assert summary["by_action"] and summary["by_entity"]


def test_ops_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "live.db")
    backup = str(tmp_path / "backup.db")
    export = str(tmp_path / "export.json")

    def run(*argv: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *argv])

    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    assert run("backup", "create", backup) == 0
    assert run("backup", "create", backup) == 2  # overwrite refusal
    assert run("backup", "verify", backup) == 0
    assert run("backup", "verify", str(tmp_path / "missing.db")) == 1
    restored = str(tmp_path / "restored.db")
    assert run("backup", "restore", backup, "--to", restored) == 0
    assert run("export", "--output", export) == 0
    capsys.readouterr()
    assert main(["--db", db, "--json", "export", "--table", "exhibits"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["exhibits"] == 1
    fresh = str(tmp_path / "fresh.db")
    assert main(["--db", fresh, "--actor", ACTOR, "import", export]) == 0
    # Importing again into the now non-empty database is refused...
    assert main(["--db", fresh, "--actor", ACTOR, "import", export]) == 2
    # ...unless forced.
    assert main(["--db", fresh, "--actor", ACTOR, "import", export, "--force"]) == 0
    assert run("audit", "list", "--entity", "exhibit") == 0
    assert run("audit", "--entity", "exhibit") == 0  # legacy flat form
    assert run("audit", "show", "1") == 0
    assert run("audit", "show", "999999") == 1
    assert run("audit", "summary") == 0


def rich_seed(store: Store) -> None:
    """A cross-domain database built only through domain APIs."""
    from reefly import events, keepers, specimens, training, visitors

    seed(store)
    seed_tank(
        store,
        code="FRESH-1",
        name="Fresh Tank",
        salinity_class="fresh",
        temp_min_c=20,
        temp_max_c=28,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    training.create_behavior(
        store,
        ACTOR,
        code="STATION",
        name="Stationing",
        category="husbandry",
        species_code="CLOWN",
    )
    training.create_plan(
        store,
        ACTOR,
        code="PLAN-1",
        specimen_code="CLOWNS-1",
        behavior_code="STATION",
        trainer_code="ANA",
        steps=["Target", "Hold"],
        started_on="2023-08-03",
    )
    training.record_session(
        store,
        ACTOR,
        "PLAN-1",
        session_on="2023-08-03",
        trials=10,
        successes=9,
    )
    events.create_event(
        store,
        ACTOR,
        code="TALK-1",
        title="Reef talk",
        kind="talk",
        event_date="2023-08-10",
        start_time="11:00",
        capacity=2,
        price="5.00",
        exhibit_code="REEF",
    )
    events.book_event(
        store, ACTOR, event_code="TALK-1", party_size=2, booked_on="2023-08-01"
    )
    visitors.create_ticket_type(
        store, ACTOR, code="ADULT", name="Adult", category="adult", price="20.00"
    )
    visitors.sell_tickets(
        store, ACTOR, ticket_type_code="ADULT", quantity=2, sold_on="2023-08-01"
    )
    visitors.create_plan(
        store, ACTOR, code="FAMILY", name="Family", price="100.00", guest_passes=2
    )
    visitors.join_member(
        store,
        ACTOR,
        code="MEM-1",
        plan_code="FAMILY",
        name="Mem",
        email="mem@example.org",
        joined_on="2023-08-01",
    )


def tampered(payload, mutate):  # type: ignore[no-untyped-def]
    broken = json.loads(json.dumps(payload))
    mutate(broken)
    # Keep declared counts honest so only the intended check can fail.
    broken["counts"] = {name: len(rows) for name, rows in broken["tables"].items()}
    return broken


def test_import_revalidates_values() -> None:
    store = make_store()
    rich_seed(store)
    payload = ops.export_data(store)
    cases = (
        # SQLite affinity would coerce these; the domain never emits them.
        lambda p: p["tables"]["products"][0].update(stock="3"),
        lambda p: p["tables"]["products"][0].update(price_cents=12.5),
        lambda p: p["tables"]["products"][0].update(name=42),
        lambda p: p["tables"]["exhibits"][0].update(opened_on="09/07/2023"),
        lambda p: p["tables"]["exhibits"][0].update(code="reef"),
        lambda p: p["tables"]["members"][0].update(email="not-an-email"),
        lambda p: p["tables"]["events"][0].update(start_time="25:99"),
        lambda p: p["tables"]["ticket_sales"][0].update(valid_until="soon"),
    )
    for mutate in cases:
        with pytest.raises(ValidationError) as exc:
            ops.import_data(make_store(), ACTOR, tampered(payload, mutate))
        assert exc.value.code == "import_invalid"


def test_import_rejects_domain_violations_and_rolls_back(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    rich_seed(store)
    payload = ops.export_data(store)

    def overbook(p):  # type: ignore[no-untyped-def]
        booking = p["tables"]["event_bookings"][0]
        booking["party_size"] = 5
        booking["total_cents"] = 5 * booking["unit_price_cents"]

    def daily_cap(p):  # type: ignore[no-untyped-def]
        row = p["tables"]["training_sessions"][0]
        for extra in range(3):
            clone = dict(row)
            clone["id"] = 100 + extra
            clone["start_minutes"] = 600 + extra * 60
            p["tables"]["training_sessions"].append(clone)

    cases = (
        # Marine specimen landed in a fresh tank.
        lambda p: p["tables"]["specimens"][0].update(tank_code="FRESH-1"),
        # Bioload blown past tank capacity.
        lambda p: p["tables"]["species"][0].update(bioload_kg=100000),
        overbook,
        # Money that does not add up.
        lambda p: p["tables"]["retail_sales"][0].update(discount_percent=50),
        lambda p: p["tables"]["ticket_sales"][0].update(refund_cents=999999),
        lambda p: p["tables"]["members"][0].update(guest_passes_remaining=99),
        daily_cap,
        lambda p: p["tables"]["training_sessions"][0].update(
            outcome="refused", reward_grams=10
        ),
        lambda p: p["tables"]["training_plans"][0].update(status="mastered"),
    )
    for mutate in cases:
        fresh = Store(tmp_path / "fresh.db")
        with pytest.raises(ValidationError) as exc:
            ops.import_data(fresh, ACTOR, tampered(payload, mutate))
        assert exc.value.code == "import_domain_invalid", exc.value.message
        # Rolled back whole: nothing landed.
        assert fresh.scalar("SELECT COUNT(*) FROM exhibits") == 0
        assert fresh.scalar("SELECT COUNT(*) FROM specimens") == 0
        fresh.close()
        (tmp_path / "fresh.db").unlink()


def test_import_dry_run_and_validate(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    rich_seed(store)
    payload = ops.export_data(store)
    assert ops.domain_violations(store) == []
    # Dry-run against the non-empty live store validates and touches
    # nothing; no actor is required.
    before = store.scalar("SELECT COUNT(*) FROM audit_log")
    result = ops.import_data(store, "", payload, dry_run=True)
    assert result["dry_run"] is True
    assert result["domain_violations"] == []
    assert result["total_rows"] == sum(payload["counts"].values())
    assert store.scalar("SELECT COUNT(*) FROM audit_log") == before
    broken = tampered(
        payload, lambda p: p["tables"]["specimens"][0].update(tank_code="FRESH-1")
    )
    with pytest.raises(ValidationError) as exc:
        ops.import_data(store, "", broken, dry_run=True)
    assert exc.value.code == "import_domain_invalid"
    # The untampered rich export still round-trips cleanly.
    fresh = Store(tmp_path / "fresh.db")
    imported = ops.import_data(fresh, ACTOR, payload)
    assert imported["domain_violations"] == []
    assert ops.domain_violations(fresh) == []
    fresh.close()
    # Live violations are reported, not hidden.
    store.conn.execute(
        "UPDATE specimens SET tank_code = 'FRESH-1' WHERE code = 'CLOWNS-1'"
    )
    violations = ops.domain_violations(store)
    assert any("does not fit tank FRESH-1" in v for v in violations)
    # CLI: validate and import --dry-run.
    db = str(tmp_path / "live.db")
    export = str(tmp_path / "export.json")
    assert main(["--db", db, "--actor", ACTOR, "init"]) == 0
    capsys.readouterr()
    assert main(["--db", db, "--json", "validate"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    ops.write_export(store, export, force=True)
    # The live store now holds a violation, so its export must fail
    # dry-run validation against any target.
    assert main(["--db", db, "import", export, "--dry-run"]) == 2


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_forced_import_takes_pre_import_backup(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = Store(tmp_path / "live.db")
    seed(store)
    payload = ops.export_data(store)
    # Change live data after exporting; the forced import wipes it,
    # so the pre-import backup must hold the changed state.
    retail.restock_product(store, ACTOR, "PLUSH", quantity=10, reason="extra")
    result = ops.import_data(store, ACTOR, payload, force=True)
    assert result["wiped_existing"] is True
    assert retail.get_product(store, "PLUSH")["stock"] == 3
    backup = result["pre_import_backup"]
    assert backup is not None
    backup_path = tmp_path / os.path.basename(backup)
    assert backup_path.exists()
    assert mode(backup_path) == 0o600
    assert (tmp_path / (backup_path.name + ".manifest.json")).exists()
    info = ops.verify_backup(backup_path)
    assert info["schema_version"] == LATEST_VERSION
    # The backup restores the pre-wipe state, not the imported one.
    ops.restore_backup(store, ACTOR, backup_path, tmp_path / "restored.db")
    restored = Store(tmp_path / "restored.db")
    assert retail.get_product(restored, "PLUSH")["stock"] == 13
    restored.close()
    store.close()
    # In-memory forced imports have nothing on disk to back up.
    memory = make_store()
    seed(memory)
    memory_payload = ops.export_data(memory)
    memory_result = ops.import_data(memory, ACTOR, memory_payload, force=True)
    assert memory_result["pre_import_backup"] is None
    # Dry runs never back up or wipe.
    dry = ops.import_data(memory, ACTOR, memory_payload, dry_run=True)
    assert dry["pre_import_backup"] is None
    assert dry["wiped_existing"] is False
    # An import into an empty file database needs no backup.
    empty = Store(tmp_path / "empty.db")
    empty_result = ops.import_data(empty, ACTOR, payload)
    assert empty_result["pre_import_backup"] is None
    empty.close()


def test_domain_violations_are_exhaustive() -> None:
    from reefly import keepers, waste

    store = make_store()
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    waste.create_stream(
        store,
        ACTOR,
        code="GEN",
        name="General",
        category="general",
        contamination_limit_percent=100,
    )
    waste.create_contractor(store, ACTOR, code="CITY", name="City Waste")
    waste.create_bin(
        store,
        ACTOR,
        code="BIN-GEN",
        stream_code="GEN",
        location="dock",
        capacity_kg=100,
        installed_on="2023-08-03",
    )
    # 25 overfilled collections written behind the domain module's
    # back: validate must report all 25, not a capped sample.
    for day in range(1, 26):
        store.conn.execute(
            "INSERT INTO waste_collections (bin_code, contractor_code,"
            " keeper_code, collected_on, weight_kg, created_at)"
            " VALUES ('BIN-GEN', 'CITY', 'ANA', ?, 500, '2023-08-03')",
            (f"2023-08-{day:02d}",),
        )
    violations = ops.domain_violations(store)
    overfill = [v for v in violations if "overfill reason" in v]
    assert len(overfill) == 25
