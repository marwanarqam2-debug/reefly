"""CLI end-to-end for feeding, health and equipment commands."""

from __future__ import annotations

import json

from reefly.cli import main


def run(db, *argv):
    return main(["--db", str(db), "--actor", "keeper-ana", *argv])


def run_json(db, capsys, *argv):
    """Run with --json and return the parsed payload, asserting exit 0."""
    capsys.readouterr()
    assert main(["--db", str(db), "--actor", "keeper-ana", "--json", *argv]) == 0
    return json.loads(capsys.readouterr().out)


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
    feeds = run_json(db, capsys, "feed", "list")
    assert [f["code"] for f in feeds] == ["PELLET"]
    assert feeds[0]["stock_grams"] == 1000
    assert run(db, "feed", "restock", "PELLET", "--grams", "500") == 0
    report = run_json(db, capsys, "feed", "stock-report")
    pellet = next(r for r in report["items"] if r["code"] == "PELLET")
    assert pellet["stock_grams"] == 1500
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
    plans = run_json(db, capsys, "feeding", "plans", "--tank", "REEF-1")
    assert [p["id"] for p in plans] == [plan["id"]]
    assert plans[0]["ration_grams"] == 25
    due = run_json(db, capsys, "feeding", "due")
    assert plan["id"] in [d.get("plan_id", d.get("id")) for d in due]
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
    meds = run_json(db, capsys, "medication", "list")
    assert [m["code"] for m in meds] == ["PRAZI"]
    assert run(db, "medication", "restock", "PRAZI", "--amount", "100") == 0
    meds = run_json(db, capsys, "medication", "list")
    assert meds[0]["stock_amount"] == 1100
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
    checks = run_json(db, capsys, "health-check", "list", "CLOWN-1")
    assert len(checks) == 1
    assert checks[0]["condition"] == "fair"
    assert checks[0]["weight_kg"] == 0.4
    assert run(db, "health-check", "due") == 0
    summary = run_json(db, capsys, "health-check", "summary", "CLOWN-1")
    assert summary["specimen_code"] == "CLOWN-1"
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
    courses = run_json(db, capsys, "health-check", "courses", "--status", "active")
    assert [c["id"] for c in courses] == [course["id"]]
    assert courses[0]["diagnosis"] == "flukes"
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
    units = run_json(db, capsys, "equipment", "list", "--tank", "REEF-1")
    assert [u["code"] for u in units] == ["PUMP-1"]
    shown = run_json(db, capsys, "equipment", "show", "PUMP-1")
    assert shown["code"] == "PUMP-1"
    assert shown["kind"] == "pump"
    assert shown["purchase_cost_cents"] == 120000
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
    readings = run_json(db, capsys, "equipment", "readings", "PUMP-1")
    assert len(readings) == 1
    assert readings[0]["kind"] == "flow-lpm"
    assert readings[0]["value"] == 100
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
