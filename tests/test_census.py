"""Census: snapshots, recounts, variance investigation, sign-off."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import census, keepers, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2", name="Second Reef")
    seed_species(store)
    seed_species(
        store,
        code="GOBY",
        common_name="Goby",
        scientific_name="Gobiodon okinawae",
        min_group_size=1,
    )
    seed_species(
        store,
        code="TURTLE",
        common_name="Hawksbill Turtle",
        scientific_name="Eretmochelys imbricata",
        min_group_size=1,
        conservation_status="critically-endangered",
        adult_size_cm=90,
        bioload_kg=40,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=6,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="GOBY-1",
        species_code="GOBY",
        tank_code="REEF-1",
        quantity=3,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="TURTLE-1",
        species_code="TURTLE",
        tank_code="REEF-2",
        quantity=1,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    keepers.create_keeper(store, ACTOR, code="EVE", name="Eve", role="manager")
    keepers.create_keeper(store, ACTOR, code="OFF", name="Off", role="keeper")
    keepers.set_keeper_status(store, ACTOR, "OFF", "inactive")
    return store


def open_session(store, code="CEN-1", tank="REEF-1", **kwargs):
    kwargs.setdefault("scheduled_on", DAY)
    return census.create_session(
        store, ACTOR, code=code, tank_code=tank, counter_code="ANA", **kwargs
    )


def count_all(store, code="CEN-1", clowns=6, gobies=3):
    census.record_count(
        store,
        ACTOR,
        code,
        specimen_code="CLOWNS-1",
        counted_quantity=clowns,
        counted_on=DAY,
    )
    census.record_count(
        store,
        ACTOR,
        code,
        specimen_code="GOBY-1",
        counted_quantity=gobies,
        counted_on=DAY,
    )


def test_snapshot_freezes_expected_quantities():
    store = seeded()
    session = open_session(store)
    assert session["status"] == "open"
    assert session["line_count"] == 2
    assert session["expected_animals"] == 9
    lines = {line["specimen_code"]: line for line in session["lines"]}
    assert lines["CLOWNS-1"]["expected_quantity"] == 6
    assert lines["GOBY-1"]["status"] == "pending"
    # A later death does not rewrite the snapshot; it makes it stale.
    specimens.record_death(store, ACTOR, "GOBY-1", quantity=1)
    refreshed = census.get_session(store, "CEN-1")
    goby = next(
        line for line in refreshed["lines"] if line["specimen_code"] == "GOBY-1"
    )
    assert goby["expected_quantity"] == 3
    assert goby["stale"] is True
    assert refreshed["stale_lines"] == 1


def test_create_guards():
    store = seeded()
    with pytest.raises(NotFoundError):
        census.create_session(
            store, ACTOR, code="CEN-X", tank_code="NOPE", counter_code="ANA"
        )
    with pytest.raises(ConflictError) as exc:
        census.create_session(
            store,
            ACTOR,
            code="CEN-X",
            tank_code="REEF-1",
            counter_code="OFF",
        )
    assert exc.value.code == "keeper_not_active"
    with pytest.raises(ValidationError):
        open_session(store, kind="whenever")
    with pytest.raises(ValidationError):
        open_session(store, tolerance_percent=50)
    open_session(store)
    with pytest.raises(ConflictError) as exc:
        open_session(store, code="CEN-2")
    assert exc.value.code == "census_already_open"
    with pytest.raises(ConflictError) as exc:
        open_session(store, tank="REEF-2")
    assert exc.value.code == "duplicate"


def test_decommissioned_tank_refused():
    store = seeded()
    seed_tank(store, code="OLD-1", name="Old", status="maintenance")
    from reefly import tanks

    tanks.set_tank_status(store, ACTOR, "OLD-1", "decommissioned")
    with pytest.raises(ConflictError) as exc:
        open_session(store, tank="OLD-1")
    assert exc.value.code == "tank_decommissioned"


def test_count_recount_and_attempt_history():
    store = seeded()
    open_session(store)
    line = census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-1",
        counted_quantity=5,
        counted_on=DAY,
        method="photo",
    )
    assert line["status"] == "variance"
    line = census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-1",
        counted_quantity=6,
        counted_on=DAY,
        method="dive",
        counted_by="BEN",
    )
    assert line["status"] == "matched"
    session = census.get_session(store, "CEN-1")
    clowns = next(
        item for item in session["lines"] if item["specimen_code"] == "CLOWNS-1"
    )
    assert clowns["attempts"] == 2
    assert session["counted_lines"] == 1
    with pytest.raises(ValidationError):
        census.record_count(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="GOBY-1",
            counted_quantity=-1,
            counted_on=DAY,
        )
    with pytest.raises(ValidationError):
        census.record_count(store, ACTOR, "CEN-1", counted_quantity=3, counted_on=DAY)
    with pytest.raises(NotFoundError):
        census.record_count(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="TURTLE-1",
            counted_quantity=1,
            counted_on=DAY,
        )
    with pytest.raises(ValidationError):
        census.record_count(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="GOBY-1",
            counted_quantity=3,
            counted_on="2023-08-01",
        )


def test_submit_requires_every_line_counted():
    store = seeded()
    open_session(store)
    census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-1",
        counted_quantity=6,
        counted_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    assert exc.value.code == "census_incomplete"
    census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        counted_quantity=3,
        counted_on=DAY,
    )
    session = census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    assert session["status"] == "submitted"
    assert session["accuracy_percent"] == 100.0
    with pytest.raises(ConflictError):
        census.record_count(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="GOBY-1",
            counted_quantity=3,
            counted_on=DAY,
        )


def test_clean_census_reconciles_with_second_keeper():
    store = seeded()
    open_session(store)
    count_all(store)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.reconcile_session(
            store, ACTOR, "CEN-1", verifier_code="ANA", reconciled_on=DAY
        )
    assert exc.value.code == "separation_of_duties"
    session = census.reconcile_session(
        store, ACTOR, "CEN-1", verifier_code="BEN", reconciled_on=DAY
    )
    assert session["status"] == "reconciled"
    assert session["verifier_code"] == "BEN"
    assert session["counted_animals"] == 9
    assert session["net_variance"] == 0
    with pytest.raises(ConflictError):
        census.cancel_session(store, ACTOR, "CEN-1", reason="too late")


def test_mortality_variance_adjusts_record_and_writes_mortality():
    store = seeded()
    open_session(store)
    count_all(store, gobies=2)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.resolve_line(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="GOBY-1",
            resolution="mortality",
            resolved_by="ANA",
            note="found remains",
            resolved_on=DAY,
        )
    assert exc.value.code == "separation_of_duties"
    with pytest.raises(ConflictError) as exc:
        census.reconcile_session(
            store, ACTOR, "CEN-1", verifier_code="BEN", reconciled_on=DAY
        )
    assert exc.value.code == "census_unresolved"
    line = census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        resolution="mortality",
        resolved_by="BEN",
        note="found remains behind rockwork",
        resolved_on=DAY,
    )
    assert line["status"] == "resolved"
    assert line["adjustment_applied"] == 1
    assert specimens.get_specimen(store, "GOBY-1")["quantity"] == 2
    history = specimens.specimen_history(store, "GOBY-1")
    assert history["mortality"][0]["quantity"] == 1
    session = census.reconcile_session(
        store, ACTOR, "CEN-1", verifier_code="EVE", reconciled_on=DAY
    )
    assert session["status"] == "reconciled"
    assert ops.domain_violations(store) == []


def test_missing_everything_escape_empties_record():
    store = seeded()
    open_session(store)
    count_all(store, gobies=0)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        resolution="escape",
        resolved_by="BEN",
        note="overflow guard found displaced",
        resolved_on=DAY,
    )
    goby = specimens.get_specimen(store, "GOBY-1")
    assert goby["status"] == "transferred-out"
    assert goby["tank_code"] is None


def test_unrecorded_birth_grows_group_within_capacity():
    store = seeded()
    open_session(store)
    count_all(store, clowns=8)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.resolve_line(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="CLOWNS-1",
            resolution="mortality",
            resolved_by="BEN",
            note="wrong direction",
            resolved_on=DAY,
        )
    assert exc.value.code == "resolution_mismatch"
    census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-1",
        resolution="unrecorded-birth",
        resolved_by="BEN",
        note="two juveniles in the anemone",
        resolved_on=DAY,
    )
    assert specimens.get_specimen(store, "CLOWNS-1")["quantity"] == 8


def test_found_animals_register_new_specimen():
    store = seeded()
    open_session(store)
    count_all(store)
    line = census.record_found(
        store,
        ACTOR,
        "CEN-1",
        species_code="GOBY",
        counted_quantity=2,
        counted_on=DAY,
        notes="pair under the ledge",
    )
    assert line["expected_quantity"] == 0
    assert line["status"] == "variance"
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ValidationError) as exc:
        census.resolve_line(
            store,
            ACTOR,
            "CEN-1",
            line_id=line["id"],
            resolution="unrecorded-birth",
            resolved_by="BEN",
            note="bred in the tank",
            resolved_on=DAY,
        )
    assert exc.value.code == "new_specimen_required"
    resolved = census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        line_id=line["id"],
        resolution="unrecorded-birth",
        resolved_by="BEN",
        note="bred in the tank",
        resolved_on=DAY,
        new_specimen_code="GOBY-2",
    )
    assert resolved["created_specimen_code"] == "GOBY-2"
    created = specimens.get_specimen(store, "GOBY-2")
    assert created["quantity"] == 2
    assert created["tank_code"] == "REEF-1"
    assert created["status"] == "resident"


def test_accepted_variance_needs_tolerance_and_not_threatened():
    store = seeded()
    open_session(store, tolerance_percent=10)
    count_all(store, clowns=5)  # -1 of 6 is over 10%
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.resolve_line(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="CLOWNS-1",
            resolution="accepted-variance",
            resolved_by="BEN",
            note="schooling fish, hard to count",
            resolved_on=DAY,
        )
    assert exc.value.code == "variance_over_tolerance"

    turtle_store = seeded()
    open_session(turtle_store, tank="REEF-2", tolerance_percent=25)
    census.record_count(
        turtle_store,
        ACTOR,
        "CEN-1",
        specimen_code="TURTLE-1",
        counted_quantity=0,
        counted_on=DAY,
    )
    census.submit_session(turtle_store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.resolve_line(
            turtle_store,
            ACTOR,
            "CEN-1",
            specimen_code="TURTLE-1",
            resolution="accepted-variance",
            resolved_by="BEN",
            note="probably hiding",
            resolved_on=DAY,
        )
    assert exc.value.code == "threatened_variance"


def test_accepted_variance_inside_tolerance_moves_nothing():
    store = seeded()
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-2",
        species_code="CLOWN",
        tank_code="REEF-2",
        quantity=40,
    )
    open_session(store, tank="REEF-2", tolerance_percent=10)
    census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="TURTLE-1",
        counted_quantity=1,
        counted_on=DAY,
    )
    census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-2",
        counted_quantity=38,
        counted_on=DAY,
    )
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    line = census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="CLOWNS-2",
        resolution="accepted-variance",
        resolved_by="BEN",
        note="school estimate within tolerance",
        resolved_on=DAY,
    )
    assert line["adjustment_applied"] == 0
    assert specimens.get_specimen(store, "CLOWNS-2")["quantity"] == 40


def test_stale_line_refuses_adjustment():
    store = seeded()
    open_session(store)
    count_all(store, gobies=2)
    specimens.record_death(store, ACTOR, "GOBY-1", quantity=1)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    with pytest.raises(ConflictError) as exc:
        census.resolve_line(
            store,
            ACTOR,
            "CEN-1",
            specimen_code="GOBY-1",
            resolution="mortality",
            resolved_by="BEN",
            note="already recorded",
            resolved_on=DAY,
        )
    assert exc.value.code == "census_stale"


def test_reopen_for_recount_and_cancel_rules():
    store = seeded()
    open_session(store)
    count_all(store, gobies=2)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    session = census.reopen_session(store, ACTOR, "CEN-1", reason="recount the gobies")
    assert session["status"] == "open"
    assert session["submitted_on"] is None
    census.record_count(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        counted_quantity=3,
        counted_on=DAY,
        method="net",
    )
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    cancelled = census.cancel_session(
        store, ACTOR, "CEN-1", reason="tank drained for repair instead"
    )
    assert cancelled["status"] == "cancelled"
    # The tank is free for a fresh census afterwards.
    open_session(store, code="CEN-2")


def test_adjusted_session_cannot_cancel_or_reopen():
    store = seeded()
    open_session(store)
    count_all(store, gobies=2)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        resolution="mortality",
        resolved_by="BEN",
        note="remains found",
        resolved_on=DAY,
    )
    with pytest.raises(ConflictError) as exc:
        census.cancel_session(store, ACTOR, "CEN-1", reason="changed mind")
    assert exc.value.code == "census_adjusted"
    with pytest.raises(ConflictError):
        census.reopen_session(store, ACTOR, "CEN-1")


def test_variances_due_and_report():
    store = seeded()
    due = census.due_census(store, as_of=DAY)
    assert {row["tank_code"] for row in due} == {"REEF-1", "REEF-2"}
    assert all(row["reason"] == "never counted" for row in due)
    reef2 = next(row for row in due if row["tank_code"] == "REEF-2")
    assert reef2["threatened_animals"] == 1

    open_session(store)
    count_all(store, gobies=1)
    census.submit_session(store, ACTOR, "CEN-1", submitted_on=DAY)
    variances = census.list_variances(store, as_of="2023-08-10")
    assert len(variances) == 1
    assert variances[0]["variance"] == -2
    assert variances[0]["age_days"] == 7
    assert census.list_variances(store, threatened_only=True) == []

    report = census.census_report(store, as_of="2023-08-10", days=30)
    assert report["sessions"] == 1
    assert report["by_status"] == {"submitted": 1}
    assert report["accuracy_percent"] == 50.0
    assert report["unresolved_variances"] == 1
    assert report["tanks_due"] == 2
    assert report["counters"][0]["counter_code"] == "ANA"

    census.resolve_line(
        store,
        ACTOR,
        "CEN-1",
        specimen_code="GOBY-1",
        resolution="theft-suspected",
        resolved_by="BEN",
        note="two missing, lock damaged",
        resolved_on="2023-08-10",
    )
    census.reconcile_session(
        store,
        ACTOR,
        "CEN-1",
        verifier_code="EVE",
        reconciled_on="2023-08-10",
    )
    due = census.due_census(store, as_of="2023-08-20")
    assert [row["tank_code"] for row in due] == ["REEF-2"]
    due = census.due_census(store, as_of="2023-12-01")
    assert {row["tank_code"] for row in due} == {"REEF-1", "REEF-2"}
    report = census.census_report(store, as_of="2023-08-20", days=30)
    assert report["resolutions"] == {"theft-suspected": 1}
    assert report["adjustments_applied"] == 1


def test_list_sessions_filters():
    store = seeded()
    open_session(store)
    open_session(store, code="CEN-2", tank="REEF-2", kind="annual")
    assert len(census.list_sessions(store)) == 2
    assert len(census.list_sessions(store, status="open")) == 2
    assert len(census.list_sessions(store, tank_code="REEF-2")) == 1
    assert len(census.list_sessions(store, counter_code="ANA")) == 2
    with pytest.raises(ValidationError):
        census.list_sessions(store, status="whenever")
    with pytest.raises(NotFoundError):
        census.get_session(store, "NOPE")


def test_cli_census_round_trip(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR, "--json"]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Reef",
                "--visitor-capacity",
                "100",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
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
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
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
                "--min-group-size",
                "2",
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "specimen",
                "create",
                "CLOWNS-1",
                "--species",
                "CLOWN",
                "--tank",
                "REEF-1",
                "--quantity",
                "4",
            ]
        )
        == 0
    )
    for code, name, role in (
        ("ANA", "Ana", "keeper"),
        ("BEN", "Ben", "senior-keeper"),
    ):
        assert (
            main(
                base
                + [
                    "keeper",
                    "create",
                    code,
                    "--name",
                    name,
                    "--role",
                    role,
                ]
            )
            == 0
        )
    assert (
        main(
            base
            + [
                "census",
                "create",
                "CEN-1",
                "--tank",
                "REEF-1",
                "--counter",
                "ANA",
                "--scheduled-on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "census",
                "count",
                "CEN-1",
                "--specimen",
                "CLOWNS-1",
                "--counted",
                "3",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    assert main(base + ["census", "submit", "CEN-1", "--on", DAY]) == 0
    assert main(base + ["census", "variances", "--as-of", DAY]) == 0
    assert (
        main(
            base
            + [
                "census",
                "resolve",
                "CEN-1",
                "--specimen",
                "CLOWNS-1",
                "--resolution",
                "mortality",
                "--resolved-by",
                "BEN",
                "--note",
                "one found dead",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    assert (
        main(
            base
            + [
                "census",
                "reconcile",
                "CEN-1",
                "--verifier",
                "BEN",
                "--on",
                DAY,
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert '"status": "reconciled"' in out
    assert main(base + ["census", "list", "--status", "reconciled"]) == 0
    assert main(base + ["census", "due", "--as-of", DAY]) == 0
    assert main(base + ["census", "report", "--as-of", DAY]) == 0
    assert main(base + ["census", "show", "NOPE"]) == 1
    assert main(base + ["validate"]) == 0


def test_migration_33_tables_exist():
    store = make_store()
    assert store.schema_version() >= 33
    for table in ("census_sessions", "census_lines", "census_counts"):
        assert store.table_exists(table)
