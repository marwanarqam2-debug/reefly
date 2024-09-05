"""Keys: clearance, issue clocks, lost-key rekeys and cabinet audits."""

from __future__ import annotations

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import keepers, keys
from reefly.errors import ConflictError, NotFoundError, ValidationError
from reefly.store import Store


def make_keeper(store: Store, code: str = "ANA", role: str = "keeper") -> dict:
    return keepers.create_keeper(
        store,
        ACTOR,
        code=code,
        name=f"{code} Keeper",
        role=role,
        hired_on="2024-01-01",
    )


def seed_zone_lock_key(store: Store) -> dict:
    seed_exhibit(store)
    keys.create_zone(
        store,
        ACTOR,
        code="PLANT",
        name="Life-support plant",
        sensitivity="restricted",
        exhibit_code="REEF",
    )
    keys.create_lock(
        store,
        ACTOR,
        code="PLANT-DOOR",
        zone_code="PLANT",
        location="plant room door",
        installed_on="2022-01-01",
    )
    return keys.create_key(
        store,
        ACTOR,
        code="K-PLANT-1",
        lock_code="PLANT-DOOR",
        serial="SN-1",
        cut_on="2022-01-02",
    )


def test_zone_lock_key_creation_rules() -> None:
    store = make_store()
    key = seed_zone_lock_key(store)
    assert key["zone_code_resolved"] == "PLANT"
    assert key["sensitivity"] == "restricted"
    with pytest.raises(ConflictError):
        keys.create_zone(store, ACTOR, code="PLANT", name="again")
    with pytest.raises(NotFoundError):
        keys.create_lock(store, ACTOR, code="X-1", zone_code="NOPE", location="door")
    with pytest.raises(ValidationError) as exc:
        keys.create_key(store, ACTOR, code="K-2")
    assert exc.value.code == "lock_required"
    with pytest.raises(ValidationError) as exc:
        keys.create_key(store, ACTOR, code="K-2", level="master")
    assert exc.value.code == "zone_required"
    with pytest.raises(ValidationError):
        keys.create_key(
            store,
            ACTOR,
            code="K-2",
            lock_code="PLANT-DOOR",
            zone_code="PLANT",
        )
    with pytest.raises(ConflictError) as exc:
        keys.create_key(store, ACTOR, code="K-2", lock_code="PLANT-DOOR", serial="SN-1")
    assert exc.value.code == "serial_exists"
    master = keys.create_key(
        store, ACTOR, code="K-MASTER", level="master", zone_code="PLANT"
    )
    assert master["lock_code"] is None
    zone = keys.get_zone(store, "PLANT")
    assert len(zone["locks"]) == 1
    assert zone["last_audit_on"] is None


def test_issue_clearance_and_span_gates() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store, "EDU", role="educator")
    make_keeper(store, "ANA", role="keeper")
    make_keeper(store, "MAX", role="manager")
    with pytest.raises(ValidationError) as exc:
        keys.issue_key(
            store,
            ACTOR,
            "K-PLANT-1",
            keeper_code="EDU",
            issued_on="2023-01-01",
            due_on="2023-02-01",
        )
    assert exc.value.code == "clearance_denied"
    with pytest.raises(ValidationError) as exc:
        keys.issue_key(
            store,
            ACTOR,
            "K-PLANT-1",
            keeper_code="ANA",
            issued_on="2023-01-01",
            due_on="2023-06-01",
        )
    assert exc.value.code == "issue_span_too_long"
    issue = keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-1",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-02-01",
        purpose="rounds",
    )
    assert issue["status"] == "issued"
    with pytest.raises(ConflictError):
        keys.issue_key(
            store,
            ACTOR,
            "K-PLANT-1",
            keeper_code="MAX",
            issued_on="2023-01-02",
            due_on="2023-02-01",
        )
    keys.create_key(
        store,
        ACTOR,
        code="K-GRAND",
        level="grand-master",
        zone_code="PLANT",
    )
    with pytest.raises(ValidationError) as exc:
        keys.issue_key(
            store,
            ACTOR,
            "K-GRAND",
            keeper_code="ANA",
            issued_on="2023-01-01",
            due_on="2023-01-01",
        )
    assert exc.value.code == "level_clearance_denied"
    with pytest.raises(ValidationError):
        keys.issue_key(
            store,
            ACTOR,
            "K-GRAND",
            keeper_code="MAX",
            issued_on="2023-01-01",
            due_on="2023-01-03",
        )
    grand = keys.issue_key(
        store,
        ACTOR,
        "K-GRAND",
        keeper_code="MAX",
        issued_on="2023-01-01",
        due_on="2023-01-02",
    )
    assert grand["days_overdue"] >= 0
    due = keys.keys_due(store, as_of="2023-03-01")
    assert {i["key_code"] for i in due["overdue_issues"]} == {
        "K-PLANT-1",
        "K-GRAND",
    }


def test_return_damaged_and_destroy() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store)
    keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-1",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-01-10",
    )
    returned = keys.return_key(
        store,
        ACTOR,
        "K-PLANT-1",
        returned_on="2023-01-15",
        condition="damaged",
    )
    assert returned["days_overdue"] == 5
    assert keys.get_key(store, "K-PLANT-1")["status"] == "damaged"
    with pytest.raises(ConflictError):
        keys.return_key(store, ACTOR, "K-PLANT-1")
    destroyed = keys.destroy_key(
        store, ACTOR, "K-PLANT-1", reason="bent blade", on="2023-01-16"
    )
    assert destroyed["status"] == "destroyed"
    # The serial frees up once the old copy is destroyed.
    again = keys.create_key(
        store,
        ACTOR,
        code="K-PLANT-2",
        lock_code="PLANT-DOOR",
        serial="SN-1",
    )
    assert again["status"] == "in-cabinet"


def test_lost_change_key_opens_rekey_and_blocks_issue() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store)
    keys.create_key(store, ACTOR, code="K-PLANT-2", lock_code="PLANT-DOOR")
    keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-1",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-02-01",
    )
    lost = keys.report_key_lost(
        store,
        ACTOR,
        "K-PLANT-1",
        reported_on="2023-01-05",
        reported_by="ANA",
    )
    assert lost["status"] == "lost"
    assert len(lost["rekey_job_ids"]) == 1
    lock = keys.get_lock(store, "PLANT-DOOR")
    assert lock["status"] == "rekey-required"
    assert len(lock["open_rekeys"]) == 1
    with pytest.raises(ConflictError):
        keys.issue_key(
            store,
            ACTOR,
            "K-PLANT-2",
            keeper_code="ANA",
            issued_on="2023-01-06",
            due_on="2023-02-01",
        )
    with pytest.raises(ConflictError):
        keys.create_key(store, ACTOR, code="K-3", lock_code="PLANT-DOOR")
    job_id = lost["rekey_job_ids"][0]
    with pytest.raises(ConflictError) as exc:
        keys.cancel_rekey(store, ACTOR, job_id, reason="found it maybe")
    assert exc.value.code == "rekey_not_cancellable"
    done = keys.complete_rekey(
        store,
        ACTOR,
        job_id,
        completed_by="locksmith",
        completed_on="2023-01-07",
        cost="120.00",
    )
    assert done["cost_cents"] == 12000
    assert keys.get_lock(store, "PLANT-DOOR")["status"] == "in-service"
    # Old cabinet copy was destroyed by the rekey.
    assert keys.get_key(store, "K-PLANT-2")["status"] == "destroyed"
    fresh = keys.create_key(store, ACTOR, code="K-PLANT-3", lock_code="PLANT-DOOR")
    assert fresh["status"] == "in-cabinet"


def test_lost_master_rekeys_whole_zone() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    keys.create_lock(
        store,
        ACTOR,
        code="CHEM-DOOR",
        zone_code="PLANT",
        location="chemical store",
        installed_on="2022-01-01",
    )
    keys.create_key(store, ACTOR, code="K-MASTER", level="master", zone_code="PLANT")
    lost = keys.report_key_lost(store, ACTOR, "K-MASTER", reported_on="2023-01-05")
    assert len(lost["rekey_job_ids"]) == 2
    due = keys.keys_due(store, as_of="2023-01-20")
    assert len(due["open_rekeys"]) == 2
    assert all(j["days_overdue"] > 0 for j in due["open_rekeys"])


def test_rekey_blocked_while_old_key_issued() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store)
    keys.create_key(store, ACTOR, code="K-PLANT-2", lock_code="PLANT-DOOR")
    keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-2",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-02-01",
    )
    job = keys.open_rekey(
        store,
        ACTOR,
        "PLANT-DOOR",
        reason="staff-departure",
        opened_on="2023-01-03",
    )
    with pytest.raises(ConflictError) as exc:
        keys.complete_rekey(
            store,
            ACTOR,
            int(job["id"]),
            completed_by="locksmith",
            completed_on="2023-01-04",
        )
    assert exc.value.code == "keys_still_issued"
    keys.return_key(store, ACTOR, "K-PLANT-2", returned_on="2023-01-04")
    done = keys.complete_rekey(
        store,
        ACTOR,
        int(job["id"]),
        completed_by="locksmith",
        completed_on="2023-01-05",
    )
    assert done["status"] == "completed"


def test_scheduled_rekey_can_cancel() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    job = keys.open_rekey(
        store,
        ACTOR,
        "PLANT-DOOR",
        reason="scheduled",
        opened_on="2023-01-01",
    )
    assert keys.get_lock(store, "PLANT-DOOR")["status"] == "rekey-required"
    cancelled = keys.cancel_rekey(
        store, ACTOR, int(job["id"]), reason="deferred to refit"
    )
    assert cancelled["status"] == "cancelled"
    assert keys.get_lock(store, "PLANT-DOOR")["status"] == "in-service"
    with pytest.raises(ValidationError):
        keys.set_lock_status(store, ACTOR, "PLANT-DOOR", status="rekey-required")


def test_cabinet_audit_names_missing_and_unexpected() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store)
    keys.create_key(store, ACTOR, code="K-PLANT-2", lock_code="PLANT-DOOR")
    keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-2",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-02-01",
    )
    bad = keys.record_audit(
        store,
        ACTOR,
        auditor="MAX",
        zone_code="PLANT",
        found_key_codes="K-PLANT-2",
        audited_on="2023-01-10",
    )
    assert bad["verdict"] == "fail"
    assert bad["missing_keys"] == "K-PLANT-1"
    assert bad["unexpected_keys"] == "K-PLANT-2"
    good = keys.record_audit(
        store,
        ACTOR,
        auditor="MAX",
        zone_code="PLANT",
        found_key_codes="K-PLANT-1",
        audited_on="2023-01-11",
    )
    assert good["verdict"] == "pass"
    assert keys.get_zone(store, "PLANT")["last_audit_verdict"] == "pass"
    assert len(keys.list_audits(store, zone_code="PLANT")) == 2


def test_zone_retire_and_report() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    make_keeper(store)
    keys.issue_key(
        store,
        ACTOR,
        "K-PLANT-1",
        keeper_code="ANA",
        issued_on="2023-01-01",
        due_on="2023-02-01",
    )
    with pytest.raises(ConflictError):
        keys.set_zone_status(store, ACTOR, "PLANT", status="retired")
    keys.return_key(store, ACTOR, "K-PLANT-1", returned_on="2023-01-20")
    retired = keys.set_zone_status(store, ACTOR, "PLANT", status="retired")
    assert retired["status"] == "retired"
    report = keys.keys_report(store, as_of="2023-02-01")
    assert report["locks"] == 1
    assert report["keys_by_status"]["in-cabinet"] == 1
    assert report["keys_by_level"]["change"] == 1
    due = keys.keys_due(store, as_of="2023-02-01")
    assert due["audits_due"] == []  # retired zones need no audit


def test_audit_due_for_restricted_zone() -> None:
    store = make_store()
    seed_zone_lock_key(store)
    due = keys.keys_due(store, as_of="2023-02-01")
    assert [a["zone_code"] for a in due["audits_due"]] == ["PLANT"]
    keys.record_audit(
        store,
        ACTOR,
        auditor="MAX",
        zone_code="PLANT",
        found_key_codes="K-PLANT-1",
        audited_on="2023-02-01",
    )
    due = keys.keys_due(store, as_of="2023-02-15")
    assert due["audits_due"] == []
