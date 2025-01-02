"""Outbreak exposure tracing: direct/indirect contacts, watch, confirm."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import biosecurity, exposure, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    """REEF-1 sick tank; MOVED-1 left it for REEF-2 today; OTHER-1
    already lived in REEF-2; RES-A stayed in REEF-1; FAR-1 in REEF-3
    never shared water with any of them."""
    store = make_store()
    seed_tank(store)  # REEF-1
    seed_tank(store, code="REEF-2")
    seed_tank(store, code="REEF-3")
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="RES-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on=day(-20),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="MOVED-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on=day(-20),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="OTHER-1",
        species_code="CLOWN",
        tank_code="REEF-2",
        quantity=4,
        acquired_on=day(-20),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="FAR-1",
        species_code="CLOWN",
        tank_code="REEF-3",
        quantity=4,
        acquired_on=day(-20),
    )
    specimens.transfer_specimen(
        store, ACTOR, "MOVED-1", "REEF-2", reason="display rotation"
    )
    biosecurity.create_threat(
        store,
        ACTOR,
        code="ICH",
        name="Marine ich",
        kind="parasite",
        host_scope="fish",
        severity="high",
        fallow_days=30,
    )
    biosecurity.report_outbreak(
        store,
        ACTOR,
        code="OB-1",
        threat_code="ICH",
        tank_code="REEF-1",
        detected_on=day(-1),
        severity="high",
    )
    biosecurity.record_observation(
        store,
        ACTOR,
        "OB-1",
        result="positive",
        observed_on=day(-1),
        affected_count=3,
        specimen_code="RES-A",
    )
    biosecurity.set_outbreak_status(store, ACTOR, "OB-1", "confirmed", on=day(-1))
    return store


def test_migration_64_tables_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 64
    assert store.table_exists("exposure_traces")
    assert store.table_exists("exposure_contacts")


def test_migration_64_upgrades_a_63_database(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (63)")
    for version, sql in MIGRATIONS:
        if version <= 63:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as store:
        assert store.schema_version() >= 64
        assert store.table_exists("exposure_traces")


def test_trace_finds_direct_transferred_and_indirect_contacts() -> None:
    store = seeded()
    trace = exposure.trace_outbreak(
        store, ACTOR, code="TR-1", outbreak_code="OB-1", traced_on=day(0)
    )
    # Default window is the threat's 30-day fallow period.
    assert trace["window_days"] == 30
    assert trace["window_start_on"] == day(-31)
    by_code = {c["specimen_code"]: c for c in trace["contacts"]}
    assert set(by_code) == {"RES-A", "MOVED-1", "OTHER-1"}

    resident = by_code["RES-A"]
    assert resident["exposure_kind"] == "direct-resident"
    assert resident["risk"] == "high"  # high-severity outbreak
    assert resident["recommendation"] == "test"
    assert resident["current_tank_code"] == "REEF-1"

    moved = by_code["MOVED-1"]
    assert moved["exposure_kind"] == "transferred-out"
    assert moved["risk"] == "high"
    assert moved["recommendation"] == "quarantine"
    assert moved["current_tank_code"] == "REEF-2"
    assert moved["watch_until"] == day(30)

    indirect = by_code["OTHER-1"]
    assert indirect["exposure_kind"] == "indirect"
    assert indirect["risk"] == "medium"
    assert indirect["recommendation"] == "watch"

    assert trace["tanks_affected"] == ["REEF-1", "REEF-2"]
    assert trace["by_risk"] == {"high": 2, "medium": 1}
    assert ops.domain_violations(store) == []


def test_contact_watch_clear_and_confirm_opens_outbreak() -> None:
    store = seeded()
    exposure.trace_outbreak(
        store, ACTOR, code="TR-1", outbreak_code="OB-1", traced_on=day(0)
    )
    # Clearing inside the watch window is refused.
    with pytest.raises(ConflictError) as exc:
        exposure.set_contact_status(
            store, ACTOR, "TR-1", "OTHER-1", "cleared", on=day(5)
        )
    assert exc.value.code == "watch_not_elapsed"
    # Dismissal needs a reason.
    with pytest.raises(ValidationError):
        exposure.set_contact_status(
            store, ACTOR, "TR-1", "OTHER-1", "dismissed", on=day(5)
        )

    quarantined = exposure.set_contact_status(
        store,
        ACTOR,
        "TR-1",
        "MOVED-1",
        "quarantined",
        on=day(0),
        reason="moved to isolation",
    )
    assert quarantined["status"] == "quarantined"

    confirmed = exposure.set_contact_status(
        store,
        ACTOR,
        "TR-1",
        "MOVED-1",
        "confirmed",
        on=day(2),
        reason="white spots visible",
    )
    assert confirmed["linked_outbreak_code"] == "TR-1-MOVED-1"
    outbreak = biosecurity.get_outbreak(store, "TR-1-MOVED-1")
    assert outbreak["tank_code"] == "REEF-2"
    assert outbreak["threat_code"] == "ICH"
    assert outbreak["status"] == "suspected"

    cleared = exposure.set_contact_status(
        store, ACTOR, "TR-1", "OTHER-1", "cleared", on=day(31)
    )
    assert cleared["status"] == "cleared"
    # RES-A is still watching, so the trace stays open...
    assert exposure.get_trace(store, "TR-1")["status"] == "open"
    exposure.set_contact_status(
        store,
        ACTOR,
        "TR-1",
        "RES-A",
        "dismissed",
        on=day(31),
        reason="negative screening panel",
    )
    # ...until the last open contact resolves.
    assert exposure.get_trace(store, "TR-1")["status"] == "closed"
    with pytest.raises(ConflictError) as exc:
        exposure.set_contact_status(
            store, ACTOR, "TR-1", "RES-A", "watching", on=day(32)
        )
    assert exc.value.code == "trace_closed"
    assert ops.domain_violations(store) == []


def test_due_contacts_and_report() -> None:
    store = seeded()
    exposure.trace_outbreak(
        store, ACTOR, code="TR-1", outbreak_code="OB-1", traced_on=day(0)
    )
    due = exposure.due_contacts(store, as_of=day(0))
    # Both high-risk contacts are still merely watching.
    assert {d["specimen_code"] for d in due} == {"RES-A", "MOVED-1"}
    due = exposure.due_contacts(store, as_of=day(31))
    assert {d["specimen_code"] for d in due} == {"RES-A", "MOVED-1", "OTHER-1"}
    report = exposure.exposure_report(store, as_of=day(0))
    assert report["open_traces"] == 1
    assert report["contacts"] == 3
    assert report["high_risk_contacts"] == 2
    traces = exposure.list_traces(store, outbreak_code="OB-1")
    assert traces[0]["contact_count"] == 3
    assert traces[0]["open_contacts"] == 3


def test_trace_refusals() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        exposure.trace_outbreak(
            store,
            ACTOR,
            code="TR-1",
            outbreak_code="OB-1",
            traced_on=day(-5),
        )
    assert exc.value.code == "traced_before_detection"
    exposure.trace_outbreak(
        store, ACTOR, code="TR-1", outbreak_code="OB-1", traced_on=day(0)
    )
    with pytest.raises(ConflictError) as exc:
        exposure.trace_outbreak(
            store,
            ACTOR,
            code="TR-1",
            outbreak_code="OB-1",
            traced_on=day(0),
        )
    assert exc.value.code == "duplicate"
    # A narrow window that starts after MOVED-1 arrived still catches
    # the residents; an explicit window is honoured.
    narrow = exposure.trace_outbreak(
        store,
        ACTOR,
        code="TR-2",
        outbreak_code="OB-1",
        window_days=1,
        traced_on=day(0),
    )
    assert narrow["window_start_on"] == day(-2)


def test_cli_trace_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "r.db"

    def run(*argv):  # type: ignore[no-untyped-def]
        return main(["--db", str(db), "--actor", ACTOR, *argv])

    def run_json(*argv):  # type: ignore[no-untyped-def]
        capsys.readouterr()
        assert main(["--db", str(db), "--actor", ACTOR, "--json", *argv]) == 0
        return json.loads(capsys.readouterr().out)

    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    for code in ("REEF-1", "REEF-2"):
        assert (
            run(
                "tank",
                "create",
                code,
                "--exhibit",
                "REEF",
                "--name",
                code,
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
    assert (
        run(
            "species",
            "create",
            "CLOWN",
            "--common-name",
            "Clownfish",
            "--scientific-name",
            "Amphiprion ocellaris",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "24",
            "--temp-max-c",
            "26",
            "--ph-min",
            "7.9",
            "--ph-max",
            "8.4",
            "--salinity-min-ppt",
            "30",
            "--salinity-max-ppt",
            "36",
            "--diet",
            "omnivore",
            "--temperament",
            "peaceful",
            "--adult-size-cm",
            "11",
            "--min-group-size",
            "2",
        )
        == 0
    )
    assert (
        run(
            "specimen",
            "create",
            "MOVED-1",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
            "--quantity",
            "4",
            "--acquired-on",
            day(-20),
        )
        == 0
    )
    assert run("specimen", "transfer", "MOVED-1", "--to", "REEF-2") == 0
    assert (
        run(
            "biosecurity",
            "threat-create",
            "ICH",
            "--name",
            "Marine ich",
            "--kind",
            "parasite",
            "--fallow-days",
            "30",
        )
        == 0
    )
    assert (
        run(
            "biosecurity",
            "outbreak",
            "OB-1",
            "--threat",
            "ICH",
            "--tank",
            "REEF-1",
            "--detected-on",
            day(-1),
        )
        == 0
    )
    trace = run_json(
        "biosecurity",
        "trace",
        "TR-1",
        "--outbreak",
        "OB-1",
        "--traced-on",
        day(0),
    )
    assert trace["contact_count"] == 1
    assert trace["contacts"][0]["recommendation"] == "quarantine"
    contacts = run_json("biosecurity", "contacts", "TR-1")
    assert [c["specimen_code"] for c in contacts] == ["MOVED-1"]
    shown = run_json("biosecurity", "trace-show", "TR-1")
    assert shown["tanks_affected"] == ["REEF-2"]
    assert run("biosecurity", "trace-due", "--as-of", day(0)) == 0
    report = run_json("biosecurity", "trace-report", "--as-of", day(0))
    assert report["open_contacts"] == 1
    updated = run_json(
        "biosecurity",
        "contact-status",
        "TR-1",
        "MOVED-1",
        "quarantined",
        "--on",
        day(0),
    )
    assert updated["status"] == "quarantined"
