"""Identification marks: uniqueness, verification, replacement chain."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import identification, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store, min_group_size=1)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-400),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        acquired_on=day(-400),
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-G",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on=day(-400),
    )
    return store


def test_migration_69_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 69
    assert store.table_exists("identification_marks")
    assert store.table_exists("mark_verifications")
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (68)")
    for version, sql in MIGRATIONS:
        if version <= 68:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 69
        assert upgraded.table_exists("identification_marks")


def test_apply_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        identification.apply_mark(
            store,
            ACTOR,
            specimen_code="CLOWNS-G",
            kind="pit-tag",
            code="PIT-1",
        )
    assert exc.value.code == "mark_needs_individual"
    photo = identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWNS-G",
        kind="photo-id",
        code="PHOTO-G",
        applied_on=day(-10),
    )
    assert photo["status"] == "active"
    mark = identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="pit-tag",
        code="PIT-1",
        applied_on=day(-200),
        location="dorsal muscle",
    )
    assert mark["verify_due_on"] == day(-20)  # 180-day interval
    assert mark["verification_overdue"] is True
    with pytest.raises(ConflictError) as exc:
        identification.apply_mark(
            store,
            ACTOR,
            specimen_code="CLOWN-2",
            kind="pit-tag",
            code="PIT-1",
        )
    assert exc.value.code == "mark_code_in_use"
    with pytest.raises(ConflictError) as exc:
        identification.apply_mark(
            store,
            ACTOR,
            specimen_code="CLOWN-1",
            kind="pit-tag",
            code="PIT-9",
        )
    assert exc.value.code == "mark_kind_already_active"
    found = identification.lookup_code(store, "PIT-1")
    assert found["specimen_code"] == "CLOWN-1"
    with pytest.raises(NotFoundError):
        identification.lookup_code(store, "NOPE")


def test_verify_mismatch_and_recovery() -> None:
    store = seeded()
    mark = identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="pit-tag",
        code="PIT-1",
        applied_on=day(-200),
    )
    bad = identification.verify_mark(
        store, ACTOR, mark["id"], read_code="PIT-2", on=day(-1)
    )
    assert bad["matched"] is False
    assert bad["mismatch_open"] is True
    assert bad["last_verified_on"] is None
    due = identification.identification_due(store)
    assert [m["id"] for m in due["open_mismatches"]] == [mark["id"]]
    good = identification.verify_mark(
        store, ACTOR, mark["id"], read_code="PIT-1", on=day(0)
    )
    assert good["matched"] is True
    assert good["mismatch_open"] is False
    assert good["verification_overdue"] is False
    history = identification.list_verifications(store, mark["id"])
    assert [h["matched"] for h in history] == [False, True]


def test_lost_replace_and_code_reissue() -> None:
    store = seeded()
    mark = identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="external-tag",
        code="EXT-1",
        applied_on=day(-100),
    )
    replacement = identification.replace_mark(
        store,
        ACTOR,
        mark["id"],
        new_code="EXT-2",
        reason="tag faded unreadable",
    )
    assert replacement["replaces_id"] == mark["id"]
    old = identification.get_mark(store, mark["id"])
    assert old["status"] == "replaced"
    # The freed code may not move to a different animal...
    with pytest.raises(ConflictError) as exc:
        identification.apply_mark(
            store,
            ACTOR,
            specimen_code="CLOWN-2",
            kind="external-tag",
            code="EXT-1",
        )
    assert exc.value.code == "mark_code_reissued"
    identification.mark_lost(
        store, ACTOR, replacement["id"], reason="found on substrate"
    )
    due = identification.identification_due(store)
    unmarked = {u["specimen_code"] for u in due["unmarked_individuals"]}
    assert unmarked == {"CLOWN-1", "CLOWN-2"}
    # ...but the same animal may be re-marked with its old code.
    remarked = identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="external-tag",
        code="EXT-1",
    )
    assert remarked["status"] == "active"
    with pytest.raises(ConflictError):
        identification.mark_lost(store, ACTOR, replacement["id"], reason="again")
    assert ops.domain_violations(store) == []


def test_report_counts() -> None:
    store = seeded()
    identification.apply_mark(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        kind="pit-tag",
        code="PIT-1",
        applied_on=day(-200),
    )
    report = identification.identification_report(store)
    assert report["individuals"] == 2
    assert report["marked_individuals"] == 1
    assert report["marked_percent"] == 50.0
    assert report["overdue_verifications"] == 1
    assert report["unmarked_individuals"] == 1


def test_cli_mark_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]

    def run(*argv: str) -> dict:
        assert main([*base, *argv]) == 0
        return json.loads(capsys.readouterr().out)

    run("init")
    run("exhibit", "create", "REEF", "--name", "Reef", "--visitor-capacity", "100")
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
    run(
        "species",
        "create",
        "CLOWN",
        "--common-name",
        "Clown",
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
        "semi-aggressive",
        "--adult-size-cm",
        "11",
        "--min-group-size",
        "1",
        "--bioload-kg",
        "0.05",
    )
    run("specimen", "create", "CLOWN-1", "--species", "CLOWN", "--tank", "REEF-1")
    mark = run(
        "health-check",
        "mark-apply",
        "--specimen",
        "CLOWN-1",
        "--kind",
        "pit-tag",
        "--code",
        "PIT-1",
    )
    verified = run(
        "health-check", "mark-verify", str(mark["id"]), "--read-code", "PIT-1"
    )
    assert verified["matched"] is True
    found = run("health-check", "mark-lookup", "PIT-1")
    assert found["specimen_code"] == "CLOWN-1"
    report = run("health-check", "mark-report")
    assert report["marked_percent"] == 100.0
