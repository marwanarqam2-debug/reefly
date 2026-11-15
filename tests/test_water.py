"""Water tests: thresholds, species alerts, lifecycle, trends, due list."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import specimens, water
from reefly.errors import ConflictError, ValidationError


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
    )
    return store


def test_healthy_test_creates_no_alerts() -> None:
    store = seeded()
    row = water.record_test(
        store,
        ACTOR,
        "REEF-1",
        temperature=25,
        ph=8.1,
        ammonia=0,
        nitrite=0,
        nitrate=5,
        salinity=34,
        alkalinity=9,
        calcium=420,
        dissolved_oxygen=7,
    )
    assert row["alerts_created"] == 0
    assert water.list_alerts(store, status="open") == []


def test_generic_and_species_alerts() -> None:
    store = seeded()
    row = water.record_test(
        store,
        ACTOR,
        "REEF-1",
        ammonia=0.2,
        temperature=29,
        ph=7.5,
    )
    assert row["alerts_created"] == 3
    alerts = water.list_alerts(store, status="open")
    by_param = {a["parameter"]: a for a in alerts}
    assert by_param["ammonia"]["severity"] == "critical"
    assert by_param["temperature"]["species_code"] == "CLOWN"
    assert by_param["ph"]["species_code"] == "CLOWN"


def test_alert_dedupe_and_auto_resolve() -> None:
    store = seeded()
    water.record_test(store, ACTOR, "REEF-1", ammonia=0.05)
    again = water.record_test(store, ACTOR, "REEF-1", ammonia=0.06)
    assert again["alerts_created"] == 0  # same open alert, not duplicated
    assert len(water.list_alerts(store, status="open")) == 1
    fixed = water.record_test(store, ACTOR, "REEF-1", ammonia=0.0)
    assert fixed["alerts_auto_resolved"] == 1
    assert water.list_alerts(store, status="open") == []
    resolved = water.list_alerts(store, status="resolved")
    assert resolved[0]["resolved_by"] == "auto"


def test_ack_and_manual_resolve() -> None:
    store = seeded()
    water.record_test(store, ACTOR, "REEF-1", nitrite=0.1)
    alert = water.list_alerts(store, status="open")[0]
    acked = water.acknowledge_alert(store, ACTOR, int(alert["id"]))
    assert acked["status"] == "acknowledged"
    with pytest.raises(ValidationError):
        water.resolve_alert(store, ACTOR, int(alert["id"]), resolution="")
    done = water.resolve_alert(
        store, ACTOR, int(alert["id"]), resolution="20% water change"
    )
    assert done["status"] == "resolved"
    with pytest.raises(ConflictError):
        water.resolve_alert(store, ACTOR, int(alert["id"]), resolution="again")


def test_empty_and_impossible_readings_refused() -> None:
    store = seeded()
    with pytest.raises(ValidationError):
        water.record_test(store, ACTOR, "REEF-1")
    with pytest.raises(ValidationError):
        water.record_test(store, ACTOR, "REEF-1", ph=15)


def test_trend_and_due() -> None:
    store = seeded()
    seed_tank(store, code="QT-1", name="Quarantine", status="quarantine")
    for day, nitrate in (("2023-01-01", 5), ("2023-01-08", 9), ("2023-01-15", 7)):
        water.record_test(store, ACTOR, "REEF-1", tested_on=day, nitrate=nitrate)
    trend = water.trend(store, "REEF-1", "nitrate", days=3650)
    assert trend["readings"] == 3
    assert trend["min"] == 5
    assert trend["max"] == 9
    assert trend["change"] == 2
    due = {d["tank_code"]: d for d in water.due_tests(store, on="2023-01-20")}
    assert "QT-1" in due  # never tested, daily interval
    assert due["QT-1"]["last_tested_on"] is None
    assert "REEF-1" not in due  # tested 5 days ago, weekly interval
    due_later = {d["tank_code"] for d in water.due_tests(store, on="2023-01-23")}
    assert "REEF-1" in due_later


def test_marine_bands_and_low_oxygen() -> None:
    store = seeded()
    row = water.record_test(
        store,
        ACTOR,
        "REEF-1",
        alkalinity=5.5,
        calcium=500,
        dissolved_oxygen=3.0,
        nitrate=60,
    )
    alerts = {a["parameter"]: a for a in water.list_alerts(store)}
    assert alerts["alkalinity"]["severity"] == "critical"
    assert alerts["calcium"]["severity"] == "warning"
    assert alerts["dissolved_oxygen"]["severity"] == "critical"
    assert alerts["nitrate"]["severity"] == "warning"
    assert row["alerts_created"] == 4
    critical = water.list_alerts(store, severity="critical")
    assert {a["parameter"] for a in critical} == {
        "alkalinity",
        "dissolved_oxygen",
    }
    assert len(water.list_tests(store, "REEF-1")) == 1


def test_fresh_tank_skips_marine_bands() -> None:
    store = make_store()
    seed_tank(store, code="FRESH-1", name="Amazon", salinity_class="fresh")
    row = water.record_test(store, ACTOR, "FRESH-1", alkalinity=3, calcium=100)
    assert row["alerts_created"] == 0
