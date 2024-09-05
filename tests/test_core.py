"""Core: values, store, migrations, audit, rendering."""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import keepers, values
from reefly.errors import ConflictError, StoreError, ValidationError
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
    assert values.parse_date("2023-12-24") == "2023-12-24"
    with pytest.raises(ValidationError):
        values.parse_date("24/12/2023")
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
            " updated_at) VALUES ('X1', 'x', '2023-01-01', 't', 't')"
        )
        raise RuntimeError("boom")
    assert store.one("SELECT code FROM exhibits WHERE code='X1'") is None


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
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


def test_shared_date_helpers() -> None:
    assert values.date_or_today("2023-08-03", "on") == "2023-08-03"
    assert values.date_or_today(None, "on") == values.today_iso()
    assert values.date_or_today("", "on") == values.today_iso()
    with pytest.raises(ValidationError) as exc:
        values.date_or_today("03/08/2023", "on")
    assert exc.value.code == "invalid_date"
    assert values.add_days("2023-01-31", 1) == "2023-02-01"
    assert values.add_days("2023-03-01", -1) == "2023-02-28"
    assert values.add_days("2024-02-28", 1) == "2024-02-29"
    assert values.days_between("2023-08-03", "2023-08-10") == 7
    assert values.days_between("2023-08-10", "2023-08-03") == -7
    values.require_not_before("2023-08-03", "2023-08-03", "on", "start")
    with pytest.raises(ValidationError) as exc:
        values.require_not_before("2023-08-02", "2023-08-03", "on", "start")
    assert exc.value.code == "date_order"


def test_date_helpers_are_not_redefined_per_module() -> None:
    """Regression guard: the helpers live once, in reefly.values.

    They were previously copy-pasted into 17 domain modules, which is
    exactly the drift the 0.34.0 cleanup removed.
    """
    src = Path(__file__).resolve().parent.parent / "src" / "reefly"
    offenders = []
    for module in sorted(src.glob("*.py")):
        if module.name == "values.py":
            continue
        text = module.read_text(encoding="utf-8")
        if re.search(
            r"^def _(date_or_today|add_days|days_between|require_not_before)\(",
            text,
            re.M,
        ):
            offenders.append(module.name)
    assert offenders == []


def test_money_helper_is_not_redefined_per_module() -> None:
    """Regression guard: the helper lives once, in reefly.values.

    Collection and transport each carried a near-identical
    ``_money`` copy until the 1.6.1 cleanup; callers use
    ``values.optional_money_cents``.
    """
    src = Path(__file__).resolve().parent.parent / "src" / "reefly"
    offenders = [
        module.name
        for module in sorted(src.glob("*.py"))
        if module.name != "values.py"
        and re.search(
            r"^def _?money\(",
            module.read_text(encoding="utf-8"),
            re.M,
        )
    ]
    assert offenders == []
    assert values.optional_money_cents(None, "cost") == 0
    assert values.optional_money_cents("12.50", "cost") == 1250
    assert values.optional_money_cents(300, "cost") == 300
    with pytest.raises(ValidationError):
        values.optional_money_cents(-1, "cost")


def test_equipment_moves_are_not_redefined_per_module() -> None:
    """Regression guard: the status machine lives in reefly.values.

    Alkalinity, ozone, power, rodi, skimmer and uv each carried a
    copy-pasted ``_MANUAL_MOVES`` map and guard clause until the
    1.6.2 cleanup; modules now declare only their fault statuses
    and recovery hints.
    """
    src = Path(__file__).resolve().parent.parent / "src" / "reefly"
    offenders = [
        module.name
        for module in sorted(src.glob("*.py"))
        if module.name != "values.py"
        and re.search(
            r"_MANUAL_MOVES\s*[:=]\s*\{",
            module.read_text(encoding="utf-8"),
        )
    ]
    assert offenders == []
    moves = values.equipment_manual_moves(("degraded", "tripped"))
    assert moves["running"] == ("standby", "maintenance", "decommissioned")
    assert moves["degraded"] == ("decommissioned",)
    assert moves["decommissioned"] == ()
    with pytest.raises(ConflictError) as exc:
        values.guard_manual_move("unit", "UV-1", "degraded", "running", moves)
    assert exc.value.code == "status_move_refused"
    with pytest.raises(ConflictError) as exc:
        values.guard_manual_move("unit", "UV-1", "running", "running", moves)
    assert exc.value.code == "status_unchanged"


def test_active_keeper_helper_is_not_redefined_per_module() -> None:
    """Regression guard: the helper lives once, in reefly.keepers.

    It was previously copy-pasted verbatim into 16 domain modules,
    which the 0.54.0 cleanup removed; callers use
    ``keepers.require_active_keeper``.
    """
    src = Path(__file__).resolve().parent.parent / "src" / "reefly"
    offenders = [
        module.name
        for module in sorted(src.glob("*.py"))
        if module.name != "keepers.py"
        and re.search(
            r"^def _?require_active_keeper\(",
            module.read_text(encoding="utf-8"),
            re.M,
        )
    ]
    assert offenders == []
    store = make_store()
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "EVE", "on-leave", reason="holiday")
    assert keepers.require_active_keeper(store, "ANA", "work")["code"] == "ANA"
    with pytest.raises(ConflictError) as exc:
        keepers.require_active_keeper(store, "EVE", "work")
    assert exc.value.code == "keeper_not_active"
    assert "cannot work" in exc.value.message


def test_no_assert_control_flow_in_src() -> None:
    """Asserts vanish under python -O; store.require_row replaces them."""
    src = Path(__file__).resolve().parent.parent / "src" / "reefly"
    offenders = [
        module.name
        for module in sorted(src.glob("*.py"))
        if re.search(r"^\s*assert ", module.read_text(encoding="utf-8"), re.M)
    ]
    assert offenders == []


def test_dependabot_and_env_example_present() -> None:
    root = Path(__file__).resolve().parent.parent
    dependabot = (root / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert 'package-ecosystem: "pip"' in dependabot
    assert 'package-ecosystem: "github-actions"' in dependabot
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "REEFLY_DB=" in env_example
    assert "REEFLY_ACTOR=" in env_example


def test_cli_package_stays_split_by_area() -> None:
    """Regression guard: no return to a single god-file CLI.

    Until 0.55.0 ``cli.py`` was 13,405 lines with a ~9,000-line
    dispatch if-chain (the top finding of the $315-milestone API
    grade). The command surface now lives in ``reefly.cli`` area
    modules, each registering and handling its own commands; this
    guard fails if a module grows back past 1,000 lines or loses
    its register/handle pair.
    """
    cli_dir = Path(__file__).resolve().parent.parent / "src" / "reefly" / "cli"
    assert not (cli_dir.parent / "cli.py").exists()
    modules = sorted(cli_dir.glob("*.py"))
    assert len(modules) >= 20
    for module in modules:
        text = module.read_text(encoding="utf-8")
        assert len(text.splitlines()) < 1000, module.name
        if module.name not in ("__init__.py", "_common.py"):
            assert "def register(" in text, module.name
            assert "def handle(" in text, module.name


def test_cli_command_surface_is_stable() -> None:
    """The 126 top-level commands, in --help order, survive the split."""
    import argparse

    from reefly.cli import build_parser, dispatch
    from reefly.errors import ReeflyError

    parser = build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    commands = list(subparsers.choices)
    assert len(commands) == 126
    assert commands[:4] == ["init", "health", "doctor", "exhibit"]
    assert commands[-3:] == ["import", "validate", "audit"]
    store = make_store()
    args = argparse.Namespace(actor=ACTOR, command="no-such-command")
    with pytest.raises(ReeflyError) as exc:
        dispatch(store, args)
    assert exc.value.code == "unknown_command"


def test_ops_package_stays_split_by_concern() -> None:
    """Regression guard: ops must not regrow into one grab-bag module.

    Until 0.71.0 ``ops.py`` was 2,847 lines mixing backup,
    export/import, ~130 invariant SQL checks and the audit trail
    (flagged in the $420-milestone API grade). It is now the
    ``reefly.ops`` package; this guard fails if a submodule grows
    past 1,000 lines or the public re-exports disappear.
    """
    from reefly import ops

    ops_dir = Path(__file__).resolve().parent.parent / "src" / "reefly" / "ops"
    assert not (ops_dir.parent / "ops.py").exists()
    modules = sorted(ops_dir.glob("*.py"))
    assert {m.name for m in modules} >= {
        "__init__.py",
        "tables.py",
        "backup.py",
        "transfer.py",
        "invariants.py",
        "audit.py",
    }
    for module in modules:
        assert len(module.read_text(encoding="utf-8").splitlines()) < 1000, module.name
    for name in (
        "create_backup",
        "verify_backup",
        "restore_backup",
        "export_data",
        "write_export",
        "import_data",
        "import_file",
        "domain_violations",
        "list_audit",
        "get_audit",
        "audit_summary",
        "NON_EXPORTABLE_TABLES",
    ):
        assert hasattr(ops, name), name
