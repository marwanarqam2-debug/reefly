"""Operations digest: daily snapshot, status rules, range roll-up."""

from __future__ import annotations

import json

from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import (
    compliance,
    digest,
    equipment,
    events,
    feeding,
    giving,
    keepers,
    retail,
    specimens,
    visitors,
    water,
)
from reefly.cli import main
from reefly.store import Store

DAY = "2026-07-10"


def seed_cross_domain(store: Store) -> None:
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on="2026-07-08",
    )
    # Quarantine intake whose observation period has elapsed by DAY.
    seed_tank(store, "QT-1", status="quarantine", name="Quarantine")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-2",
        species_code="CLOWN",
        tank_code="QT-1",
        quantity=2,
        acquired_on="2026-06-20",
        quarantine_days=14,
    )
    feeding.create_feed(
        store, ACTOR, code="PELLET", name="Pellet", kind="pellet", stock_grams=5000
    )
    feeding.create_plan(
        store,
        ACTOR,
        tank_code="REEF-1",
        feed_code="PELLET",
        ration_grams=100,
        starts_on="2026-07-09",
    )
    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Return pump",
        kind="pump",
        tank_code="REEF-1",
        installed_on="2026-06-01",
        maintenance_interval_days=30,
        critical=True,
    )
    keepers.create_task(
        store, ACTOR, title="Scrub glass", due_on="2026-07-08", tank_code="REEF-1"
    )
    keepers.create_task(store, ACTOR, title="Feed anemones", due_on=DAY)
    events.create_event(
        store,
        ACTOR,
        code="FEED-1",
        title="Reef feeding",
        kind="feeding-show",
        event_date=DAY,
        start_time="11:00",
        exhibit_code="REEF",
        price="5.00",
    )
    visitors.create_ticket_type(
        store, ACTOR, code="ADULT", name="Adult", category="adult", price="25.00"
    )
    visitors.sell_tickets(
        store, ACTOR, ticket_type_code="ADULT", quantity=3, sold_on=DAY
    )
    visitors.create_plan(store, ACTOR, code="FAMILY", name="Family", price="120.00")
    visitors.join_member(
        store, ACTOR, code="MEM-1", plan_code="FAMILY", name="Pat", joined_on=DAY
    )
    retail.create_product(
        store,
        ACTOR,
        sku="PLUSH",
        name="Plush",
        price="20.00",
        cost="8.00",
        stock=3,
        reorder_level=2,
    )
    retail.create_sale(store, ACTOR, lines=[("PLUSH", 2)], sold_on=DAY)
    compliance.create_permit(
        store,
        ACTOR,
        code="ZOO-1",
        name="Zoo licence",
        kind="animal-collection",
        authority="City Council",
        reference_number="CC-1",
        issued_on="2026-01-01",
        expires_on="2026-08-01",
    )
    inspection = compliance.schedule_inspection(
        store,
        ACTOR,
        kind="internal",
        inspector_name="Ana",
        scheduled_on="2026-07-01",
    )
    compliance.start_inspection(store, ACTOR, inspection["id"])
    compliance.add_finding(
        store,
        ACTOR,
        inspection["id"],
        severity="major",
        area="life-support",
        description="Backup pump untested",
        raised_on="2026-07-01",
        due_on="2026-07-05",
    )
    giving.create_donor(store, ACTOR, code="PAT", name="Pat Patron")
    giving.record_donation(
        store, ACTOR, amount="50.00", donor_code="PAT", donated_on=DAY
    )


def test_empty_digest_is_ok() -> None:
    result = digest.daily_digest(make_store(), on=DAY)
    assert result["status"] == "ok"
    assert result["critical_reasons"] == []
    assert result["attention_reasons"] == []
    assert result["sections"]["water_alerts"]["count"] == 0
    assert "OK" in digest.render_daily(result)


def test_daily_digest_cross_domain_counts() -> None:
    store = make_store()
    seed_cross_domain(store)
    result = digest.daily_digest(store, on=DAY)
    sections = result["sections"]
    assert result["status"] == "attention"
    assert sections["feeding_due"]["count"] == 1
    assert sections["health_checks_due"]["count"] == 2  # never checked
    assert sections["quarantine_releases_due"]["count"] == 1
    assert sections["equipment_maintenance_due"]["count"] == 1
    assert sections["tasks_overdue"]["count"] == 1
    assert sections["tasks_due_today"]["count"] == 1
    assert sections["events_today"]["count"] == 1
    assert sections["visitors"]["tickets_sold"] == 3
    assert sections["visitors"]["memberships_sold"] == 1
    # Tickets 75 + membership 120 + retail 40 + donation 50.
    assert sections["visitors"]["revenue_cents"] == 28500
    assert sections["retail"]["units_sold"] == 2
    assert sections["retail"]["revenue_cents"] == 4000
    assert sections["retail"]["low_stock_count"] == 1
    assert sections["compliance"]["permits_expiring"]["count"] == 1
    assert sections["compliance"]["findings_overdue"]["count"] == 1
    text = digest.render_daily(result)
    assert "ATTENTION" in text
    assert "feeding_due: 1" in text


def test_critical_status_from_water_alert_and_equipment() -> None:
    store = make_store()
    seed_tank(store)
    seed_species(store)
    water.record_test(store, ACTOR, "REEF-1", tested_on=DAY, ammonia=0.5)
    result = digest.daily_digest(store, on=DAY)
    assert result["status"] == "critical"
    assert result["sections"]["water_alerts"]["critical"] == 1
    assert any("critical water" in r for r in result["critical_reasons"])
    alert = result["sections"]["water_alerts"]["items"][0]
    water.resolve_alert(store, ACTOR, alert["id"], resolution="water change")
    assert digest.daily_digest(store, on=DAY)["status"] != "critical"

    equipment.create_equipment(
        store,
        ACTOR,
        code="PUMP-1",
        name="Return pump",
        kind="pump",
        tank_code="REEF-1",
        critical=True,
    )
    equipment.set_status(store, ACTOR, "PUMP-1", "down", reason="motor failed")
    result = digest.daily_digest(store, on=DAY)
    assert result["status"] == "critical"
    assert result["sections"]["equipment_down"]["critical"] == 1


def test_warning_alert_is_attention_not_critical() -> None:
    store = make_store()
    seed_tank(store)
    water.record_test(store, ACTOR, "REEF-1", tested_on=DAY, ammonia=0.05)
    result = digest.daily_digest(store, on=DAY)
    assert result["sections"]["water_alerts"]["warning"] == 1
    assert result["status"] == "attention"


def test_range_digest_roll_up() -> None:
    store = make_store()
    seed_cross_domain(store)
    # Complete the overdue task inside the window.
    task = keepers.list_tasks(store, overdue_as_of=DAY)[0]
    keepers.set_task_status(store, ACTOR, task["id"], "done", completed_on=DAY)
    result = digest.range_digest(store, end=DAY, days=7)
    assert result["from"] == "2026-07-04"
    assert result["to"] == DAY
    assert result["revenue_by_kind_cents"]["tickets"] == 7500
    assert result["revenue_by_kind_cents"]["memberships"] == 12000
    assert result["revenue_by_kind_cents"]["retail"] == 4000
    assert result["revenue_by_kind_cents"]["donations"] == 5000
    assert result["net_revenue_cents"] == 28500
    assert result["tickets_sold"] == 3
    assert result["memberships_sold"] == 1
    assert result["events_held"] == 1
    assert result["retail_units_sold"] == 2
    assert result["donations_received"] == 1
    assert result["new_specimens"] == 4  # CLOWN-1 only; CLOWN-2 is older
    assert result["quarantine_intakes"] == 0
    assert result["findings_opened"] == 0  # raised 2026-07-01, before window
    assert result["findings_corrected"] == 0
    assert result["tasks_completed"] == 1
    assert result["tasks_overdue_at_end"] == 0
    text = digest.render_range(result)
    assert "2026-07-04..2026-07-10" in text
    assert "tickets: $75.00" in text


def test_digest_cli(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    db = str(tmp_path / "r.db")
    assert main(["--db", db, "--actor", ACTOR, "digest", "today"]) == 0
    out = capsys.readouterr().out
    assert "Reefly digest" in out
    assert main(["--db", db, "--actor", ACTOR, "digest", "--date", DAY]) == 0
    capsys.readouterr()
    assert (
        main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "digest",
                "today",
                "--date",
                DAY,
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["date"] == DAY
    assert payload["status"] == "ok"
    assert main(["--db", db, "digest", "week", "--days", "7", "--to", DAY]) == 0
    capsys.readouterr()
    assert main(["--db", db, "--json", "digest", "week", "--to", DAY]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["days"] == 7
