"""CLI end-to-end: exit codes, JSON, actor requirement."""

from __future__ import annotations

import json

from reefly.cli import main


def run(db: str, *argv: str) -> int:
    return main(["--db", db, "--actor", "keeper-ana", *argv])


def test_cli_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    assert run(db, "init") == 0
    assert run(db, "health") == 0
    assert run(db, "exhibit", "create", "REEF", "--name", "Reef Gallery") == 0
    assert (
        run(
            db,
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Main Reef",
            "--volume-litres",
            "120000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "250",
        )
        == 0
    )
    capsys.readouterr()
    assert main(["--db", db, "--json", "tank", "show", "REEF-1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "REEF-1"
    assert payload["resident_count"] == 0


def test_cli_exit_codes(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    # Not found is a negative answer: exit 1.
    assert run(db, "tank", "show", "NOPE") == 1
    # Validation failure is unusable input: exit 2.
    assert run(db, "exhibit", "create", "x", "--name", "Bad") == 2
    # Mutations without an actor are refused.
    assert main(["--db", db, "exhibit", "create", "REEF", "--name", "R"]) == 2
    err = capsys.readouterr().err
    assert "actor_required" in err


def test_cli_species_and_audit(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
    assert run(db, "exhibit", "create", "REEF", "--name", "Reef") == 0
    assert run(db, "exhibit", "list") == 0
    assert run(db, "exhibit", "show", "REEF") == 0
    assert run(db, "exhibit", "status", "REEF", "maintenance") == 0
    assert run(db, "exhibit", "status", "REEF", "open") == 0
    species_args = [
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
        "semi-aggressive",
        "--adult-size-cm",
        "11",
    ]
    assert run(db, *species_args) == 0
    lion = [a if a != "CLOWN" else "LION" for a in species_args]
    lion[lion.index("Clownfish")] = "Lionfish"
    lion[lion.index("Amphiprion ocellaris")] = "Pterois volitans"
    assert run(db, *lion) == 0
    assert run(db, "species", "list", "--salinity-class", "marine") == 0
    assert run(db, "species", "show", "CLOWN") == 0
    assert (
        run(db, "species", "incompatible", "CLOWN", "LION", "--reason", "predation")
        == 0
    )
    assert run(db, "species", "compatible", "CLOWN", "LION") == 0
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
            "1000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "10",
        )
        == 0
    )
    assert run(db, "tank", "list", "--exhibit", "REEF") == 0
    assert run(db, "tank", "status", "REEF-1", "maintenance") == 0
    capsys.readouterr()
    assert main(["--db", db, "--json", "audit", "--entity", "tank"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows and rows[0]["entity"] == "tank"


def test_cli_water_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "reefly.db")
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
            "1000",
            "--salinity-class",
            "marine",
            "--temp-min-c",
            "23",
            "--temp-max-c",
            "27",
            "--bioload-capacity-kg",
            "10",
        )
        == 0
    )
    assert (
        run(
            db,
            "water",
            "record",
            "REEF-1",
            "--ammonia",
            "0.2",
            "--ph",
            "8.1",
        )
        == 0
    )
    assert run(db, "water", "list", "REEF-1") == 0
    assert run(db, "water", "alerts", "--status", "open") == 0
    assert run(db, "water", "ack", "1") == 0
    assert (
        run(
            db,
            "water",
            "resolve",
            "1",
            "--resolution",
            "water change",
        )
        == 0
    )
    assert run(db, "water", "trend", "REEF-1", "ammonia") == 0
    assert run(db, "water", "due") == 0
    assert (
        run(
            db,
            "specimen",
            "list",
            "--tank",
            "REEF-1",
        )
        == 0
    )
    assert run(db, "quarantine", "list") == 0
