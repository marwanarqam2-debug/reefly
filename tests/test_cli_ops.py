"""CLI end-to-end for feeding, health and equipment commands."""

from __future__ import annotations

import json

from reefly.cli import main


def run(db, *argv):
    return main(["--db", str(db), "--actor", "keeper-ana", *argv])


def seed(db):
    assert run(db, "exhibit", "create", "REEF", "--name", "Reef") == 0
    assert (
        run(
            db,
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
    assert (
        run(
            db,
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
        )
        == 0
    )
    assert (
        run(
            db,
            "specimen",
            "create",
            "CLOWN-1",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
            "--quantity",
            "4",
        )
        == 0
    )


def test_feeding_cli(tmp_path, capsys):
    db = tmp_path / "r.db"
    seed(db)
    assert (
        run(
            db,
            "feed",
            "create",
            "PELLET",
            "--name",
            "Pellet",
            "--kind",
            "pellet",
            "--stock-grams",
            "1000",
            "--reorder-grams",
            "100",
        )
        == 0
    )
    assert run(db, "feed", "list") == 0
    assert run(db, "feed", "restock", "PELLET", "--grams", "500") == 0
    assert run(db, "feed", "stock-report") == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                str(db),
                "--actor",
                "keeper-ana",
                "--json",
                "feeding",
                "plan",
                "--tank",
                "REEF-1",
                "--feed",
                "PELLET",
                "--ration-grams",
                "25",
            ]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert run(db, "feeding", "plans", "--tank", "REEF-1") == 0
    assert run(db, "feeding", "due") == 0
    assert run(db, "feeding", "record", str(plan["id"])) == 0
    assert run(db, "feeding", "history", "--tank", "REEF-1") == 0
    assert run(db, "feeding", "suggest", "REEF-1") == 0
    assert (
        run(
            db,
            "feeding",
            "status",
            str(plan["id"]),
            "paused",
            "--reason",
            "fasting",
        )
        == 0
    )


def test_health_cli(tmp_path, capsys):
    db = tmp_path / "r.db"
    seed(db)
    assert (
        run(
            db,
            "medication",
            "create",
            "PRAZI",
            "--name",
            "Praziquantel",
            "--stock",
            "1000",
            "--withdrawal-days",
            "7",
        )
        == 0
    )
    assert run(db, "medication", "list") == 0
    assert run(db, "medication", "restock", "PRAZI", "--amount", "100") == 0
    assert (
        run(
            db,
            "health-check",
            "record",
            "CLOWN-1",
            "--condition",
            "fair",
            "--weight-kg",
            "0.4",
            "--findings",
            "mild fin wear",
        )
        == 0
    )
    assert run(db, "health-check", "list", "CLOWN-1") == 0
    assert run(db, "health-check", "due") == 0
    assert run(db, "health-check", "summary", "CLOWN-1") == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                str(db),
                "--actor",
                "keeper-ana",
                "--json",
                "health-check",
                "prescribe",
                "--specimen",
                "CLOWN-1",
                "--medication",
                "PRAZI",
                "--dose-basis",
                "flat",
                "--dose-rate",
                "5",
                "--total-doses",
                "2",
                "--diagnosis",
                "flukes",
            ]
        )
        == 0
    )
    course = json.loads(capsys.readouterr().out)
    assert run(db, "health-check", "courses", "--status", "active") == 0
    assert run(db, "health-check", "doses-due") == 0
    assert run(db, "health-check", "administer", str(course["id"])) == 0
    assert (
        run(
            db,
            "health-check",
            "stop",
            str(course["id"]),
            "--reason",
            "recovered early",
        )
        == 0
    )


def test_equipment_cli(tmp_path, capsys):
    db = tmp_path / "r.db"
    seed(db)
    assert (
        run(
            db,
            "equipment",
            "create",
            "PUMP-1",
            "--name",
            "Pump",
            "--kind",
            "pump",
            "--tank",
            "REEF-1",
            "--purchase-cost",
            "1200.00",
        )
        == 0
    )
    assert run(db, "equipment", "list", "--tank", "REEF-1") == 0
    assert run(db, "equipment", "show", "PUMP-1") == 0
    assert (
        run(
            db,
            "equipment",
            "reading",
            "PUMP-1",
            "--kind",
            "flow-lpm",
            "--value",
            "100",
            "--expected-min",
            "500",
        )
        == 0
    )
    assert run(db, "equipment", "readings", "PUMP-1") == 0
    assert run(db, "equipment", "due") == 0
    assert run(db, "equipment", "risk") == 0
    assert (
        run(
            db,
            "equipment",
            "maintain",
            "PUMP-1",
            "--kind",
            "cleaning",
            "--cost",
            "25.00",
        )
        == 0
    )
    assert run(db, "equipment", "history", "PUMP-1") == 0
    assert (
        run(
            db,
            "equipment",
            "status",
            "PUMP-1",
            "maintenance",
            "--reason",
            "scheduled",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "PUMP-1" in out
