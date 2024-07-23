"""Water alert response: assignment, SLA deadlines, escalation."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, specimens, water
from reefly.errors import ConflictError
from reefly.store import Store

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded() -> Store:
    store = make_store()
    seed_tank(store)
    seed_species(store)
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="keeper")
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    return store


def critical_alert(store: Store) -> int:
    result = water.record_test(store, ACTOR, "REEF-1", tested_on=day(0), ammonia=0.5)
    alerts = [a for a in result["alerts"] if a["severity"] == "critical"]
    assert alerts
    return int(alerts[0]["id"])


def test_migration_57_columns_exist() -> None:
    store = make_store()
    assert store.schema_version() >= 57
    columns = {row["name"] for row in store.all("PRAGMA table_info(water_alerts)")}
    assert {"assigned_keeper_code", "escalation_level", "escalated_at"} <= columns


def test_sla_deadlines_decorate_alerts() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    listed = water.list_alerts(store, status="open", as_of=day(0))
    alert = next(a for a in listed if a["id"] == alert_id)
    assert alert["ack_due_on"] == day(0)  # critical: same day
    assert alert["resolve_due_on"] == day(2)
    assert alert["sla_breach"] is None
    later = water.list_alerts(store, status="open", as_of=day(3))
    alert = next(a for a in later if a["id"] == alert_id)
    assert alert["sla_breach"] == "acknowledge"
    assert alert["days_overdue"] == 3


def test_assignment_restricts_acknowledgement() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    assigned = water.assign_alert(store, ACTOR, alert_id, keeper_code="EVE")
    assert assigned["assigned_keeper_code"] == "EVE"
    with pytest.raises(ConflictError) as exc:
        water.acknowledge_alert(store, "ANA", alert_id)
    assert exc.value.code == "alert_assigned"
    acked = water.acknowledge_alert(store, "EVE", alert_id)
    assert acked["status"] == "acknowledged"
    # Reassignment of a live alert is audited and allowed.
    water.assign_alert(store, ACTOR, alert_id, keeper_code="ANA")
    water.resolve_alert(store, "ANA", alert_id, resolution="water change done")
    with pytest.raises(ConflictError):
        water.assign_alert(store, ACTOR, alert_id, keeper_code="EVE")


def test_manual_escalation_rules() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    one = water.escalate_alert(
        store, ACTOR, alert_id, reason="no response", escalated_on=day(1)
    )
    assert one["escalation_level"] == 1
    with pytest.raises(ConflictError) as exc:
        water.escalate_alert(
            store, ACTOR, alert_id, reason="again", escalated_on=day(1)
        )
    assert exc.value.code == "escalation_too_soon"
    water.escalate_alert(
        store, ACTOR, alert_id, reason="still bad", escalated_on=day(2)
    )
    # Level-2 critical alerts need a senior owner.
    with pytest.raises(ConflictError) as exc:
        water.assign_alert(store, ACTOR, alert_id, keeper_code="EVE")
    assert exc.value.code == "escalation_senior_required"
    water.assign_alert(store, ACTOR, alert_id, keeper_code="ANA")
    water.escalate_alert(
        store, ACTOR, alert_id, reason="duty manager paged", escalated_on=day(3)
    )
    with pytest.raises(ConflictError) as exc:
        water.escalate_alert(store, ACTOR, alert_id, reason="more", escalated_on=day(4))
    assert exc.value.code == "escalation_max"
    assert ops.domain_violations(store) == []


def test_escalated_critical_resolution_is_four_eyes() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    water.assign_alert(store, ACTOR, alert_id, keeper_code="ANA")
    water.acknowledge_alert(store, "ANA", alert_id)
    water.escalate_alert(
        store, ACTOR, alert_id, reason="not improving", escalated_on=day(1)
    )
    water.escalate_alert(store, ACTOR, alert_id, reason="worse", escalated_on=day(2))
    with pytest.raises(ConflictError) as exc:
        water.resolve_alert(store, "ANA", alert_id, resolution="fixed it")
    assert exc.value.code == "four_eyes_required"
    resolved = water.resolve_alert(store, "EVE", alert_id, resolution="verified fixed")
    assert resolved["status"] == "resolved"
    with pytest.raises(ConflictError):
        water.escalate_alert(store, ACTOR, alert_id, reason="late", escalated_on=day(3))


def test_escalate_overdue_sweep_and_due_list() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    # Not yet breached on the day itself.
    assert water.escalate_overdue(store, ACTOR, as_of=day(0)) == []
    due = water.due_alerts(store, as_of=day(0))
    assert alert_id in [a["id"] for a in due]  # ack due today
    swept = water.escalate_overdue(store, ACTOR, as_of=day(1))
    assert [a["id"] for a in swept] == [alert_id]
    assert swept[0]["escalation_level"] == 1
    assert swept[0]["sla_breach"] == "acknowledge"
    # A second sweep the same day does not raise it again.
    assert water.escalate_overdue(store, ACTOR, as_of=day(1)) == []
    swept = water.escalate_overdue(store, ACTOR, as_of=day(2))
    assert swept[0]["escalation_level"] == 2
    assert ops.domain_violations(store) == []


def test_retest_still_bad_past_deadline_auto_escalates() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    result = water.record_test(store, ACTOR, "REEF-1", tested_on=day(3), ammonia=0.6)
    assert result["alerts_created"] == 0  # deduplicated
    assert result["alerts_escalated"] == 1
    alert = next(a for a in water.list_alerts(store) if a["id"] == alert_id)
    assert alert["escalation_level"] == 1
    assert "retest" in alert["escalation_reason"]
    # Back in range auto-resolves as before.
    result = water.record_test(store, ACTOR, "REEF-1", tested_on=day(4), ammonia=0.0)
    assert result["alerts_auto_resolved"] >= 1


def test_alert_report_measures_sla() -> None:
    store = seeded()
    alert_id = critical_alert(store)
    water.assign_alert(store, ACTOR, alert_id, keeper_code="ANA")
    water.acknowledge_alert(store, "ANA", alert_id)
    water.resolve_alert(store, "ANA", alert_id, resolution="water change")
    # A second, unassigned warning alert left open.
    water.record_test(store, ACTOR, "REEF-1", tested_on=day(0), nitrate=50)
    report = water.alert_report(store, as_of=day(5))
    assert report["by_status"]["resolved"] >= 1
    assert report["live"] >= 1
    assert report["unassigned_live"] >= 1
    assert report["breached_live"] >= 1  # warning ack due day(2)
    assert report["ack_sla_percent"] == 100.0
    assert report["resolve_sla_percent"] == 100.0
    assert report["median_days_to_ack"] == 0.0
    assert report["live_by_tank"]["REEF-1"] >= 1


def test_cli_water_alert_response(capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import tempfile
    from pathlib import Path

    from reefly.cli import main

    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "r.db")
        store = Store(db)
        seed_tank(store)
        seed_species(store)
        keepers.create_keeper(
            store, ACTOR, code="ANA", name="Ana", role="senior-keeper"
        )
        specimens.create_specimen(
            store,
            ACTOR,
            code="CLOWNS-A",
            species_code="CLOWN",
            tank_code="REEF-1",
            quantity=4,
        )
        alert_id = critical_alert(store)
        store.close()
        rc = main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "water",
                "assign",
                str(alert_id),
                "--keeper",
                "ANA",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["assigned_keeper_code"] == "ANA"
        rc = main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "--json",
                "water",
                "alert-report",
                "--as-of",
                day(5),
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["breached_live"] >= 1
        rc = main(
            [
                "--db",
                db,
                "--actor",
                ACTOR,
                "water",
                "escalate-overdue",
                "--as-of",
                day(5),
            ]
        )
        assert rc == 0
        assert "ammonia" in capsys.readouterr().out
