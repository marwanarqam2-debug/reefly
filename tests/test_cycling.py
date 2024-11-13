"""Nitrogen-cycle establishment: phases, gate, override, alerts."""

from __future__ import annotations

import json
import sqlite3

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import cycling, keepers, ops, specimens, water
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)  # REEF-1, empty
    seed_species(store)
    keepers.create_keeper(
        store, ACTOR, code="ANA", name="Ana Senior", role="senior-keeper"
    )
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben Keeper")
    return store


def panel(store, day, ammonia, nitrite, nitrate):  # type: ignore[no-untyped-def]
    return water.record_test(
        store,
        ACTOR,
        "REEF-1",
        tested_on=day,
        ammonia=ammonia,
        nitrite=nitrite,
        nitrate=nitrate,
    )


def test_migration_63_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 63
    assert store.table_exists("tank_cycles")
    assert store.table_exists("tank_cycle_doses")
    assert store.table_exists("tank_cycle_events")


def test_migration_63_upgrades_a_62_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (62)")
    for version, sql in MIGRATIONS:
        if version <= 62:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as store:
        assert store.schema_version() >= 63
        assert store.table_exists("tank_cycles")


def test_full_cycle_reaches_cycled_and_unlocks_stocking() -> None:
    store = seeded()
    cycle = cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-1",
        started_on="2026-01-01",
    )
    assert cycle["status"] == "setup"
    dose = cycling.record_dose(
        store, ACTOR, "CYC-1", solution_percent=10, dosed_on="2026-01-01"
    )
    # 2 mg/L in 120,000 L from 10% solution: 2*120000/(10*10) ml.
    assert dose["amount_ml"] == 2400.0
    assert dose["cycle_status"] == "dosing"

    panel(store, "2026-01-02", 2.0, 0.0, 0.0)
    panel(store, "2026-01-05", 1.0, 1.5, 2.0)
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-05")
    assert result["status"] == "nitrite-spike"
    assert result["changed"] is True
    assert result["assessment"]["peak_nitrite_mg_l"] == 1.5

    panel(store, "2026-01-09", 0.1, 0.4, 10.0)
    panel(store, "2026-01-12", 0.01, 0.01, 15.0)
    # One clean day is not enough.
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-12")
    assert result["status"] == "nitrate-present"
    assert result["assessment"]["criteria"]["two_consecutive_clean_days"] is False

    panel(store, "2026-01-13", 0.0, 0.0, 16.0)
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-13")
    assert result["status"] == "cycled"
    assert result["cycled_on"] == "2026-01-13"
    assert all(result["assessment"]["criteria"].values())

    specimen = specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    assert specimen["status"] == "resident"
    assert ops.domain_violations(store) == []


def test_stocking_gate_and_senior_override() -> None:
    store = seeded()
    cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-1",
        started_on="2026-01-01",
    )
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWN-1",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=4,
        )
    assert exc.value.code == "tank_not_cycled"

    # A plain keeper cannot override, and a senior needs a reason.
    with pytest.raises(ConflictError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWN-1",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=4,
            cycle_override_by="BEN",
            cycle_override_reason="urgent",
        )
    assert exc.value.code == "override_role_required"
    with pytest.raises(ValidationError) as exc:
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWN-1",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=4,
            cycle_override_by="ANA",
        )
    assert exc.value.code == "reason_required"

    specimen = specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        cycle_override_by="ANA",
        cycle_override_reason="seeded media from REEF display, tested clean",
    )
    assert specimen["status"] == "resident"
    cycle = cycling.get_cycle(store, "CYC-1")
    overrides = [e for e in cycle["events"] if e["kind"] == "stocking-override"]
    assert len(overrides) == 1
    assert "ANA" in overrides[0]["detail"]
    assert ops.domain_violations(store) == []


def test_cycle_refusals() -> None:
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    with pytest.raises(ConflictError) as exc:
        cycling.start_cycle(store, ACTOR, code="CYC-1", tank_code="REEF-1")
    assert exc.value.code == "tank_not_empty"

    seed_tank(store, code="REEF-2")
    with pytest.raises(ValidationError) as exc:
        cycling.start_cycle(
            store,
            ACTOR,
            code="CYC-1",
            tank_code="REEF-2",
            method="seeded-media",
        )
    assert exc.value.code == "seeded_from_required"
    # REEF-1 holds animals, so it is a mature seed source.
    cycle = cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-2",
        method="seeded-media",
        seeded_from_tank_code="REEF-1",
        started_on="2026-01-01",
    )
    assert cycle["seeded_from_tank_code"] == "REEF-1"
    with pytest.raises(ConflictError) as exc:
        cycling.start_cycle(store, ACTOR, code="CYC-2", tank_code="REEF-2")
    assert exc.value.code == "cycle_already_open"
    with pytest.raises(NotFoundError):
        cycling.get_cycle(store, "NOPE")


def test_seeded_cycle_minimum_duration_and_regression() -> None:
    store = seeded()
    seed_tank(store, code="REEF-2")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-2",
        method="seeded-media",
        seeded_from_tank_code="REEF-1",
        started_on="2026-01-01",
    )

    def panel2(day, ammonia, nitrite, nitrate):  # type: ignore[no-untyped-def]
        return water.record_test(
            store,
            ACTOR,
            "REEF-2",
            tested_on=day,
            ammonia=ammonia,
            nitrite=nitrite,
            nitrate=nitrate,
        )

    panel2("2026-01-02", 0.0, 0.0, 8.0)
    panel2("2026-01-03", 0.0, 0.0, 9.0)
    # Clean, but only two days in: seeded media still needs three.
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-03")
    assert result["status"] != "cycled"
    assert result["assessment"]["criteria"]["minimum_duration"] is False
    panel2("2026-01-04", 0.0, 0.0, 9.0)
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-04")
    assert result["status"] == "cycled"

    # Readings go dirty again: the gate re-closes.
    panel2("2026-01-06", 1.2, 0.8, 9.0)
    result = cycling.evaluate_cycle(store, ACTOR, "CYC-1", as_of="2026-01-06")
    assert result["status"] == "nitrite-spike"
    assert result["cycled_on"] is None


def test_water_alerts_suppressed_only_during_cycle() -> None:
    store = seeded()
    row = panel(store, "2026-01-01", 2.0, 1.0, 0.0)
    assert row["alerts_created"] >= 2  # no cycle yet: alerts fire

    store2 = seeded()
    cycling.start_cycle(
        store2,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-1",
        started_on="2026-01-01",
    )
    row = water.record_test(
        store2,
        ACTOR,
        "REEF-1",
        tested_on="2026-01-02",
        ammonia=2.0,
        nitrite=1.0,
        nitrate=150.0,
    )
    alerts = water.list_alerts(store2, tank_code="REEF-1", status="open")
    # Ammonia/nitrite suppressed; nitrate still alerts.
    assert [a["parameter"] for a in alerts] == ["nitrate"]
    assert row["alerts_created"] == 1


def test_fail_abandon_due_and_report() -> None:
    store = seeded()
    cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-1",
        tank_code="REEF-1",
        started_on="2026-01-01",
    )
    for day in ("2026-01-01", "2026-01-08", "2026-01-15"):
        cycling.record_dose(store, ACTOR, "CYC-1", amount_ml=100, dosed_on=day)
    panel(store, "2026-01-16", 2.0, 0.0, 0.0)
    report = cycling.cycle_report(store, "CYC-1", as_of="2026-01-25")
    assert report["assessment"]["stalled"] is True
    assert report["stocking_allowed"] is False
    due = cycling.due_cycles(store, as_of="2026-01-25")
    assert [d["code"] for d in due] == ["CYC-1"]
    assert any("stalled" in r for r in due[0]["due_reasons"])

    failed = cycling.fail_cycle(
        store,
        ACTOR,
        "CYC-1",
        reason="pH crashed; restarting",
        on="2026-01-25",
    )
    assert failed["status"] == "failed"
    with pytest.raises(ConflictError) as exc:
        cycling.record_dose(store, ACTOR, "CYC-1", amount_ml=10)
    assert exc.value.code == "cycle_closed"
    with pytest.raises(ConflictError):
        cycling.evaluate_cycle(store, ACTOR, "CYC-1")

    # A fresh cycle can start after failure; abandoning needs a reason.
    cycling.start_cycle(
        store,
        ACTOR,
        code="CYC-2",
        tank_code="REEF-1",
        started_on="2026-01-26",
    )
    abandoned = cycling.abandon_cycle(
        store, ACTOR, "CYC-2", reason="tank repurposed", on="2026-01-27"
    )
    assert abandoned["status"] == "abandoned"
    assert [c["code"] for c in cycling.list_cycles(store, tank_code="REEF-1")] == [
        "CYC-2",
        "CYC-1",
    ]
    assert ops.domain_violations(store) == []


def test_dose_calculator() -> None:
    assert (
        cycling.dose_millilitres(volume_litres=1000, target_mg_l=2, solution_percent=10)
        == 20.0
    )
    with pytest.raises(ValidationError):
        cycling.dose_millilitres(volume_litres=1000, target_mg_l=2, solution_percent=0)


def test_cli_cycle_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "r.db"

    def run(*argv):  # type: ignore[no-untyped-def]
        return main(["--db", str(db), "--actor", ACTOR, *argv])

    def run_json(*argv):  # type: ignore[no-untyped-def]
        capsys.readouterr()
        assert main(["--db", str(db), "--actor", ACTOR, "--json", *argv]) == 0
        return json.loads(capsys.readouterr().out)

    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    assert (
        run(
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Main",
            "--volume-litres",
            "10000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "100",
        )
        == 0
    )
    calc = run_json(
        "tank",
        "cycle",
        "dose-calc",
        "--volume-litres",
        "10000",
        "--target-mg-l",
        "2",
        "--solution-percent",
        "10",
    )
    assert calc["amount_ml"] == 200.0
    started = run_json(
        "tank",
        "cycle",
        "start",
        "CYC-1",
        "--tank",
        "REEF-1",
        "--started-on",
        "2026-01-01",
    )
    assert started["status"] == "setup"
    dose = run_json(
        "tank",
        "cycle",
        "dose",
        "CYC-1",
        "--solution-percent",
        "10",
        "--dosed-on",
        "2026-01-01",
    )
    assert dose["amount_ml"] == 200.0
    shown = run_json("tank", "cycle", "show", "CYC-1", "--as-of", "2026-01-02")
    assert shown["assessment"]["dose_count"] == 1
    listed = run_json("tank", "cycle", "list", "--tank", "REEF-1")
    assert [c["code"] for c in listed] == ["CYC-1"]
    assert run("tank", "cycle", "due", "--as-of", "2026-01-10") == 0
    failed = run_json(
        "tank",
        "cycle",
        "fail",
        "CYC-1",
        "--reason",
        "leak",
        "--on",
        "2026-01-10",
    )
    assert failed["status"] == "failed"
