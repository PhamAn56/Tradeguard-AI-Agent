"""REL-H2: human feedback -> experience memory over the API, and controller-only revoke."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.core.redaction import redact_obj  # noqa: E402
from app.domain.trust_boundary import strip_server_fields_for_client  # noqa: E402
from app.memory import experience  # noqa: E402
from app.repositories.store import RunStore  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
TENANT = "t-harbourline"
NOTE = "Call back on the master number before trusting a bank change."
CONTROLLER = {"X-Role": "controller"}


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "mem.sqlite")


@pytest.fixture
def client(db):
    return TestClient(create_app(db))


@pytest.fixture
def rid(client):
    p = strip_server_fields_for_client(
        json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    return client.post("/api/runs/json", json=p).json()["run_id"]


def send(client, rid, headers=None, **over):
    body = {"finding_id": "PAY-002", "verdict": "true_positive", "note": NOTE, "reviewer": "AP Linh", **over}
    return client.post(f"/api/runs/{rid}/feedback", json=body, headers=headers or {"X-Role": "ap"})


def revoke(client, rid, mem_id, headers=None, **over):
    body = {"reason": "wrong supplier", "reviewer": "Ctrl Hoa", **over}
    return client.post(f"/api/runs/{rid}/memory/{mem_id}/revoke", json=body, headers=headers or CONTROLLER)


def stored(client):
    return experience.list_all(client.app.state.store, TENANT)


def test_feedback_with_full_provenance_becomes_a_durable_lesson(client, rid, db):
    r = send(client, rid)
    assert r.status_code == 200
    mem = r.json()["memory"]
    assert mem["saved"] is True
    # second connection = what survives a restart
    lessons = experience.list_all(RunStore(db), TENANT)
    assert [m["mem_id"] for m in lessons] == [mem["mem_id"]]
    m = lessons[0]
    assert (m["rule_id"], m["lesson"], m["verdict"]) == ("PAY-002", NOTE, "true_positive")
    prov = m["provenance"]
    assert (prov["run_id"], prov["feedback_seq"], prov["role"], prov["actor_id"]) == (rid, r.json()["seq"], "ap", "ap linh")
    assert prov["context_hash"] == r.json()["context_hash"] != ""


@pytest.mark.parametrize("over,headers", [
    ({"note": ""}, None),                                          # nothing to learn
    ({"note": "account 0071 2345 6789 is fine"}, None),            # account-like text
    ({"note": "x" * 501}, None),                                   # over the lesson limit
    ({"finding_id": "GENERAL"}, None),                             # not a finding of this run
    ({}, {"X-Unused": "1"}),                                       # legacy caller without a role
])
def test_incomplete_provenance_keeps_feedback_but_writes_no_lesson(client, rid, over, headers):
    r = send(client, rid, headers, **over)
    assert r.status_code == 200
    assert r.json()["memory"]["saved"] is False and r.json()["memory"]["reason"]
    assert stored(client) == []
    assert len(client.get(f"/api/runs/{rid}/harness").json()["review_feedback"]) == 1


def test_agent_cannot_write_memory_through_feedback(client, rid):
    assert send(client, rid, {"X-Principal-Type": "agent"}).status_code == 403
    assert stored(client) == []


def test_only_controller_can_revoke_and_denials_are_audited(client, rid):
    mem_id = send(client, rid).json()["memory"]["mem_id"]
    for headers in ({"X-Role": "ap"}, {"X-Role": "finance_manager"}, {"X-Role": "cfo"},
                    {"X-Principal-Type": "agent"}, {"X-Unused": "1"}):
        assert revoke(client, rid, mem_id, headers).status_code == 403, headers
    assert stored(client)[0]["status"] == "active"

    r = revoke(client, rid, mem_id)
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    m = stored(client)[0]
    assert (m["revoked_by"], m["revoke_reason"]) == ("ctrl hoa", "wrong supplier")
    assert experience.recall(client.app.state.store, TENANT, m["supplier_id"])["l1"] == []

    events = [e for e in client.get(f"/api/runs/{rid}/harness").json()["harness_audit"]
              if e["event_type"] == "memory_revoke"]
    assert [e["allowed"] for e in events] == [False] * 5 + [True]


def test_revoke_validates_target_and_input(client, rid):
    mem_id = send(client, rid).json()["memory"]["mem_id"]
    assert revoke(client, rid, "MEM-nope").status_code == 404
    assert revoke(client, "no-such-run", mem_id).status_code == 404
    assert revoke(client, rid, mem_id, {**CONTROLLER, "X-Tenant-Id": "t-other"}).status_code == 404
    assert revoke(client, rid, mem_id, reason=" ").status_code == 400
    assert revoke(client, rid, mem_id, reviewer="").status_code == 400
    assert stored(client)[0]["status"] == "active"

    assert revoke(client, rid, mem_id).status_code == 200
    # a second revoke must not overwrite who revoked it first
    assert revoke(client, rid, mem_id, reviewer="Someone Else").status_code == 409
    assert stored(client)[0]["revoked_by"] == "ctrl hoa"


def test_all_digit_memory_id_is_not_mistaken_for_an_account_number():
    assert redact_obj({"mem_id": "MEM-1234567890"}) == {"mem_id": "MEM-1234567890"}


def test_run_detail_lists_supplier_lessons_so_they_can_be_revoked(client, rid):
    mem_id = send(client, rid).json()["memory"]["mem_id"]
    listed = client.get(f"/api/runs/{rid}").json()["experience_memory"]
    assert [(m["mem_id"], m["status"]) for m in listed] == [(mem_id, "active")]


def test_memory_table_survives_a_rolled_back_transaction():
    store = RunStore()
    with pytest.raises(RuntimeError), store.review_transaction("x", TENANT):
        experience.list_all(store, TENANT)
        raise RuntimeError("later validation error")
    assert experience.list_all(store, TENANT) == []
