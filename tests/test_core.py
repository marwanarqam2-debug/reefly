"""Core: values, store, migrations, audit, rendering."""

from __future__ import annotations

import os
import stat

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import values
from reefly.errors import StoreError, ValidationError
from reefly.render import key_values, table, to_json
from reefly.schema import LATEST_VERSION
from reefly.store import Store


def test_code_validation_normalises_case() -> None:
    assert values.validate_code("reef-1") == "REEF-1"
    with pytest.raises(ValidationError):
        values.validate_code("x")
    with pytest.raises(ValidationError):
        values.validate_code("has space")


def test_money_round_trip() -> None:
    assert values.parse_money_cents("12.50") == 1250
    assert values.parse_money_cents("-3") == -300
    assert values.parse_money_cents("1,234.5") == 123450
    assert values.format_money(123450) == "$1,234.50"
    assert values.format_money(-300) == "-$3.00"
    with pytest.raises(ValidationError):
        values.parse_money_cents("12.345")


def test_dates_and_ranges() -> None:
    assert values.parse_date("2026-12-24") == "2026-12-24"
    with pytest.raises(ValidationError):
        values.parse_date("24/12/2026")
    with pytest.raises(ValidationError):
        values.validate_range(5, 5, "temperature")
    assert values.validate_range(5, 5, "salinity", allow_equal=True) == (5, 5)


def test_actor_required() -> None:
    with pytest.raises(ValidationError) as exc:
        values.require_actor("  ")
    assert exc.value.code == "actor_required"
    assert values.require_actor(" ana ") == "ana"


def test_fresh_store_migrates_and_audits() -> None:
    store = make_store()
    assert store.schema_version() == LATEST_VERSION
    seed_exhibit(store)
    rows = store.all("SELECT * FROM audit_log")
    assert len(rows) == 1
    assert rows[0]["actor"] == ACTOR
    assert rows[0]["entity"] == "exhibit"


def test_mutation_rolls_back_on_error() -> None:
    store = make_store()
    with pytest.raises(RuntimeError), store.mutate(ACTOR) as conn:
        conn.execute(
            "INSERT INTO exhibits (code, name, opened_on, created_at,"
            " updated_at) VALUES ('X1', 'x', '2026-01-01', 't', 't')"
        )
        raise RuntimeError("boom")
    assert store.one("SELECT code FROM exhibits WHERE code='X1'") is None


def test_database_file_is_private(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    with Store(path):
        pass
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_future_schema_rejected(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    with Store(path) as store:
        store.conn.execute(
            "UPDATE schema_version SET version = ?", (LATEST_VERSION + 1,)
        )
    with pytest.raises(StoreError):
        Store(path)


def test_rendering() -> None:
    assert table([], [("a", "A")]) == "(none)"
    rendered = table([{"a": 1, "b": True}], [("a", "A"), ("b", "B")])
    assert "yes" in rendered
    assert key_values([("x", None)]) == "x  -"
    assert '"a": 1' in to_json({"a": 1})
