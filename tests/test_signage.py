"""Signage: workflow, claim accuracy, reviews, issues, coverage."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_species, seed_tank

from reefly import keepers, ops, signage, specimens
from reefly.cli import main
from reefly.errors import ConflictError, NotFoundError, ValidationError

DAY = "2023-08-03"


def seeded():
    store = make_store()
    seed_tank(store)
    seed_tank(store, code="REEF-2", name="Nursery Tank")
    seed_species(store)
    seed_species(
        store,
        code="SEAHORSE",
        common_name="Lined Seahorse",
        scientific_name="Hippocampus erectus",
        adult_size_cm=15,
        min_group_size=2,
        conservation_status="vulnerable",
        diet="carnivore",
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="CLOWNS-1",
        species_code="CLOWN",
        tank_code="REEF-1",
        quantity=2,
    )
    specimens.create_specimen(
        store,
        ACTOR,
        code="HORSES-1",
        species_code="SEAHORSE",
        tank_code="REEF-1",
        quantity=4,
    )
    keepers.create_keeper(store, ACTOR, code="ANA", name="Ana", role="keeper")
    keepers.create_keeper(store, ACTOR, code="BEN", name="Ben", role="senior-keeper")
    return store


def make_panel(store, code="SIGN-CLOWN", **overrides):
    kwargs = {
        "code": code,
        "title": "Ocellaris Clownfish",
        "kind": "species-panel",
        "author_code": "ANA",
        "tank_code": "REEF-1",
        "species_code": "CLOWN",
        "claimed_conservation_status": "least-concern",
        "claimed_diet": "omnivore",
        "claimed_adult_size_cm": 11,
        "qr_url": "https://example.org/clownfish",
        "replacement_cost_cents": 12000,
    }
    kwargs.update(overrides)
    return signage.create_sign(store, ACTOR, **kwargs)


def install(store, code="SIGN-CLOWN", on=DAY):
    signage.add_language(store, ACTOR, code, language="en")
    signage.set_sign_status(store, ACTOR, code, "in-review")
    signage.set_sign_status(store, ACTOR, code, "approved", keeper_code="BEN")
    return signage.set_sign_status(store, ACTOR, code, "installed", on=on)


def test_create_validation():
    store = seeded()
    with pytest.raises(ValidationError):
        signage.create_sign(
            store,
            ACTOR,
            code="SIGN-X",
            title="No species",
            kind="species-panel",
            author_code="ANA",
        )
    with pytest.raises(ValidationError):
        signage.create_sign(
            store,
            ACTOR,
            code="SIGN-X",
            title="Exit",
            kind="wayfinding",
            author_code="ANA",
        )
    with pytest.raises(ValidationError):
        make_panel(store, qr_url="ftp://example.org/x")
    sign = make_panel(store)
    assert sign["status"] == "draft"
    assert sign["exhibit_code"] == "REEF"  # derived from the tank
    assert sign["claims_accurate"] is True
    with pytest.raises(ConflictError):
        make_panel(store)
    with pytest.raises(NotFoundError):
        signage.get_sign(store, "NOPE-1")


def test_approval_rails():
    store = seeded()
    make_panel(
        store,
        claimed_conservation_status="endangered",
        claimed_adult_size_cm=40,
    )
    signage.set_sign_status(store, ACTOR, "SIGN-CLOWN", "in-review")
    # No language edition yet.
    with pytest.raises(ConflictError) as exc:
        signage.set_sign_status(
            store, ACTOR, "SIGN-CLOWN", "approved", keeper_code="BEN"
        )
    assert exc.value.code == "language_required"
    signage.add_language(store, ACTOR, "SIGN-CLOWN", language="en")
    # Author cannot approve their own sign.
    with pytest.raises(ConflictError) as exc:
        signage.set_sign_status(
            store, ACTOR, "SIGN-CLOWN", "approved", keeper_code="ANA"
        )
    assert exc.value.code == "separation_of_duties"
    # Printed claims disagree with the profile.
    with pytest.raises(ConflictError) as exc:
        signage.set_sign_status(
            store, ACTOR, "SIGN-CLOWN", "approved", keeper_code="BEN"
        )
    assert exc.value.code == "claims_inaccurate"
    fixed = signage.update_claims(
        store,
        ACTOR,
        "SIGN-CLOWN",
        claimed_conservation_status="least-concern",
        claimed_adult_size_cm=12,
    )
    assert fixed["claims_accurate"] is True
    approved = signage.set_sign_status(
        store, ACTOR, "SIGN-CLOWN", "approved", keeper_code="BEN"
    )
    assert approved["status"] == "approved"
    installed = signage.set_sign_status(store, ACTOR, "SIGN-CLOWN", "installed", on=DAY)
    assert installed["next_review_due_on"] == "2024-08-02"
    # Claims are printed now.
    with pytest.raises(ConflictError):
        signage.update_claims(store, ACTOR, "SIGN-CLOWN", claimed_diet="carnivore")
    # Damaged is reached via an issue, not a status change.
    with pytest.raises(ConflictError):
        signage.set_sign_status(store, ACTOR, "SIGN-CLOWN", "damaged")


def test_languages():
    store = seeded()
    make_panel(store)
    signage.add_language(
        store, ACTOR, "SIGN-CLOWN", language="ar-eg", translator="Layla"
    )
    with pytest.raises(ValidationError):
        signage.add_language(store, ACTOR, "SIGN-CLOWN", language="english!")
    with pytest.raises(ConflictError):
        signage.add_language(store, ACTOR, "SIGN-CLOWN", language="ar-eg")
    sign = install(store)
    assert sign["languages"] == ["ar-eg", "en"]
    signage.remove_language(store, ACTOR, "SIGN-CLOWN", language="ar-eg")
    with pytest.raises(ConflictError) as exc:
        signage.remove_language(store, ACTOR, "SIGN-CLOWN", language="en")
    assert exc.value.code == "last_language"
    with pytest.raises(NotFoundError):
        signage.remove_language(store, ACTOR, "SIGN-CLOWN", language="fr")


def test_reviews_and_inaccurate_outcome():
    store = seeded()
    make_panel(store)
    install(store)
    review = signage.review_sign(
        store,
        ACTOR,
        "SIGN-CLOWN",
        reviewer_code="BEN",
        outcome="accurate",
        reviewed_on="2023-11-01",
    )
    assert review["outcome"] == "accurate"
    sign = signage.get_sign(store, "SIGN-CLOWN", as_of="2023-11-02")
    assert sign["next_review_due_on"] == "2024-10-31"
    assert sign["review_overdue"] is False
    overdue = signage.get_sign(store, "SIGN-CLOWN", as_of="2024-12-01")
    assert overdue["review_overdue"] is True
    # Profile changes under the printed sign: accurate is refused.
    store.conn.execute(
        "UPDATE species SET conservation_status = 'vulnerable'" " WHERE code = 'CLOWN'"
    )
    with pytest.raises(ConflictError) as exc:
        signage.review_sign(
            store,
            ACTOR,
            "SIGN-CLOWN",
            reviewer_code="BEN",
            outcome="accurate",
            reviewed_on="2024-12-02",
        )
    assert exc.value.code == "claims_inaccurate"
    review = signage.review_sign(
        store,
        ACTOR,
        "SIGN-CLOWN",
        reviewer_code="BEN",
        outcome="inaccurate",
        reviewed_on="2024-12-02",
        findings="IUCN status changed",
    )
    assert review["mismatch_list"]
    sign = signage.get_sign(store, "SIGN-CLOWN", as_of="2024-12-02")
    assert sign["next_review_due_on"] == "2025-01-01"  # pulled in to 30d
    issues = signage.list_issues(store, kind="wrong-info", status="open")
    assert len(issues) == 1
    assert issues[0]["severity"] == "high"
    due = signage.due_signs(store, as_of="2024-12-02")
    assert any(row["code"] == "SIGN-CLOWN" for row in due)


def test_condition_issues_move_the_sign():
    store = seeded()
    make_panel(store)
    install(store)
    issue = signage.report_issue(
        store,
        ACTOR,
        "SIGN-CLOWN",
        kind="damaged",
        reporter_code="ANA",
        reported_on="2023-08-10",
        severity="high",
        description="cracked acrylic",
    )
    assert signage.get_sign(store, "SIGN-CLOWN")["status"] == "damaged"
    with pytest.raises(ConflictError):
        signage.report_issue(
            store,
            ACTOR,
            "SIGN-CLOWN",
            kind="damaged",
            reporter_code="ANA",
            reported_on="2023-08-11",
        )
    signage.start_issue(store, ACTOR, issue["id"])
    resolved = signage.resolve_issue(
        store,
        ACTOR,
        issue["id"],
        keeper_code="BEN",
        resolution="panel replaced",
        resolved_on="2023-08-15",
        cost_cents=12000,
    )
    assert resolved["status"] == "resolved"
    assert signage.get_sign(store, "SIGN-CLOWN")["status"] == "installed"
    assert ops.domain_violations(store) == []


def test_qr_checks_and_dedup():
    store = seeded()
    make_panel(store)
    install(store)
    sign = signage.check_qr(
        store,
        ACTOR,
        "SIGN-CLOWN",
        keeper_code="ANA",
        ok=False,
        checked_on="2023-08-10",
    )
    assert sign["qr_status"] == "broken"
    issues = signage.list_issues(store, kind="qr-broken", status="open")
    assert len(issues) == 1
    # A second failed check does not duplicate the issue.
    signage.check_qr(
        store,
        ACTOR,
        "SIGN-CLOWN",
        keeper_code="ANA",
        ok=False,
        checked_on="2023-08-12",
    )
    assert len(signage.list_issues(store, kind="qr-broken")) == 1
    signage.resolve_issue(
        store,
        ACTOR,
        issues[0]["id"],
        keeper_code="BEN",
        resolution="redirect fixed",
        resolved_on="2023-08-13",
    )
    sign = signage.get_sign(store, "SIGN-CLOWN")
    assert sign["qr_status"] == "ok"
    assert ops.domain_violations(store) == []


def test_coverage_report():
    store = seeded()
    make_panel(store)
    install(store)
    report = signage.signage_report(store, as_of=DAY)
    assert report["installed_signs"] == 1
    assert report["resident_species"] == 2
    assert report["species_coverage_percent"] == 50.0
    assert report["unsigned_species"][0]["species_code"] == "SEAHORSE"
    assert report["tank_coverage_percent"] == 100.0
    assert report["languages"][0]["language"] == "en"
    # Damage exposes the replacement cost.
    signage.report_issue(
        store,
        ACTOR,
        "SIGN-CLOWN",
        kind="missing",
        reporter_code="ANA",
        reported_on="2023-08-10",
        severity="high",
    )
    report = signage.signage_report(store, as_of="2023-08-10")
    assert report["replacement_exposure_cents"] == 12000
    assert report["species_coverage_percent"] == 0.0
    assert report["high_severity_issues"] == 1


def test_retire_needs_reason():
    store = seeded()
    make_panel(store)
    with pytest.raises(ValidationError):
        signage.set_sign_status(store, ACTOR, "SIGN-CLOWN", "retired")
    retired = signage.set_sign_status(
        store, ACTOR, "SIGN-CLOWN", "retired", reason="species moved on"
    )
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        signage.add_language(store, ACTOR, "SIGN-CLOWN", language="en")


def test_cli_sign_flow(tmp_path, capsys):
    db = str(tmp_path / "reefly.db")
    base = ["--db", db, "--actor", ACTOR]
    assert main(base + ["init"]) == 0
    assert (
        main(
            base
            + [
                "exhibit",
                "create",
                "REEF",
                "--name",
                "Coral Reef Gallery",
                "--visitor-capacity",
                "400",
            ]
        )
        == 0
    )
    for code, name, role in (
        ("ANA", "Ana", "keeper"),
        ("BEN", "Ben", "senior-keeper"),
    ):
        assert (
            main(base + ["keeper", "create", code, "--name", name, "--role", role]) == 0
        )
    assert (
        main(
            base
            + [
                "sign",
                "create",
                "SIGN-EXIT",
                "--title",
                "Exit",
                "--kind",
                "wayfinding",
                "--author",
                "ANA",
                "--exhibit",
                "REEF",
            ]
        )
        == 0
    )
    assert main(base + ["sign", "language-add", "SIGN-EXIT", "--language", "en"]) == 0
    assert main(base + ["sign", "status", "SIGN-EXIT", "in-review"]) == 0
    assert (
        main(
            base
            + [
                "sign",
                "status",
                "SIGN-EXIT",
                "approved",
                "--keeper",
                "BEN",
            ]
        )
        == 0
    )
    assert main(base + ["sign", "status", "SIGN-EXIT", "installed", "--on", DAY]) == 0
    capsys.readouterr()
    assert main(base + ["--json", "sign", "report"]) == 0
    assert "installed_signs" in capsys.readouterr().out
    assert main(base + ["sign", "due", "--as-of", "2024-09-01"]) == 0
    assert main(base + ["validate"]) == 0
