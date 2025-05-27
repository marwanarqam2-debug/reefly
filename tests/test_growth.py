"""Growth curves: profiles, age basis, assessment flags, due list."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import growth, health, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, ValidationError
from reefly.schema import MIGRATIONS

TODAY = date.today()


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def seeded():  # type: ignore[no-untyped-def]
    store = make_store()
    seed_tank(store)
    seed_species(store, min_group_size=1)  # CLOWN, adult 11 cm
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWN-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=1,
        life_stage="juvenile",
        acquired_on=day(-700),
    )
    return store


def profile(store, **overrides):  # type: ignore[no-untyped-def]
    kwargs = {
        "species_code": "CLOWN",
        "linf_cm": 12.0,
        "k_per_year": 0.8,
        "t0_years": -0.1,
        "lw_a": 0.02,
        "lw_b": 3.0,
        "source": "FishBase-style estimate",
    }
    kwargs.update(overrides)
    return growth.create_profile(store, ACTOR, **kwargs)


def test_migration_68_tables_and_upgrade(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = make_store()
    assert store.schema_version() >= 68
    assert store.table_exists("growth_profiles")
    assert store.table_exists("growth_measurements")
    assert store.table_exists("specimen_age_basis")
    path = tmp_path / "reefly.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (67)")
    for version, sql in MIGRATIONS:
        if version <= 67:
            conn.executescript(sql)
    conn.commit()
    conn.close()
    from reefly.store import Store

    with Store(str(path)) as upgraded:
        assert upgraded.schema_version() >= 68
        assert upgraded.table_exists("growth_profiles")


def test_curve_maths() -> None:
    row = {
        "linf_cm": 12.0,
        "k_per_year": 0.8,
        "t0_years": -0.1,
        "lw_a": 0.02,
        "lw_b": 3.0,
    }
    assert growth.predicted_length_cm(row, 365) == pytest.approx(7.02, abs=0.05)
    assert growth.predicted_length_cm(row, 730) == pytest.approx(9.76, abs=0.05)
    assert growth.expected_weight_kg(row, 10.0) == pytest.approx(0.02)


def test_profile_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        profile(store, linf_cm=5.0)
    assert exc.value.code == "linf_below_adult_size"
    first = profile(store)
    with pytest.raises(ConflictError) as exc:
        profile(store)
    assert exc.value.code == "profile_already_active"
    second = profile(store, k_per_year=0.9, replace=True)
    assert growth.active_profile(store, "CLOWN")["id"] == second["id"]
    assert len(growth.list_profiles(store, status="retired")) == 1
    with pytest.raises(ConflictError):
        growth.retire_profile(store, ACTOR, first["id"])
    growth.retire_profile(store, ACTOR, second["id"])
    assert growth.active_profile(store, "CLOWN") is None


def test_age_basis_rules() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        growth.set_age_basis(store, ACTOR, "CLOWN-1", hatch_on=day(-600))
    assert exc.value.code == "hatch_after_acquisition"
    basis = growth.set_age_basis(
        store, ACTOR, "CLOWN-1", hatch_on=day(-730), basis="estimated"
    )
    assert basis["basis"] == "estimated"
    with pytest.raises(ConflictError) as exc:
        growth.set_age_basis(store, ACTOR, "CLOWN-1", hatch_on=day(-740))
    assert exc.value.code == "age_basis_exists"
    fixed = growth.set_age_basis(
        store,
        ACTOR,
        "CLOWN-1",
        hatch_on=day(-740),
        reason="breeder records arrived",
    )
    assert fixed["hatch_on"] == day(-740)


def test_assessment_flags() -> None:
    store = seeded()
    profile(store)
    growth.set_age_basis(store, ACTOR, "CLOWN-1", hatch_on=day(-730))
    on_curve = growth.record_measurement(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=9.8,
        weight_kg=0.019,
        measured_on=day(-365),
    )
    # Age ~365d: predicted ~7.0 cm, so 9.8 is ahead, not stunted;
    # expected weight at 9.8 cm is 0.0188 kg, ratio ~1.01.
    assert on_curve["flags"] == []
    assert on_curve["condition_ratio"] == pytest.approx(1.01, abs=0.02)

    store2 = seeded()
    profile(store2)
    growth.set_age_basis(store2, ACTOR, "CLOWN-1", hatch_on=day(-730))
    growth.record_measurement(
        store2,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=7.0,
        weight_kg=0.007,
        measured_on=day(-365),
    )
    stunted = growth.record_measurement(
        store2,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=7.5,
        weight_kg=0.013,
        measured_on=day(0),
    )
    # Age 730d predicted ~9.76: ratio 0.77 stunted; gain 0.5 cm vs
    # expected ~2.7 slow-growth; expected weight 0.0084, ratio 1.54.
    assert set(stunted["flags"]) == {
        "stunted",
        "slow-growth",
        "overcondition",
    }
    shrunk = growth.record_measurement(
        store2,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=7.0,
        measured_on=day(0),
    )
    assert "shrinkage" in shrunk["flags"]
    view = growth.specimen_growth(store2, "CLOWN-1")
    assert view["has_profile"] is True
    assert view["flagged_measurements"] == 2
    assert ops.domain_violations(store2) == []


def test_measurement_refusals_and_no_profile() -> None:
    store = seeded()
    with pytest.raises(ValidationError) as exc:
        growth.record_measurement(store, ACTOR, specimen_code="CLOWN-1")
    assert exc.value.code == "measurement_empty"
    with pytest.raises(ValidationError) as exc:
        growth.record_measurement(
            store,
            ACTOR,
            specimen_code="CLOWN-1",
            length_cm=5.0,
            measured_on=day(-750),
        )
    assert exc.value.code == "measured_before_acquisition"
    raw = growth.record_measurement(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=5.0,
        measured_on=day(-10),
    )
    # No profile and no age basis: recorded, honestly unassessed.
    assert raw["predicted_length_cm"] is None
    assert raw["flags"] == []


def test_sync_health_checks_idempotent() -> None:
    store = seeded()
    profile(store)
    growth.set_age_basis(store, ACTOR, "CLOWN-1", hatch_on=day(-730))
    health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="good",
        checked_on=day(-30),
        weight_kg=0.019,
        length_cm=9.8,
    )
    health.record_check(
        store,
        ACTOR,
        "CLOWN-1",
        condition="good",
        checked_on=day(-20),
    )
    assert growth.sync_health_checks(store, ACTOR)["created"] == 1
    assert growth.sync_health_checks(store, ACTOR)["created"] == 0
    view = growth.specimen_growth(store, "CLOWN-1")
    assert len(view["measurements"]) == 1
    assert view["measurements"][0]["health_check_id"] is not None
    assert ops.domain_violations(store) == []


def test_due_and_report() -> None:
    store = seeded()
    profile(store)
    growth.set_age_basis(store, ACTOR, "CLOWN-1", hatch_on=day(-730))
    due = growth.growth_due(store)
    assert [d["specimen_code"] for d in due] == ["CLOWN-1"]
    assert due[0]["days_overdue"] is None  # never measured
    assert due[0]["interval_days"] == 30  # juvenile
    growth.record_measurement(
        store,
        ACTOR,
        specimen_code="CLOWN-1",
        length_cm=7.5,
        weight_kg=0.013,
        measured_on=day(-45),
    )
    due = growth.growth_due(store)
    assert due[0]["days_overdue"] == 15
    report = growth.growth_report(store)
    assert report["active_profiles"] == 1
    assert report["specimens_flagged"] == 1
    assert report["flagged"][0]["flags"]


def test_cli_growth_flow(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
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
    run(
        "specimen",
        "create",
        "CLOWN-1",
        "--species",
        "CLOWN",
        "--tank",
        "REEF-1",
        "--acquired-on",
        day(-700),
    )
    created = run(
        "health-check",
        "growth-profile-create",
        "--species",
        "CLOWN",
        "--linf-cm",
        "12",
        "--k-per-year",
        "0.8",
        "--t0-years",
        "-0.1",
        "--lw-a",
        "0.02",
        "--lw-b",
        "3.0",
    )
    assert created["status"] == "active"
    run("health-check", "growth-age-basis", "CLOWN-1", "--hatch-on", day(-730))
    measured = run(
        "health-check",
        "growth-measure",
        "--specimen",
        "CLOWN-1",
        "--length-cm",
        "9.8",
        "--weight-kg",
        "0.019",
    )
    assert measured["flags"] == []
    report = run("health-check", "growth-report")
    assert report["measurements"] == 1
