"""Research: project state machine, ethics approvals and sampling guards."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import research, specimens
from reefly.errors import ConflictError, NotFoundError, ValidationError


def seeded():
    store = make_store()
    seed_tank(store)
    seed_species(store)
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-A",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=6,
    )
    return store


def active_project(store, code="GENE-1", scope="non-invasive", **approval_kwargs):
    research.create_project(
        store,
        ACTOR,
        code=code,
        title="Clownfish genetics",
        lead="Dr. Rana",
        budget="10000.00",
    )
    research.record_approval(
        store,
        ACTOR,
        code,
        body="University ethics board",
        reference="ETH-2023-31",
        scope=scope,
        approved_on="2023-01-01",
        expires_on="2024-01-01",
        **approval_kwargs,
    )
    research.set_project_status(store, ACTOR, code, "ethics-review", on="2023-01-02")
    research.set_project_status(store, ACTOR, code, "approved", on="2023-01-03")
    research.set_project_status(store, ACTOR, code, "active", on="2023-01-04")
    return research.get_project(store, code)


def test_scope_ladder():
    assert research.sample_scope("blood") == "invasive"
    assert research.sample_scope("faecal") == "non-invasive"
    assert research.sample_scope("photo-id") == "observation"
    assert research.scope_covers("invasive", "non-invasive")
    assert not research.scope_covers("observation", "invasive")


def test_project_creation_validation():
    store = seeded()
    project = research.create_project(
        store,
        ACTOR,
        code="GENE-1",
        title="Genetics",
        budget="5000.00",
        starts_on="2023-02-01",
        ends_on="2023-12-01",
    )
    assert project["status"] == "proposed"
    assert project["remaining_cents"] == 500000
    with pytest.raises(ConflictError):
        research.create_project(store, ACTOR, code="GENE-1", title="Again")
    with pytest.raises(ValidationError):
        research.create_project(
            store,
            ACTOR,
            code="P2",
            title="x",
            starts_on="2023-12-01",
            ends_on="2023-01-01",
        )
    with pytest.raises(ValidationError):
        research.create_project(store, ACTOR, code="P3", title="x", kind="magic")
    with pytest.raises(NotFoundError):
        research.get_project(store, "NOPE")


def test_animal_project_needs_approval_to_approve():
    store = seeded()
    research.create_project(store, ACTOR, code="GENE-1", title="Genetics")
    research.set_project_status(store, ACTOR, "GENE-1", "ethics-review")
    with pytest.raises(ConflictError) as exc:
        research.set_project_status(store, ACTOR, "GENE-1", "approved", on="2023-06-01")
    assert exc.value.code == "ethics_approval_required"


def test_non_animal_project_skips_ethics():
    store = seeded()
    research.create_project(
        store,
        ACTOR,
        code="EDU-1",
        title="Visitor study",
        kind="education",
        involves_animals=False,
    )
    research.set_project_status(store, ACTOR, "EDU-1", "approved")
    active = research.set_project_status(store, ACTOR, "EDU-1", "active")
    assert active["status"] == "active"
    sample = research.record_sample(
        store, ACTOR, "EDU-1", kind="observation", sampled_on="2023-06-01"
    )
    assert sample["kind"] == "observation"


def test_illegal_transitions():
    store = seeded()
    research.create_project(store, ACTOR, code="GENE-1", title="Genetics")
    with pytest.raises(ConflictError):
        research.set_project_status(store, ACTOR, "GENE-1", "active")
    with pytest.raises(ConflictError):
        research.set_project_status(store, ACTOR, "GENE-1", "completed")
    research.set_project_status(
        store, ACTOR, "GENE-1", "cancelled", reason="funding withdrawn"
    )
    with pytest.raises(ConflictError):
        research.set_project_status(store, ACTOR, "GENE-1", "proposed")
    with pytest.raises(ConflictError):
        research.record_approval(
            store, ACTOR, "GENE-1", body="Board", reference="ETH-1"
        )


def test_approval_dates_and_expiry_listing():
    store = seeded()
    research.create_project(store, ACTOR, code="GENE-1", title="Genetics")
    with pytest.raises(ValidationError):
        research.record_approval(
            store,
            ACTOR,
            "GENE-1",
            body="Board",
            reference="ETH-1",
            approved_on="2023-06-01",
            expires_on="2023-01-01",
        )
    research.record_approval(
        store,
        ACTOR,
        "GENE-1",
        body="Board",
        reference="ETH-1",
        approved_on="2023-01-01",
        expires_on="2023-07-01",
    )
    research.set_project_status(store, ACTOR, "GENE-1", "approved", on="2023-02-01")
    expiring = research.expiring_approvals(store, as_of="2023-06-15", within_days=60)
    assert [r["project_code"] for r in expiring] == ["GENE-1"]
    assert expiring[0]["days_left"] == 16
    assert research.current_approval(store, "GENE-1", as_of="2023-08-01") is None


def test_sampling_within_scope():
    store = seeded()
    active_project(store)
    sample = research.record_sample(
        store,
        ACTOR,
        "GENE-1",
        kind="mucus-swab",
        specimen_code="CLOWNS-A",
        sampled_on="2023-06-01",
    )
    assert sample["specimen_code"] == "CLOWNS-A"
    assert research.get_project(store, "GENE-1")["sample_count"] == 1


def test_sampling_beyond_scope_blocked():
    store = seeded()
    active_project(store, scope="non-invasive")
    with pytest.raises(ConflictError) as exc:
        research.record_sample(
            store,
            ACTOR,
            "GENE-1",
            kind="blood",
            specimen_code="CLOWNS-A",
            supervisor="Dr. Vet",
            sampled_on="2023-06-01",
        )
    assert exc.value.code == "approval_scope"


def test_invasive_sample_needs_supervisor():
    store = seeded()
    active_project(store, scope="invasive")
    with pytest.raises(ValidationError):
        research.record_sample(
            store,
            ACTOR,
            "GENE-1",
            kind="fin-clip",
            specimen_code="CLOWNS-A",
            sampled_on="2023-06-01",
        )
    sample = research.record_sample(
        store,
        ACTOR,
        "GENE-1",
        kind="fin-clip",
        specimen_code="CLOWNS-A",
        supervisor="Dr. Vet",
        sampled_on="2023-06-01",
    )
    assert sample["supervisor"] == "Dr. Vet"


def test_expired_approval_blocks_sampling():
    store = seeded()
    active_project(store)
    with pytest.raises(ConflictError) as exc:
        research.record_sample(
            store,
            ACTOR,
            "GENE-1",
            kind="faecal",
            specimen_code="CLOWNS-A",
            sampled_on="2024-06-01",
        )
    assert exc.value.code == "ethics_approval_expired"


def test_sample_needs_active_project_and_specimen():
    store = seeded()
    research.create_project(store, ACTOR, code="GENE-1", title="Genetics")
    with pytest.raises(ConflictError):
        research.record_sample(
            store, ACTOR, "GENE-1", kind="observation", sampled_on="2023-06-01"
        )
    active_project(store, code="GENE-2")
    with pytest.raises(ValidationError):
        research.record_sample(
            store,
            ACTOR,
            "GENE-2",
            kind="blood",
            supervisor="Dr. Vet",
            sampled_on="2023-06-01",
        )
    with pytest.raises(NotFoundError):
        research.record_sample(
            store,
            ACTOR,
            "GENE-2",
            kind="faecal",
            specimen_code="NOPE",
            sampled_on="2023-06-01",
        )


def test_threatened_species_guard():
    store = make_store()
    seed_tank(store)
    seed_species(
        store,
        code="SEAHORSE",
        common_name="Seahorse",
        scientific_name="Hippocampus erectus",
        conservation_status="vulnerable",
        min_group_size=1,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="SEA-1",
        species_code="SEAHORSE",
        tank_code="REEF-1",
        quantity=2,
    )
    active_project(store, scope="invasive")
    with pytest.raises(ConflictError) as exc:
        research.record_sample(
            store,
            ACTOR,
            "GENE-1",
            kind="blood",
            specimen_code="SEA-1",
            supervisor="Dr. Vet",
            sampled_on="2023-06-01",
        )
    assert exc.value.code == "threatened_species_guard"
    # Non-invasive work on the same animal is fine.
    research.record_sample(
        store,
        ACTOR,
        "GENE-1",
        kind="mucus-swab",
        specimen_code="SEA-1",
        sampled_on="2023-06-01",
    )
    # A renewed approval covering threatened species lifts the guard.
    research.record_approval(
        store,
        ACTOR,
        "GENE-1",
        body="Board",
        reference="ETH-2023-99",
        scope="invasive",
        covers_threatened=True,
        approved_on="2023-06-02",
        expires_on="2024-06-02",
    )
    sample = research.record_sample(
        store,
        ACTOR,
        "GENE-1",
        kind="blood",
        specimen_code="SEA-1",
        supervisor="Dr. Vet",
        sampled_on="2023-06-03",
    )
    assert sample["kind"] == "blood"


def test_milestones_block_completion():
    store = seeded()
    active_project(store)
    milestone = research.add_milestone(
        store, ACTOR, "GENE-1", title="First sampling round", due_on="2023-03-01"
    )
    with pytest.raises(ConflictError):
        research.set_project_status(
            store, ACTOR, "GENE-1", "completed", on="2023-06-01"
        )
    overdue = research.list_milestones(store, overdue_as_of="2023-06-01")
    assert [m["id"] for m in overdue] == [milestone["id"]]
    done = research.set_milestone_status(
        store, ACTOR, milestone["id"], "done", on="2023-06-02"
    )
    assert done["completed_on"] == "2023-06-02"
    with pytest.raises(ConflictError):
        research.set_milestone_status(store, ACTOR, milestone["id"], "dropped")
    completed = research.set_project_status(
        store, ACTOR, "GENE-1", "completed", on="2023-06-03"
    )
    assert completed["status"] == "completed"


def test_suspend_needs_reason():
    store = seeded()
    active_project(store)
    with pytest.raises(ValidationError):
        research.set_project_status(store, ACTOR, "GENE-1", "suspended")
    suspended = research.set_project_status(
        store,
        ACTOR,
        "GENE-1",
        "suspended",
        reason="tank refurbishment",
        on="2023-06-01",
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(ConflictError):
        research.record_sample(
            store, ACTOR, "GENE-1", kind="observation", sampled_on="2023-06-02"
        )


def test_expenses_draw_against_budget():
    store = seeded()
    active_project(store)
    expense = research.record_expense(
        store,
        ACTOR,
        "GENE-1",
        amount="1250.50",
        category="sequencing",
        spent_on="2023-06-01",
    )
    assert expense["amount_cents"] == 125050
    assert expense["remaining_cents"] == 1000000 - 125050
    with pytest.raises(ConflictError):
        research.record_expense(
            store, ACTOR, "GENE-1", amount="99999.00", category="yacht"
        )
    with pytest.raises(ValidationError):
        research.record_expense(store, ACTOR, "GENE-1", amount="0", category="free")


def test_outputs_and_report():
    store = seeded()
    active_project(store)
    research.record_sample(
        store,
        ACTOR,
        "GENE-1",
        kind="faecal",
        specimen_code="CLOWNS-A",
        sampled_on="2023-06-01",
    )
    research.add_milestone(
        store, ACTOR, "GENE-1", title="Write-up", due_on="2023-05-01"
    )
    research.record_expense(
        store, ACTOR, "GENE-1", amount="2000.00", category="lab", spent_on="2023-06-01"
    )
    research.record_output(
        store,
        ACTOR,
        "GENE-1",
        kind="publication",
        title="Clownfish microbiome",
        reference="doi:10.1/x",
        published_on="2023-06-05",
    )
    report = research.research_report(store, as_of="2023-06-10", days=90)
    assert report["active_projects"] == ["GENE-1"]
    assert report["samples_in_window"] == 1
    assert report["outputs_in_window"] == 1
    assert len(report["overdue_milestones"]) == 1
    assert report["budget_burn_percent"] == 20.0
    assert len(research.list_outputs(store, project_code="GENE-1")) == 1
    assert len(research.list_samples(store, kind="faecal")) == 1
    assert len(research.list_projects(store, status="active")) == 1
    assert len(research.list_approvals(store, "GENE-1")) == 1
