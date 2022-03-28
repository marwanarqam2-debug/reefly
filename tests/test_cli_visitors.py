"""CLI end-to-end for visitor commands."""

from __future__ import annotations

import json

from reefly.cli import main


def run(db, *argv):  # type: ignore[no-untyped-def]
    return main(["--db", str(db), "--actor", "keeper-ana", *argv])


def test_visitor_cli_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "reefly.db"
    assert (
        run(
            db,
            "exhibit",
            "create",
            "REEF",
            "--name",
            "Reef",
            "--visitor-capacity",
            "400",
        )
        == 0
    )
    assert (
        run(
            db,
            "ticket-type",
            "create",
            "ADULT",
            "--name",
            "Adult",
            "--category",
            "adult",
            "--price",
            "25.00",
            "--valid-days",
            "7",
        )
        == 0
    )
    assert run(db, "ticket-type", "list") == 0
    assert run(db, "ticket-type", "show", "ADULT") == 0
    assert run(db, "ticket-type", "price", "ADULT", "--price", "26.00") == 0
    assert (
        run(
            db,
            "membership-plan",
            "create",
            "FAMILY",
            "--name",
            "Family",
            "--price",
            "180.00",
            "--max-household",
            "5",
            "--guest-passes",
            "4",
            "--ticket-discount-percent",
            "20",
        )
        == 0
    )
    assert run(db, "membership-plan", "list") == 0
    assert run(db, "membership-plan", "show", "FAMILY") == 0
    assert (
        run(
            db,
            "member",
            "join",
            "MEM-1",
            "--plan",
            "FAMILY",
            "--name",
            "Ana",
            "--email",
            "ana@example.org",
            "--household-size",
            "3",
            "--joined-on",
            "2026-01-01",
        )
        == 0
    )
    assert run(db, "member", "list", "--status", "active") == 0
    assert run(db, "member", "show", "MEM-1") == 0
    assert (
        run(
            db,
            "member",
            "admit",
            "MEM-1",
            "--party-size",
            "4",
            "--on",
            "2026-06-01",
            "--exhibit",
            "REEF",
        )
        == 0
    )
    assert (
        run(
            db,
            "ticket",
            "sell",
            "--type",
            "ADULT",
            "--quantity",
            "2",
            "--sold-on",
            "2026-06-01",
            "--member",
            "MEM-1",
        )
        == 0
    )
    assert run(db, "ticket", "list", "--member", "MEM-1") == 0
    assert run(db, "ticket", "show", "1") == 0
    assert (
        run(db, "ticket", "admit", "1", "--party-size", "2", "--on", "2026-06-02") == 0
    )
    assert (
        run(
            db,
            "ticket",
            "sell",
            "--type",
            "ADULT",
            "--sold-on",
            "2026-06-01",
            "--valid-from",
            "2026-07-01",
        )
        == 0
    )
    assert (
        run(
            db,
            "ticket",
            "refund",
            "2",
            "--on",
            "2026-06-02",
            "--reason",
            "changed plans",
        )
        == 0
    )
    assert (
        run(
            db,
            "group",
            "create",
            "SCHOOL-1",
            "--organisation",
            "School",
            "--visit-on",
            "2026-07-15",
            "--adults",
            "4",
            "--children",
            "26",
            "--adult-price",
            "15.00",
            "--child-price",
            "8.00",
        )
        == 0
    )
    assert run(db, "group", "list") == 0
    assert run(db, "group", "show", "SCHOOL-1") == 0
    assert run(db, "group", "deposit", "SCHOOL-1", "--amount", "100.00") == 0
    assert run(db, "group", "status", "SCHOOL-1", "confirmed") == 0
    assert (
        run(
            db,
            "group",
            "status",
            "SCHOOL-1",
            "checked-in",
            "--on",
            "2026-07-15",
            "--actual-party-size",
            "28",
        )
        == 0
    )
    assert (
        run(db, "group", "status", "SCHOOL-1", "completed", "--on", "2026-07-15") == 0
    )
    assert run(db, "visitor", "summary", "--on", "2026-06-01") == 0
    assert run(db, "visitor", "admissions", "--on", "2026-06-01") == 0
    assert (
        run(
            db,
            "visitor",
            "comp",
            "--party-size",
            "2",
            "--on",
            "2026-06-01",
            "--reason",
            "press",
        )
        == 0
    )
    assert (
        run(db, "visitor", "revenue", "--from", "2026-01-01", "--to", "2026-12-31") == 0
    )
    assert run(db, "visitor", "payments", "--kind", "ticket") == 0
    assert run(db, "member", "renew", "MEM-1", "--renewed-on", "2026-06-01") == 0
    assert run(db, "member", "lapse-expired", "--on", "2026-06-01") == 0
    assert (
        run(db, "member", "status", "MEM-1", "suspended", "--reason", "chargeback") == 0
    )
    assert run(db, "member", "status", "MEM-1", "active") == 0
    assert run(db, "ticket-type", "status", "ADULT", "retired") == 0
    assert run(db, "membership-plan", "status", "FAMILY", "retired") == 0
    out = capsys.readouterr().out
    assert "SCHOOL-1" in out and "MEM-1" in out


def test_visitor_cli_json_and_errors(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = tmp_path / "reefly.db"
    assert (
        main(
            [
                "--db",
                str(db),
                "--actor",
                "ana",
                "--json",
                "visitor",
                "summary",
                "--on",
                "2026-06-01",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["admitted"] == 0
    assert run(db, "member", "show", "NOPE") == 1
    assert run(db, "ticket", "sell", "--type", "NOPE") == 1
    capsys.readouterr()
