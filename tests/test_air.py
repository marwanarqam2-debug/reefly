"""Air and ventilation: zones, units, readings, alerts and audits."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_tank

from reefly import air
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seed_zone(store, code="REEF-AIR", **overrides):
    seed_tank(store)
    kwargs = {
        "code": code,
        "name": "Reef Gallery Air",
        "exhibit_code": "REEF",
        "volume_m3": 2000,
        "ach_target": 6,
    }
    kwargs.update(overrides)
    return air.create_zone(store, ACTOR, **kwargs)


def test_dew_point_and_absolute_humidity():
    assert air.dew_point_c(25, 100) == pytest.approx(25, abs=0.1)
    assert air.dew_point_c(25, 50) == pytest.approx(13.86, abs=0.2)
    assert air.absolute_humidity_g_m3(25, 50) == pytest.approx(11.5, abs=0.5)
    with pytest.raises(ValidationError):
        air.dew_point_c(25, 0)


def test_condensation_risk_bands():
    assert air.condensation_risk(24, 23) == "high"
    assert air.condensation_risk(21.5, 23) == "watch"
    assert air.condensation_risk(18, 23) == "none"


def test_airflow_math():
    assert air.required_airflow_m3h(2000, 6) == 12000
    assert air.delivered_ach(9000, 2000) == 4.5
    assert air.delivered_ach(9000, 0) == 0.0


def test_filter_state_bands():
    assert air.filter_state("2023-01-01", 90, "2023-02-01")["state"] == "ok"
    assert air.filter_state("2023-01-01", 90, "2023-03-25")["state"] == "due-soon"
    overdue = air.filter_state("2023-01-01", 90, "2023-05-01")
    assert overdue["state"] == "overdue"
    assert overdue["due_on"] == "2023-04-01"


def test_create_zone_defaults_and_duplicate():
    store = make_store()
    zone = seed_zone(store)
    assert zone["co2_max_ppm"] == 1000
    assert zone["open_alerts"] == 0
    with pytest.raises(ConflictError):
        seed_zone(store)
    with pytest.raises(NotFoundError):
        air.get_zone(store, "NOPE")


def test_create_zone_rejects_bad_bands():
    store = make_store()
    seed_tank(store)
    with pytest.raises(ValidationError):
        air.create_zone(store, ACTOR, code="Z1", name="z", temp_min_c=26, temp_max_c=20)
    with pytest.raises(ValidationError):
        air.create_zone(store, ACTOR, code="Z2", name="z", kind="sauna")
    with pytest.raises(NotFoundError):
        air.create_zone(store, ACTOR, code="Z3", name="z", exhibit_code="NOPE")


def test_unit_requires_airflow_for_ahu():
    store = make_store()
    seed_zone(store)
    with pytest.raises(ValidationError):
        air.create_unit(store, ACTOR, code="AHU-1", zone_code="REEF-AIR", name="AHU")
    unit = air.create_unit(
        store,
        ACTOR,
        code="AHU-1",
        zone_code="REEF-AIR",
        name="AHU",
        airflow_m3h=12000,
        installed_on="2023-01-01",
    )
    assert unit["filter"]["due_on"] == "2023-04-01"
    dehum = air.create_unit(
        store,
        ACTOR,
        code="DH-1",
        zone_code="REEF-AIR",
        name="Dehumidifier",
        kind="dehumidifier",
        capacity_kw=12,
    )
    assert dehum["airflow_m3h"] == 0


def test_unit_status_machine():
    store = make_store()
    seed_zone(store)
    air.create_unit(
        store, ACTOR, code="AHU-1", zone_code="REEF-AIR", name="AHU", airflow_m3h=12000
    )
    with pytest.raises(ConflictError):
        air.set_unit_status(store, ACTOR, "AHU-1", "active")
    with pytest.raises(ValidationError):
        air.set_unit_status(store, ACTOR, "AHU-1", "retired")
    air.set_unit_status(store, ACTOR, "AHU-1", "failed", reason="fan bearing")
    retired = air.set_unit_status(store, ACTOR, "AHU-1", "retired", reason="replaced")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        air.set_unit_status(store, ACTOR, "AHU-1", "active")
    with pytest.raises(ConflictError):
        air.change_filter(store, ACTOR, "AHU-1")


def test_reading_in_band_no_alerts_and_dew_point_frozen():
    store = make_store()
    seed_zone(store)
    row = air.record_reading(
        store,
        ACTOR,
        "REEF-AIR",
        temperature_c=22,
        rh_pct=50,
        co2_ppm=700,
        read_on="2023-06-01",
    )
    assert row["alerts"] == []
    assert row["dew_point_c"] == pytest.approx(11.1, abs=0.3)
    assert row["absolute_humidity_g_m3"] > 0


def test_reading_alerts_for_each_parameter():
    store = make_store()
    seed_zone(store)
    row = air.record_reading(
        store,
        ACTOR,
        "REEF-AIR",
        temperature_c=29,
        rh_pct=80,
        co2_ppm=1600,
        ammonia_ppm=40,
        read_on="2023-06-01",
    )
    params = {a["parameter"]: a for a in row["alerts"]}
    assert params["temperature"]["severity"] == "critical"
    assert params["humidity"]["severity"] == "critical"
    assert params["co2"]["severity"] == "critical"
    assert params["ammonia"]["severity"] == "critical"
    # Dew point at 29C/80% is ~25C, above the 23C coldest tank water.
    assert params["condensation"]["severity"] == "critical"


def test_reading_warning_severities():
    store = make_store()
    seed_zone(store)
    row = air.record_reading(
        store,
        ACTOR,
        "REEF-AIR",
        temperature_c=27,
        rh_pct=70,
        co2_ppm=1100,
        read_on="2023-06-01",
    )
    severities = {a["parameter"]: a["severity"] for a in row["alerts"]}
    assert severities["temperature"] == "warning"
    assert severities["humidity"] == "warning"
    assert severities["co2"] == "warning"


def test_reading_validation():
    store = make_store()
    seed_zone(store)
    with pytest.raises(ValidationError):
        air.record_reading(store, ACTOR, "REEF-AIR", read_on="2023-06-01")
    with pytest.raises(ValidationError):
        air.record_reading(store, ACTOR, "REEF-AIR", rh_pct=140)
    air.record_reading(store, ACTOR, "REEF-AIR", temperature_c=22, read_on="2023-06-01")
    with pytest.raises(ConflictError):
        air.record_reading(
            store, ACTOR, "REEF-AIR", temperature_c=23, read_on="2023-06-01"
        )


def test_alert_ack_and_resolve():
    store = make_store()
    seed_zone(store)
    row = air.record_reading(
        store, ACTOR, "REEF-AIR", co2_ppm=2000, read_on="2023-06-01"
    )
    alert_id = row["alerts"][0]["id"]
    with pytest.raises(ConflictError):
        air.set_zone_status(store, ACTOR, "REEF-AIR", "closed")
    acked = air.acknowledge_alert(store, ACTOR, alert_id)
    assert acked["status"] == "acknowledged"
    with pytest.raises(ConflictError):
        air.acknowledge_alert(store, ACTOR, alert_id)
    resolved = air.resolve_alert(store, ACTOR, alert_id, resolution="damper reopened")
    assert resolved["resolution"] == "damper reopened"
    with pytest.raises(ConflictError):
        air.resolve_alert(store, ACTOR, alert_id, resolution="again")
    with pytest.raises(NotFoundError):
        air.acknowledge_alert(store, ACTOR, 9999)
    closed = air.set_zone_status(store, ACTOR, "REEF-AIR", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(ConflictError):
        air.record_reading(
            store, ACTOR, "REEF-AIR", temperature_c=22, read_on="2023-06-02"
        )


def test_zone_audit_under_ventilated_and_condensation():
    store = make_store()
    seed_zone(store)
    air.create_unit(
        store,
        ACTOR,
        code="AHU-1",
        zone_code="REEF-AIR",
        name="AHU",
        airflow_m3h=6000,
        installed_on="2023-01-01",
        filter_interval_days=30,
    )
    air.record_reading(
        store, ACTOR, "REEF-AIR", temperature_c=26, rh_pct=75, read_on="2023-06-01"
    )
    audit = air.zone_audit(store, "REEF-AIR", as_of="2023-06-02")
    assert audit["required_airflow_m3h"] == 12000
    assert audit["delivered_ach"] == 3.0
    assert audit["airflow_percent_of_required"] == 50.0
    assert audit["condensation_risk"] in ("watch", "high")
    assert audit["overdue_filters"] == ["AHU-1"]
    assert audit["verdict"] in ("attention", "critical")
    assert audit["problems"]


def test_zone_audit_ok():
    store = make_store()
    seed_zone(store)
    air.create_unit(
        store,
        ACTOR,
        code="AHU-1",
        zone_code="REEF-AIR",
        name="AHU",
        airflow_m3h=13000,
        installed_on="2023-05-20",
    )
    air.record_reading(
        store,
        ACTOR,
        "REEF-AIR",
        temperature_c=22,
        rh_pct=50,
        co2_ppm=600,
        read_on="2023-06-01",
    )
    audit = air.zone_audit(store, "REEF-AIR", as_of="2023-06-02")
    assert audit["verdict"] == "ok"
    assert audit["problems"] == []


def test_filter_change_and_due_listing():
    store = make_store()
    seed_zone(store)
    air.create_unit(
        store,
        ACTOR,
        code="AHU-1",
        zone_code="REEF-AIR",
        name="AHU",
        airflow_m3h=12000,
        installed_on="2023-01-01",
        filter_interval_days=90,
    )
    due = air.filters_due(store, as_of="2023-03-25", within_days=14)
    assert [r["code"] for r in due] == ["AHU-1"]
    with pytest.raises(ValidationError):
        air.change_filter(store, ACTOR, "AHU-1", changed_on="2022-12-01")
    change = air.change_filter(
        store, ACTOR, "AHU-1", changed_on="2023-03-26", cost="145.50"
    )
    assert change["cost_cents"] == 14550
    assert change["unit"]["filter_installed_on"] == "2023-03-26"
    assert air.filters_due(store, as_of="2023-03-27", within_days=14) == []


def test_air_report_aggregates():
    store = make_store()
    seed_zone(store)
    air.create_zone(
        store,
        ACTOR,
        code="PLANT",
        name="Plant room",
        kind="life-support",
        volume_m3=500,
    )
    air.record_reading(
        store, ACTOR, "REEF-AIR", temperature_c=29, rh_pct=80, read_on="2023-06-01"
    )
    report = air.air_report(store, as_of="2023-06-02", days=30)
    assert report["zone_count"] == 2
    assert report["readings_in_window"] == 1
    assert report["open_alerts"] >= 2
    assert "PLANT" in report["stale_zones"]
    assert "REEF-AIR" in report["condensation_watch"]
    assert set(report["under_ventilated_zones"]) == {"REEF-AIR", "PLANT"}


def test_list_filters():
    store = make_store()
    seed_zone(store)
    air.create_zone(store, ACTOR, code="OFFICE", name="Office", kind="office")
    assert [z["code"] for z in air.list_zones(store, kind="office")] == ["OFFICE"]
    air.create_unit(
        store, ACTOR, code="AHU-1", zone_code="REEF-AIR", name="AHU", airflow_m3h=12000
    )
    assert len(air.list_units(store, zone_code="REEF-AIR")) == 1
    air.record_reading(store, ACTOR, "REEF-AIR", co2_ppm=2000, read_on="2023-06-01")
    assert len(air.list_alerts(store, status="open")) == 1
    assert len(air.list_readings(store, zone_code="REEF-AIR")) == 1
