"""Operations: backup, verify, restore, export/import, audit."""

from __future__ import annotations

import json
import os
import sqlite3
import stat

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
    retail.create_sale(store, ACTOR, lines=[("PLUSH", 2)], sold_on="2026-07-09")


def mode(path) -> int:  # type: ignore[no-untyped-def]
    return stat.S_IMODE(os.stat(path).st_mode)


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
