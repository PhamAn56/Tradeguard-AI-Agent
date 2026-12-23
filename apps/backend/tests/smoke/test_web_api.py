"""G01/G02 API + review rules (server-side, not just hidden buttons)."""

import json
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.domain.trust_boundary import strip_server_fields_for_client  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


def _client_fixture(name: str) -> dict:
    return strip_server_fields_for_client(json.loads((FIX / name).read_text(encoding="utf-8")))


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "t.sqlite")))


def upload(client, name, **params):
    data = json.dumps(_client_fixture(name)).encode("utf-8")
    return client.post("/api/runs", files={"file": (name, data, "application/json")}, params=params)


def test_upload_and_list(client):
    for n in ("case1_clean.json", "case2_mismatch.json", "case3_beneficiary_change.json"):
        assert upload(client, n).status_code == 200
    txs = client.get("/api/transactions").json()
    assert {t["transaction_id"]: t["decision"] for t in txs} == {
        "TX-2026-0001": "ready_for_approval", "TX-2026-0002": "blocked", "TX-2026-0003": "blocked"}


def test_detail_has_docs_and_masks_accounts(client):
    rid = upload(client, "case3_beneficiary_change.json").json()["run_id"]
    d = client.get(f"/api/runs/{rid}").json()
    assert {x["key"] for x in d["docs"]} >= {"po", "invoice", "payment_instruction"}
    body = json.dumps(d)
    assert "19035566778899" not in body and "0071001234567" not in body
    pi = next(x for x in d["docs"] if x["key"] == "payment_instruction")
    assert pi["account_number"]["value"].endswith("8899")
    assert len(d["checklist"]) == 7 and d["approval"]["can_approve"] is False


def test_rejects_non_json_and_wrong_tenant(client):
    r = client.post("/api/runs", files={"file": ("inv.pdf", b"%PDF-1.4", "application/pdf")})
    assert r.status_code == 415
    r = client.post("/api/runs", files={"file": ("x.json", (FIX / "case1_clean.json").read_bytes(), "application/json")},
                    headers={"X-Tenant-Id": "t-other"})
    assert r.status_code == 403


def test_other_tenant_cannot_read_run(client):
    rid = upload(client, "case1_clean.json").json()["run_id"]
    assert client.get(f"/api/runs/{rid}", headers={"X-Tenant-Id": "t-other"}).status_code == 404


def test_cannot_approve_blocked_even_via_api(client):
    rid = upload(client, "case2_mismatch.json").json()["run_id"]
    r = client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "ap"})
    assert r.status_code == 409 and r.json()["code"] == "blocked"


def test_approve_clean(client):
    rid = upload(client, "case1_clean.json").json()["run_id"]
    r = client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "AP Lead"})
    assert r.status_code == 200
    d = client.get(f"/api/runs/{rid}").json()
    assert d["status"] == "approved" and d["approval"]["approval_valid"]
    # cannot review twice
    r = client.post(f"/api/runs/{rid}/review", json={"action": "reject", "reviewer": "x", "note": "y"})
    assert r.status_code == 409


def test_needs_review_requires_ack_and_note(client):
    p = _client_fixture("case1_clean.json")
    p["transaction_id"] = "TX-REVIEW"
    p["bill_of_lading"]["is_draft"] = True
    rid = client.post("/api/runs/json", json=p).json()["run_id"]
    d = client.get(f"/api/runs/{rid}").json()
    assert d["decision"]["status"] == "needs_review"
    keys = d["approval"]["requires_ack"]
    # acknowledging is not waiving: without a controller waiver nobody approves, role header or not
    r = client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "a", "acknowledged": keys, "note": "ok"})
    assert r.status_code == 409 and r.json()["code"] == "needs_waiver"
    for k in keys:
        assert client.post(f"/api/runs/{rid}/waivers", headers={"X-Role": "controller"}, json={
            "finding_key": k, "reason": "contract allows draft B/L", "evidence_ref": "contract:7", "reviewer": "ctl"}).status_code == 200
    assert client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "a"}).json()["code"] == "unacknowledged"
    assert client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "a",
                                                         "acknowledged": keys}).json()["code"] == "missing_note"
    r = client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "a", "acknowledged": keys,
                                                     "note": "Contract allows payment against draft B/L"})
    assert r.status_code == 200


def test_checklist_does_not_replace_a_waiver(client):
    """The checklist_open refusal itself is covered in test_review_s2 (AC-05)."""
    p = _client_fixture("case1_clean.json")
    p["transaction_id"] = "TX-NAME"
    p["payment_instruction"]["beneficiary_name"]["value"] = "An Phu Garments"  # similar, not identical
    rid = client.post("/api/runs/json", json=p).json()["run_id"]
    d = client.get(f"/api/runs/{rid}").json()
    assert d["decision"]["status"] == "needs_review" and d["checklist"]
    body = {"action": "approve", "reviewer": "a", "acknowledged": d["approval"]["requires_ack"], "note": "ok"}
    assert client.post(f"/api/runs/{rid}/review", json=body).json()["code"] == "needs_waiver"
    assert client.post(f"/api/runs/{rid}/checklist/0", json={"done": True}).status_code == 400  # who?
    for i in range(len(d["checklist"])):
        assert client.post(f"/api/runs/{rid}/checklist/{i}", json={"done": True, "by": "Thanh"}).status_code == 200
    # PAY-003 (similar beneficiary name) is not waivable: a corrected document is the only way forward
    r = client.post(f"/api/runs/{rid}/review", json=body)
    assert r.status_code == 409 and r.json()["code"] == "needs_waiver"


def test_request_fix_then_revision_supersedes_and_voids(client):
    rid = upload(client, "case2_mismatch.json").json()["run_id"]
    r = client.post(f"/api/runs/{rid}/review", json={"action": "request_fix", "reviewer": "AP",
                                                     "note": "Re-issue invoice at PO price; fix B/L packages"})
    assert r.status_code == 200
    # wrong transaction as revision
    assert upload(client, "case1_clean.json", revision_of="TX-2026-0002").status_code == 400
    new = upload(client, "case2_mismatch_revised.json", revision_of="TX-2026-0002").json()
    assert new["supersedes"] == rid and new["decision"] == "ready_for_approval"
    old = client.get(f"/api/runs/{rid}").json()
    assert old["status"] == "superseded" and old["approval"]["can_review"] is False
    r = client.post(f"/api/runs/{rid}/review", json={"action": "approve", "reviewer": "a"})
    assert r.json()["code"] == "superseded"
    d = client.get(f"/api/runs/{new['run_id']}").json()
    assert len(d["history"]) == 2 and d["changed_docs"] == ["doc-bl-2611", "doc-inv-2611"]


def test_report_and_seed(client):
    assert len(client.post("/api/demo/seed").json()) == 3
    rid = client.get("/api/transactions").json()[0]["run_id"]
    r = client.get(f"/api/runs/{rid}/report")
    assert r.status_code == 200 and "no payment was made" in r.text
    assert client.get("/api/demo/fixtures/case2_mismatch_revised.json").status_code == 200
    assert client.get("/api/demo/fixtures/..%2Fpyproject.toml").status_code == 404


def test_resolution_tasks_and_drafts(client):
    rid = upload(client, "case3_beneficiary_change.json").json()["run_id"]
    d = client.get(f"/api/runs/{rid}").json()
    res = d["resolution"]
    assert {t["rule_id"] for t in res["tasks"]} == {"PAY-002", "PAY-004", "PAY-007"}
    call = next(x for x in res["drafts"] if x["recipient"] == "callback")
    assert "vendor master" in call["body"] and "not any number in the email" in call["body"]
    assert "19035566778899" not in json.dumps(res)
    tid = res["tasks"][0]["task_id"]
    # critical cannot be waived
    r = client.post(f"/api/runs/{rid}/tasks/{tid}", json={"status": "waived", "note": "ok", "by": "a"})
    assert r.status_code == 409
    assert client.post(f"/api/runs/{rid}/tasks/{tid}", json={"status": "requested", "by": "Thanh"}).status_code == 200
    d = client.get(f"/api/runs/{rid}").json()
    assert d["resolution"]["tasks"][0]["status"] == "requested"


def test_document_mismatch_draft_goes_to_supplier_and_forwarder(client):
    rid = upload(client, "case2_mismatch.json").json()["run_id"]
    drafts = client.get(f"/api/runs/{rid}").json()["resolution"]["drafts"]
    by = {x["recipient"]: x for x in drafts}
    assert "5.95" in by["supplier"]["body"] and "5.75" in by["supplier"]["body"]
    assert "118" in by["forwarder"]["body"] and "doc-bl-2611" in by["forwarder"]["body"]


def test_waive_major_requires_note(client):
    p = _client_fixture("case1_clean.json")
    p["transaction_id"] = "TX-W"
    p["bill_of_lading"]["packages"]["value"] = 119
    rid = client.post("/api/runs/json", json=p).json()["run_id"]
    tid = client.get(f"/api/runs/{rid}").json()["resolution"]["tasks"][0]["task_id"]
    assert client.post(f"/api/runs/{rid}/tasks/{tid}", json={"status": "waived", "by": "a"}).status_code == 400
    assert client.post(f"/api/runs/{rid}/tasks/{tid}", json={"status": "waived", "by": "a",
                                                             "note": "Carrier confirmed 120 by email"}).status_code == 200
