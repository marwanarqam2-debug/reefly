"""Lab diagnostics: analytes, ranges, custody, flags, acknowledgement."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, lab, ops, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=4,
        acquired_on="2023-01-10",
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="vet-tech")
    keepers.create_keeper(store, ACTOR, code="CID", name="Cid", role="keeper")
    lab.create_analyte(
        store,
        ACTOR,
        code="GLU",
        name="Glucose",
        unit="mmol/L",
        sample_kind="blood",
        turnaround_days=2,
    )
    lab.create_analyte(
        store,
        ACTOR,
        code="CORT",
        name="Cortisol",
        unit="nmol/L",
        sample_kind="blood",
        turnaround_days=5,
    )
    lab.set_reference_range(
        store,
        ACTOR,
        analyte_code="GLU",
        species_code="CLOWN",
        low=2.0,
        high=5.0,
        critical_low=1.0,
        critical_high=9.0,
    )
    return store


def order_with_sample(store, code="ORD-1", sample="SMP-1", analyte="GLU", **kw):
    lab.create_order(
        store,
        ACTOR,
        code=code,
        specimen_code="CLOWNS-1",
        requested_by="ANA",
        reason=kw.pop("reason", "off feed"),
        ordered_on=DAY,
        **kw,
    )
    return lab.add_sample(
        store,
        ACTOR,
        code,
        code=sample,
        analyte_code=analyte,
        collected_by="ANA",
        collected_on=DAY,
        volume_ml=0.5,
        location="reef gallery",
    )


def to_analysis(store, sample="SMP-1"):
    lab.receive_sample(store, ACTOR, sample, keeper_code="BEN", on="2023-08-04")
    return lab.start_analysis(store, ACTOR, sample, keeper_code="BEN", on="2023-08-04")


def test_analyte_and_range_rules() -> None:
    store = seeded()
    with pytest.raises(ConflictError):
        lab.create_analyte(
            store, ACTOR, code="GLU", name="Again", unit="x", sample_kind="blood"
        )
    with pytest.raises(ValidationError):
        lab.create_analyte(
            store, ACTOR, code="X1", name="X", unit="x", sample_kind="hair"
        )
    with pytest.raises(NotFoundError):
        lab.get_analyte(store, "NOPE")
    analyte = lab.get_analyte(store, "GLU")
    assert analyte["reference_ranges"] == 1 and analyte["open_samples"] == 0
    with pytest.raises(ValidationError) as exc:
        lab.set_reference_range(
            store, ACTOR, analyte_code="GLU", species_code="CLOWN", low=5, high=2
        )
    assert exc.value.code == "invalid_range"
    with pytest.raises(ValidationError):
        lab.set_reference_range(
            store,
            ACTOR,
            analyte_code="GLU",
            species_code="CLOWN",
            low=2,
            high=5,
            critical_low=2.5,
        )
    with pytest.raises(ValidationError):
        lab.set_reference_range(
            store,
            ACTOR,
            analyte_code="GLU",
            species_code="CLOWN",
            low=2,
            high=5,
            critical_high=4,
        )
    with pytest.raises(NotFoundError):
        lab.set_reference_range(
            store, ACTOR, analyte_code="GLU", species_code="GHOST", low=1, high=2
        )
    # Life-stage range sits beside the any-stage range.
    lab.set_reference_range(
        store,
        ACTOR,
        analyte_code="GLU",
        species_code="CLOWN",
        low=3,
        high=6,
        life_stage="juvenile",
    )
    assert len(lab.list_reference_ranges(store, analyte_code="GLU")) == 2
    assert len(lab.list_analytes(store, sample_kind="blood")) == 2
    retired = lab.retire_analyte(store, ACTOR, "CORT", reason="assay withdrawn")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        lab.retire_analyte(store, ACTOR, "CORT", reason="again")
    with pytest.raises(ConflictError) as exc:
        lab.set_reference_range(
            store, ACTOR, analyte_code="CORT", species_code="CLOWN", low=1, high=2
        )
    assert exc.value.code == "analyte_retired"


def test_flag_value_bands() -> None:
    reference = {
        "low_value": 2.0,
        "high_value": 5.0,
        "critical_low": 1.0,
        "critical_high": 9.0,
    }
    assert lab.flag_value(3.5, reference) == "normal"
    assert lab.flag_value(2.0, reference) == "normal"
    assert lab.flag_value(1.5, reference) == "low"
    assert lab.flag_value(1.0, reference) == "critical-low"
    assert lab.flag_value(7.0, reference) == "high"
    assert lab.flag_value(9.0, reference) == "critical-high"
    assert lab.flag_value(3.5, None) == "no-range"
    open_ended = dict(reference, critical_low=None, critical_high=None)
    assert lab.flag_value(0.1, open_ended) == "low"
    assert lab.flag_value(50.0, open_ended) == "high"


def test_order_rules_and_priorities() -> None:
    store = seeded()
    order = lab.create_order(
        store,
        ACTOR,
        code="ORD-STAT",
        specimen_code="CLOWNS-1",
        requested_by="ANA",
        reason="collapsed",
        priority="stat",
        ordered_on=DAY,
    )
    assert order["due_on"] == DAY and order["samples"] == 0
    urgent = lab.create_order(
        store,
        ACTOR,
        code="ORD-URG",
        specimen_code="CLOWNS-1",
        requested_by="ANA",
        reason="lesions",
        priority="urgent",
        ordered_on=DAY,
    )
    assert urgent["due_on"] == "2023-08-05"
    with pytest.raises(ConflictError) as exc:
        lab.create_order(
            store,
            ACTOR,
            code="ORD-NEC",
            specimen_code="CLOWNS-1",
            requested_by="ANA",
            reason="post mortem",
            kind="necropsy",
            ordered_on=DAY,
        )
    assert exc.value.code == "necropsy_requires_deceased"
    with pytest.raises(NotFoundError):
        lab.get_order(store, "NOPE")
    assert len(lab.list_orders(store, status="open", as_of=DAY)) == 2
    due = lab.due_lab(store, as_of="2023-08-04")
    kinds = {(row["code"], row["kind"]) for row in due}
    assert ("ORD-STAT", "order-overdue") in kinds
    assert ("ORD-URG", "order-no-sample") in kinds


def test_custody_flow_and_critical_acknowledgement() -> None:
    store = seeded()
    sample = order_with_sample(store)
    assert sample["status"] == "collected" and sample["has_reference_range"]
    with pytest.raises(ConflictError):
        lab.start_analysis(store, ACTOR, "SMP-1", keeper_code="BEN", on=DAY)
    with pytest.raises(ValidationError):
        lab.receive_sample(store, ACTOR, "SMP-1", keeper_code="BEN", on="2023-08-02")
    to_analysis(store)
    with pytest.raises(ValidationError):
        lab.report_result(
            store,
            ACTOR,
            "SMP-1",
            value=0.8,
            reported_by="BEN",
            reported_on="2023-08-03",
        )
    result = lab.report_result(
        store, ACTOR, "SMP-1", value=0.8, reported_by="BEN", reported_on="2023-08-05"
    )
    assert result["flag"] == "critical-low" and result["critical"] is True
    assert result["reference_low"] == 2.0
    order = lab.get_order(store, "ORD-1", as_of="2023-08-05")
    assert order["status"] == "completed" and order["completed_on"] == "2023-08-05"
    custody = lab.get_sample(store, "SMP-1")["custody"]
    assert [event["event"] for event in custody] == [
        "collected",
        "received",
        "analysis-started",
        "reported",
    ]
    due = lab.due_lab(store, as_of="2023-08-05")
    assert any(row["kind"] == "critical-unacknowledged" for row in due)
    with pytest.raises(ConflictError) as exc:
        lab.acknowledge_result(store, ACTOR, result["id"], keeper_code="BEN")
    assert exc.value.code == "acknowledger_is_reporter"
    acked = lab.acknowledge_result(
        store, ACTOR, result["id"], keeper_code="ANA", on="2023-08-05"
    )
    assert acked["acknowledged"] is True
    with pytest.raises(ConflictError):
        lab.acknowledge_result(store, ACTOR, result["id"], keeper_code="CID")
    assert ops.domain_violations(store) == []


def test_normal_result_and_no_range_flag() -> None:
    store = seeded()
    order_with_sample(store, code="ORD-1", sample="SMP-1")
    lab.add_sample(
        store,
        ACTOR,
        "ORD-1",
        code="SMP-2",
        analyte_code="CORT",
        collected_by="ANA",
        collected_on=DAY,
    )
    assert lab.get_sample(store, "SMP-2")["has_reference_range"] is False
    to_analysis(store, "SMP-1")
    to_analysis(store, "SMP-2")
    normal = lab.report_result(
        store, ACTOR, "SMP-1", value=3.4, reported_by="BEN", reported_on="2023-08-05"
    )
    assert normal["flag"] == "normal"
    with pytest.raises(ConflictError) as exc:
        lab.acknowledge_result(store, ACTOR, normal["id"], keeper_code="ANA")
    assert exc.value.code == "not_critical"
    # Order stays open while the cortisol sample is pending.
    assert lab.get_order(store, "ORD-1")["status"] == "open"
    no_range = lab.report_result(
        store, ACTOR, "SMP-2", value=120, reported_by="BEN", reported_on="2023-08-06"
    )
    assert no_range["flag"] == "no-range" and no_range["reference_low"] is None
    assert lab.get_order(store, "ORD-1")["status"] == "completed"
    results = lab.list_results(store, specimen_code="CLOWNS-1")
    assert [r["flag"] for r in results] == ["no-range", "normal"]
    assert ops.domain_violations(store) == []


def test_rejection_and_recollection() -> None:
    store = seeded()
    order_with_sample(store)
    with pytest.raises(ValidationError):
        lab.reject_sample(store, ACTOR, "SMP-1", keeper_code="BEN", reason=" ")
    rejected = lab.reject_sample(
        store,
        ACTOR,
        "SMP-1",
        keeper_code="BEN",
        reason="haemolysed",
        on="2023-08-04",
    )
    assert rejected["status"] == "rejected"
    # All samples rejected: the order waits for a recollection.
    assert lab.get_order(store, "ORD-1")["status"] == "open"
    due = lab.due_lab(store, as_of="2023-08-04")
    assert any(row["kind"] == "recollect-needed" for row in due)
    with pytest.raises(ValidationError):
        lab.recollect_sample(
            store,
            ACTOR,
            "SMP-1",
            new_code="SMP-1B",
            collected_by="ANA",
            collected_on="2023-08-03",
        )
    recollected = lab.recollect_sample(
        store,
        ACTOR,
        "SMP-1",
        new_code="SMP-1B",
        collected_by="ANA",
        collected_on="2023-08-05",
    )
    assert recollected["recollect_of"] == "SMP-1"
    assert lab.get_sample(store, "SMP-1")["recollected_as"] == "SMP-1B"
    with pytest.raises(ConflictError) as exc:
        lab.recollect_sample(
            store, ACTOR, "SMP-1", new_code="SMP-1C", collected_by="ANA"
        )
    assert exc.value.code == "already_recollected"
    with pytest.raises(ConflictError):
        lab.recollect_sample(
            store, ACTOR, "SMP-1B", new_code="SMP-1D", collected_by="ANA"
        )
    lab.receive_sample(store, ACTOR, "SMP-1B", keeper_code="BEN", on="2023-08-05")
    lab.start_analysis(store, ACTOR, "SMP-1B", keeper_code="BEN", on="2023-08-05")
    lab.report_result(
        store, ACTOR, "SMP-1B", value=4.0, reported_by="BEN", reported_on="2023-08-06"
    )
    assert lab.get_order(store, "ORD-1")["status"] == "completed"
    assert ops.domain_violations(store) == []


def test_cancel_order_rules() -> None:
    store = seeded()
    order_with_sample(store)
    cancelled = lab.cancel_order(
        store, ACTOR, "ORD-1", reason="animal recovered", cancelled_on="2023-08-04"
    )
    assert cancelled["status"] == "cancelled"
    assert lab.get_sample(store, "SMP-1")["status"] == "cancelled"
    with pytest.raises(ConflictError):
        lab.cancel_order(store, ACTOR, "ORD-1", reason="again")
    with pytest.raises(ConflictError) as exc:
        lab.add_sample(
            store,
            ACTOR,
            "ORD-1",
            code="SMP-9",
            analyte_code="GLU",
            collected_by="ANA",
        )
    assert exc.value.code == "order_not_open"
    order_with_sample(store, code="ORD-2", sample="SMP-2")
    to_analysis(store, "SMP-2")
    with pytest.raises(ConflictError) as exc:
        lab.cancel_order(store, ACTOR, "ORD-2", reason="changed mind")
    assert exc.value.code == "samples_in_progress"
    assert ops.domain_violations(store) == []


def test_retire_blocked_by_open_sample_and_due_kinds() -> None:
    store = seeded()
    order_with_sample(store)
    with pytest.raises(ConflictError) as exc:
        lab.retire_analyte(store, ACTOR, "GLU", reason="assay withdrawn")
    assert exc.value.code == "samples_open"
    due = lab.due_lab(store, as_of="2023-08-11")
    kinds = {row["kind"] for row in due}
    assert "custody-stale" in kinds and "order-overdue" in kinds
    lab.receive_sample(store, ACTOR, "SMP-1", keeper_code="BEN", on="2023-08-10")
    lab.start_analysis(store, ACTOR, "SMP-1", keeper_code="BEN", on="2023-08-10")
    due = lab.due_lab(store, as_of="2023-08-20")
    assert any(row["kind"] == "analysis-overdue" for row in due)


def test_report_rollup() -> None:
    store = seeded()
    order_with_sample(store)
    to_analysis(store)
    lab.report_result(
        store, ACTOR, "SMP-1", value=12.0, reported_by="BEN", reported_on="2023-08-06"
    )
    report = lab.lab_report(store, as_of="2023-08-31", days=90)
    assert report["orders"] == 1 and report["completed_orders"] == 1
    assert report["samples"] == 1 and report["reported_samples"] == 1
    assert report["avg_turnaround_days"] == 3.0
    assert report["critical_results"] == 1
    assert report["critical_acknowledgement_percent"] == 0.0
    assert report["by_analyte"][0]["analyte_code"] == "GLU"


def test_lab_cli(tmp_path, capsys) -> None:
    db = str(tmp_path / "reefly.db")

    def run(*args: str) -> int:
        return main(["--db", db, "--actor", ACTOR, *args])

    assert run("init") == 0
    assert run("exhibit", "create", "REEF", "--name", "Reef") == 0
    assert (
        run(
            "tank",
            "create",
            "REEF-1",
            "--exhibit",
            "REEF",
            "--name",
            "Main",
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
    assert (
        run(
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
        )
        == 0
    )
    assert (
        run(
            "specimen",
            "create",
            "CLOWNS-1",
            "--species",
            "CLOWN",
            "--tank",
            "REEF-1",
        )
        == 0
    )
    assert run("keeper", "create", "ANA", "--name", "Ana") == 0
    assert run("keeper", "create", "BEN", "--name", "Ben", "--role", "vet-tech") == 0
    assert (
        run(
            "lab",
            "analyte-create",
            "GLU",
            "--name",
            "Glucose",
            "--unit",
            "mmol/L",
            "--sample-kind",
            "blood",
        )
        == 0
    )
    assert (
        run(
            "lab",
            "range-set",
            "--analyte",
            "GLU",
            "--species",
            "CLOWN",
            "--low",
            "2",
            "--high",
            "5",
            "--critical-low",
            "1",
            "--critical-high",
            "9",
        )
        == 0
    )
    assert (
        run(
            "lab",
            "order-create",
            "ORD-1",
            "--specimen",
            "CLOWNS-1",
            "--keeper",
            "ANA",
            "--reason",
            "off feed",
            "--priority",
            "urgent",
            "--on",
            DAY,
        )
        == 0
    )
    assert (
        run(
            "lab",
            "sample-add",
            "SMP-1",
            "--order",
            "ORD-1",
            "--analyte",
            "GLU",
            "--keeper",
            "ANA",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("lab", "sample-receive", "SMP-1", "--keeper", "BEN", "--on", DAY) == 0
    assert run("lab", "sample-start", "SMP-1", "--keeper", "BEN", "--on", DAY) == 0
    assert (
        run(
            "lab",
            "result-report",
            "SMP-1",
            "--value",
            "0.5",
            "--keeper",
            "BEN",
            "--on",
            DAY,
        )
        == 0
    )
    assert run("lab", "results", "--unacknowledged-critical") == 0
    assert run("lab", "result-ack", "1", "--keeper", "ANA", "--on", DAY) == 0
    assert run("lab", "orders", "--status", "completed") == 0
    assert run("lab", "due", "--as-of", DAY) == 0
    assert run("lab", "report", "--as-of", DAY) == 0
    assert run("lab", "analytes") == 0
    assert run("lab", "ranges", "--analyte", "GLU") == 0
    assert run("lab", "samples", "--status", "reported") == 0
    assert run("lab", "order-show", "ORD-1") == 0
    assert run("lab", "sample-show", "SMP-1") == 0
    out = capsys.readouterr().out
    assert "critical-low" in out
    assert main(["--db", db, "--actor", ACTOR, "--json", "lab", "report"]) == 0
    # Negative answer and unusable input keep their exit codes.
    assert run("lab", "order-show", "NOPE") == 1
    assert (
        run(
            "lab",
            "analyte-create",
            "BAD",
            "--name",
            "Bad",
            "--unit",
            "x",
            "--sample-kind",
            "hair",
        )
        == 2
    )
