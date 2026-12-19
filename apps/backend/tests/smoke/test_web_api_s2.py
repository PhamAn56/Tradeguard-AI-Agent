"""Scope S2 REST API integration tests for web.py (AC-05..AC-12, AC-15)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.core.config import ConfigError, load_approval_policy, load_harness_config  # noqa: E402
from app.domain.trust_boundary import strip_server_fields_for_client  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
TENANT = "t-harbourline"

STRICT_TOKENS = {
    "tok-ap-1": {
        "tenant_id": TENANT,
        "principal_id": "ap.linh",
        "principal_type": "human",
        "role": "ap",
    },
    "tok-fm-1": {
        "tenant_id": TENANT,
        "principal_id": "fm.minh",
        "principal_type": "human",
        "role": "finance_manager",
    },
    "tok-cfo-1": {
        "tenant_id": TENANT,
        "principal_id": "cfo.lan",
        "principal_type": "human",
        "role": "cfo",
    },
    "tok-ctrl-1": {
        "tenant_id": TENANT,
        "principal_id": "ctrl.hoa",
        "principal_type": "human",
        "role": "controller",
    },
    "tok-agent-1": {
        "tenant_id": TENANT,
        "principal_id": "agent.tg",
        "principal_type": "agent",
        "role": None,
    },
    "tok-other-tenant": {
        "tenant_id": "t-other",
        "principal_id": "fm.other",
        "principal_type": "human",
        "role": "finance_manager",
    },
}


def _clean_payload(tx_id: str = "TX-S2-001", multiplier: int = 1, currency: str = "USD") -> dict:
    """Build a clean READY payload by scaling all prices/totals by an exact integer multiplier."""
    p = json.loads((FIX / "case1_clean.json").read_text(encoding="utf-8"))
    p["transaction_id"] = tx_id
    p["po"]["currency"]["value"] = currency
    p["invoice"]["currency"]["value"] = currency
    p["payment_instruction"]["currency"]["value"] = currency
    p["verified_beneficiary"]["currency"] = currency

    if multiplier != 1:
        for doc_key in ("po", "invoice"):
            for line in p[doc_key]["lines"]:
                line["unit_price"]["value"] = f"{float(line['unit_price']['value']) * multiplier:.2f}"
                line["amount"]["value"] = f"{float(line['amount']['value']) * multiplier:.2f}"
            p[doc_key]["total"]["value"] = f"{float(p[doc_key]['total']['value']) * multiplier:.2f}"
        p["payment_instruction"]["amount"]["value"] = (
            f"{float(p['payment_instruction']['amount']['value']) * multiplier:.2f}"
        )
    # Trusted master/approval data comes from the server (S1 Trusted Boundary), never the client.
    return strip_server_fields_for_client(p)


@pytest.fixture
def demo_client(tmp_path):
    app = create_app(str(tmp_path / "demo.sqlite"))
    return TestClient(app)


@pytest.fixture
def strict_client(tmp_path, monkeypatch):
    monkeypatch.setenv("TG_AUTH_MODE", "strict")
    monkeypatch.setenv("TG_AUTH_TOKENS_JSON", json.dumps(STRICT_TOKENS))
    app = create_app(str(tmp_path / "strict.sqlite"))
    return TestClient(app)


# ---------------------------------------------------------------------------
# AC-10: Fail-closed config loading in create_app
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-10"])
def test_create_app_fails_closed_on_missing_or_corrupt_config(_ac, tmp_path, monkeypatch):
    bad_dir = tmp_path / "missing_configs"
    bad_dir.mkdir()
    monkeypatch.setenv("TG_CONFIGS_DIR", str(bad_dir))
    with pytest.raises(ConfigError):
        create_app(str(tmp_path / "fail.sqlite"))

    # Corrupt JSON in harness.json
    (bad_dir / "harness.json").write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(ConfigError):
        create_app(str(tmp_path / "fail2.sqlite"))


# ---------------------------------------------------------------------------
# AC-06: Strict mode sensitive reads, demo seed block, agent block, RBAC 403
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_strict_mode_blocks_unauthenticated_and_cross_tenant_reads_and_seed(_ac, strict_client):
    # Seed is always 403 in strict mode
    assert strict_client.post("/api/demo/seed").status_code == 403
    assert strict_client.post(
        "/api/demo/seed",
        headers={"X-Auth-Token": "tok-fm-1", "X-Role": "finance_manager"},
    ).status_code == 403

    # Upload a run with valid token
    fm_headers = {"X-Auth-Token": "tok-fm-1", "X-Role": "finance_manager", "X-Tenant-Id": TENANT}
    r = strict_client.post("/api/runs/json", json=_clean_payload("TX-STRICT-1"), headers=fm_headers)
    assert r.status_code == 200
    rid = r.json()["run_id"]

    # Unauthenticated GETs must return 403 in strict mode
    for path in (
        "/api/transactions",
        f"/api/runs/{rid}",
        f"/api/runs/{rid}/harness",
        f"/api/runs/{rid}/report",
        "/api/files/" + "a" * 64,
        "/api/jobs/job-missing",
    ):
        assert strict_client.get(path).status_code == 403, f"Expected 403 without token on {path}"

    # Cross-tenant token must return 403 on TENANT reads
    other_headers = {"X-Auth-Token": "tok-other-tenant", "X-Tenant-Id": TENANT}
    for path in (
        "/api/transactions",
        f"/api/runs/{rid}",
        f"/api/runs/{rid}/harness",
        f"/api/runs/{rid}/report",
        "/api/files/" + "a" * 64,
        "/api/jobs/job-missing",
    ):
        assert strict_client.get(path, headers=other_headers).status_code == 403

    # Valid token (Bearer or X-Auth-Token) succeeds
    bearer_headers = {"Authorization": "Bearer tok-fm-1", "X-Tenant-Id": TENANT}
    assert strict_client.get("/api/transactions", headers=bearer_headers).status_code == 200
    assert strict_client.get(f"/api/runs/{rid}", headers=bearer_headers).status_code == 200
    assert strict_client.get(f"/api/runs/{rid}/harness", headers=bearer_headers).status_code == 200
    assert strict_client.get(f"/api/runs/{rid}/report", headers=bearer_headers).status_code == 200


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_agent_principal_forbidden_on_all_human_action_endpoints(_ac, demo_client):
    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    rid = demo_client.post("/api/runs/json", json=p).json()["run_id"]
    detail = demo_client.get(f"/api/runs/{rid}").json()
    task_id = detail["resolution"]["tasks"][0]["task_id"]

    agent_headers = {"X-Principal-Type": "agent"}
    assert demo_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "agent-bot"},
        headers=agent_headers,
    ).status_code == 403
    assert demo_client.post(
        f"/api/runs/{rid}/confirm-trusted-data",
        json={"field_name": "account_number", "reason": "ok", "evidence_ref": "cb-1"},
        headers=agent_headers,
    ).status_code == 403
    assert demo_client.post(
        f"/api/runs/{rid}/feedback",
        json={"finding_id": "PAY-002", "verdict": "false_positive", "note": "ignore"},
        headers=agent_headers,
    ).status_code == 403
    assert demo_client.post(
        f"/api/runs/{rid}/tasks/{task_id}",
        json={"status": "requested", "by": "agent-bot"},
        headers=agent_headers,
    ).status_code == 403
    assert demo_client.post(
        f"/api/runs/{rid}/checklist/0",
        json={"done": True, "by": "agent-bot"},
        headers=agent_headers,
    ).status_code == 403

    # Denied attempts are recorded in harness_audit
    harness_resp = demo_client.get(f"/api/runs/{rid}/harness").json()
    assert harness_resp["blocked_calls"] >= 3


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_rbac_roles_enforced_in_demo_when_role_header_present(_ac, demo_client):
    rid = demo_client.post("/api/runs/json", json=_clean_payload("TX-RBAC-1", multiplier=1)).json()["run_id"]

    # AP and Controller cannot approve
    for role in ("ap", "controller"):
        r = demo_client.post(
            f"/api/runs/{rid}/review",
            json={"action": "approve", "reviewer": f"{role}-user"},
            headers={"X-Role": role},
        )
        assert r.status_code == 403

    # Finance Manager can approve <= 50,000 USD in 1 step
    r = demo_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "FM Alice"},
        headers={"X-Role": "finance_manager"},
    )
    assert r.status_code == 200
    assert r.json()["approval_status"] == "approved"


# ---------------------------------------------------------------------------
# AC-05: Blocked / Needs Review readiness & checklist/ack/note enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-05"])
def test_blocked_and_needs_review_approval_guards_with_rbac(_ac, demo_client):
    # Blocked run cannot be approved even by CFO
    blocked_payload = strip_server_fields_for_client(json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8")))
    rid_blocked = demo_client.post("/api/runs/json", json=blocked_payload).json()["run_id"]
    r = demo_client.post(
        f"/api/runs/{rid_blocked}/review",
        json={"action": "approve", "reviewer": "CFO Lan"},
        headers={"X-Role": "cfo"},
    )
    assert r.status_code == 409
    assert r.json()["code"] == "blocked"

    # Needs review requires ack + note
    nr_payload = _clean_payload("TX-NR-S2", multiplier=1)
    nr_payload["bill_of_lading"]["is_draft"] = True
    rid_nr = demo_client.post("/api/runs/json", json=nr_payload).json()["run_id"]
    detail = demo_client.get(f"/api/runs/{rid_nr}", headers={"X-Role": "finance_manager"}).json()
    assert detail["readiness_status"] == "NEEDS_REVIEW"
    assert detail["execution_status"] == "completed"
    assert detail["approval_status"] == "pending"

    r_no_ack = demo_client.post(
        f"/api/runs/{rid_nr}/review",
        json={"action": "approve", "reviewer": "FM Minh"},
        headers={"X-Role": "finance_manager"},
    )
    # P0-A: ack + note is not a waiver (RULE-031); NEEDS_REVIEW needs a separate, valid waiver
    assert r_no_ack.status_code == 409 and r_no_ack.json()["code"] == "needs_waiver"
    keys = detail["approval"]["requires_ack"]
    assert detail["approval"]["can_approve"] is False and detail["approval"]["block_reason"] == "needs_waiver"
    r_ack = demo_client.post(
        f"/api/runs/{rid_nr}/review",
        json={"action": "approve", "reviewer": "FM Minh", "note": "ok", "acknowledged": keys},
        headers={"X-Role": "finance_manager"},
    )
    assert r_ack.status_code == 409 and r_ack.json()["code"] == "needs_waiver"

    waiver = {"finding_key": keys[0], "reason": "draft B/L accepted per bank", "evidence_ref": "email-123",
              "reviewer": "Ctrl Hoa"}
    # approvers cannot waive (separation of duties), agents cannot, legacy (no role) cannot
    assert demo_client.post(f"/api/runs/{rid_nr}/waivers", json=waiver,
                            headers={"X-Role": "finance_manager"}).status_code == 403
    assert demo_client.post(f"/api/runs/{rid_nr}/waivers", json=waiver,
                            headers={"X-Principal-Type": "agent"}).status_code == 403
    assert demo_client.post(f"/api/runs/{rid_nr}/waivers", json=waiver).status_code == 403
    assert demo_client.post(f"/api/runs/{rid_nr}/waivers", json={**waiver, "evidence_ref": ""},
                            headers={"X-Role": "controller"}).json()["code"] == "missing_evidence"
    for k in keys:
        r_w = demo_client.post(f"/api/runs/{rid_nr}/waivers", json={**waiver, "finding_key": k},
                               headers={"X-Role": "controller"})
        assert r_w.status_code == 200, r_w.json()
        assert r_w.json()["context_hash"] == detail["context_hash"]

    detail = demo_client.get(f"/api/runs/{rid_nr}", headers={"X-Role": "finance_manager"}).json()
    assert detail["approval"]["can_approve"] is True
    assert len(detail["waivers"]) == len(keys)
    r_ok = demo_client.post(
        f"/api/runs/{rid_nr}/review",
        json={"action": "approve", "reviewer": "FM Minh", "note": "waived by controller", "acknowledged": keys},
        headers={"X-Role": "finance_manager"},
    )
    assert r_ok.status_code == 200, r_ok.json()


# ---------------------------------------------------------------------------
# AC-11: Two-level maker-checker approval (> 50,000 USD) over HTTP
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_two_level_maker_checker_approval_via_http(_ac, strict_client):
    fm_headers = {"X-Auth-Token": "tok-fm-1", "X-Role": "finance_manager", "X-Tenant-Id": TENANT}
    cfo_headers = {"X-Auth-Token": "tok-cfo-1", "X-Role": "cfo", "X-Tenant-Id": TENANT}

    r = strict_client.post(
        "/api/runs/json",
        json=_clean_payload("TX-HIGH-1", multiplier=5),
        headers=fm_headers,
    )
    assert r.status_code == 200
    rid = r.json()["run_id"]

    # Transactions list exposes separated statuses & requires_two_level
    txs = strict_client.get("/api/transactions", headers=fm_headers).json()
    tx = next(t for t in txs if t["run_id"] == rid)
    assert tx["readiness_status"] == "READY"
    assert tx["execution_status"] == "completed"
    assert tx["approval_status"] == "pending"
    assert tx["requires_two_level"] is True
    assert tx["snapshot_changed"] is False

    # Step 1 by Finance Manager -> pending_second_approval
    step1 = strict_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "FM Minh", "note": "step 1 ok"},
        headers=fm_headers,
    )
    assert step1.status_code == 200
    assert step1.json()["approval_status"] == "pending_second_approval"
    assert step1.json()["step_no"] == 1

    # Step 2 by Finance Manager (not CFO) -> 403
    bad_step2 = strict_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "FM Minh", "note": "try step 2"},
        headers=fm_headers,
    )
    assert bad_step2.status_code == 403

    # Step 2 by CFO (distinct actor from token) -> approved
    step2 = strict_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "CFO Lan", "note": "step 2 ok"},
        headers=cfo_headers,
    )
    assert step2.status_code == 200
    assert step2.json()["approval_status"] == "approved"
    assert step2.json()["step_no"] == 2

    detail = strict_client.get(f"/api/runs/{rid}", headers=cfo_headers).json()
    assert detail["approval_status"] == "approved"
    assert detail["readiness_status"] == "READY"
    assert len(detail["approval"]["approval_steps"]) == 2


# ---------------------------------------------------------------------------
# AC-07: Snapshot change invalidates prior approval
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-07"])
def test_snapshot_change_invalidates_prior_approval_over_http(_ac, demo_client):
    p = _clean_payload("TX-SNAP-1", multiplier=5)
    rid = demo_client.post("/api/runs/json", json=p).json()["run_id"]

    # Step 1 approval
    r1 = demo_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "FM Minh"},
        headers={"X-Role": "finance_manager"},
    )
    assert r1.status_code == 200
    assert r1.json()["approval_status"] == "pending_second_approval"

    # Mutate stored snapshot context_hash to simulate underlying data change
    store = demo_client.app.state.store
    st = store.load(rid, TENANT)
    st["context_hash"] = "deadbeef" * 8
    store.save(st)

    detail = demo_client.get(f"/api/runs/{rid}").json()
    assert detail["snapshot_changed"] is True
    assert detail["approval"]["snapshot_changed"] is True
    assert detail["approval_status"] == "invalidated_snapshot_changed"

    # Next approval must start over at step 1 (not finalize as step 2)
    r2 = demo_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "CFO Lan"},
        headers={"X-Role": "cfo"},
    )
    assert r2.status_code == 200
    assert r2.json()["step_no"] == 1
    assert r2.json()["approval_status"] == "pending_second_approval"


# ---------------------------------------------------------------------------
# AC-09: Trusted data confirmation restricted to controller
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-09"])
def test_confirm_trusted_data_endpoint_controller_only(_ac, demo_client):
    rid = demo_client.post("/api/runs/json", json=_clean_payload("TX-CTRL-1")).json()["run_id"]
    body = {
        "field_name": "account_number",
        "reason": "Verified via bank callback",
        "evidence_ref": "CALL-2026-099",
        "reviewer": "Controller Hoa",
    }

    for bad_headers in (
        {"X-Principal-Type": "agent"},
        {"X-Role": "ap"},
        {"X-Role": "finance_manager"},
        {"X-Role": "cfo"},
        {},  # legacy bypass must NOT allow trusted data confirmation
    ):
        r = demo_client.post(f"/api/runs/{rid}/confirm-trusted-data", json=body, headers=bad_headers)
        assert r.status_code == 403, f"Expected 403 for headers {bad_headers}"

    ok = demo_client.post(
        f"/api/runs/{rid}/confirm-trusted-data",
        json=body,
        headers={"X-Role": "controller"},
    )
    assert ok.status_code == 200
    assert ok.json()["field_name"] == "account_number"
    assert ok.json()["role"] == "controller"

    h = demo_client.get(f"/api/runs/{rid}/harness").json()
    assert len(h["trusted_confirmations"]) == 1
    assert h["trusted_confirmations"][0]["evidence_ref"] == "CALL-2026-099"


# ---------------------------------------------------------------------------
# AC-12: Human feedback endpoint (allows human roles, blocks agent)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-12"])
def test_feedback_endpoint_allows_human_and_blocks_agent(_ac, demo_client):
    rid = demo_client.post("/api/runs/json", json=_clean_payload("TX-FB-1")).json()["run_id"]
    body = {
        "finding_id": "DOC-001",
        "verdict": "false_positive",
        "note": "Rounding difference accepted",
        "reviewer": "AP Linh",
    }

    r_agent = demo_client.post(
        f"/api/runs/{rid}/feedback",
        json=body,
        headers={"X-Principal-Type": "agent"},
    )
    assert r_agent.status_code == 403

    r_ok = demo_client.post(
        f"/api/runs/{rid}/feedback",
        json=body,
        headers={"X-Role": "ap"},
    )
    assert r_ok.status_code == 200
    rec = r_ok.json()
    assert rec["finding_id"] == "DOC-001"
    assert rec["verdict"] == "false_positive"
    assert rec["context_hash"]

    h = demo_client.get(f"/api/runs/{rid}/harness").json()
    assert len(h["review_feedback"]) == 1
    assert h["review_feedback"][0]["finding_id"] == "DOC-001"


# ---------------------------------------------------------------------------
# AC-08: Comprehensive redaction across detail, supporting_docs, trace, harness, report & /api/config/ui
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_redaction_across_detail_supporting_docs_trace_harness_report_and_config_ui(
    _ac, demo_client
):
    secret_tok = "sk-live-secret99887766"
    raw_iban = "DE89370400440532013000"
    raw_acct = "19035566778899"

    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    p["transaction_id"] = "TX-REDACT-S2"
    p["supporting_docs"] = [
        {
            "doc_id": f"doc-sup-IBAN-{raw_iban}",
            "tenant_id": TENANT,
            "doc_type": "OTHER",
        }
    ]
    rid = demo_client.post("/api/runs/json", json=p).json()["run_id"]

    # Inject sensitive supporting_docs fields, trace, and feedback to verify full output redaction
    store = demo_client.app.state.store
    st = store.load(rid, TENANT)
    st["context"]["supporting_docs"] = [
        {
            "doc_id": "doc-sup-1",
            "tenant_id": TENANT,
            "doc_type": "OTHER",
            "account_number": raw_acct,
            "body": f"Please wire to IBAN {raw_iban} with api_key={secret_tok}",
        }
    ]
    with store._tx():
        store._x("UPDATE runs SET state_json=? WHERE run_id=?", (json.dumps(st, default=str), rid))
    store.add_step(rid, "manual_note", True, detail=f"Checked IBAN {raw_iban} Bearer {secret_tok}")
    demo_client.post(
        f"/api/runs/{rid}/feedback",
        json={
            "finding_id": "PAY-002",
            "verdict": "true_positive",
            "note": f"Account {raw_acct} token={secret_tok}",
            "reviewer": "AP Linh",
        },
        headers={"X-Role": "ap"},
    )

    detail = demo_client.get(f"/api/runs/{rid}").json()
    harness = demo_client.get(f"/api/runs/{rid}/harness").json()
    report_html = demo_client.get(f"/api/runs/{rid}/report").text
    ui_cfg = demo_client.get("/api/config/ui").json()

    combined = json.dumps(detail) + json.dumps(harness) + report_html
    assert raw_acct not in combined
    assert raw_iban not in combined
    assert secret_tok not in combined
    assert "****8899" in combined
    assert "****3000" in combined
    assert "[REDACTED]" in combined

    # /api/config/ui exposes roles, limits, budget, and NEVER any auth token/secret
    assert ui_cfg["auth_mode"] == "demo"
    assert ui_cfg["single_approval_limit_usd"] == 50000.0
    assert set(ui_cfg["roles"].keys()) >= {"ap", "finance_manager", "cfo", "controller"}
    assert "harness_budget" in ui_cfg
    ui_cfg_dump = json.dumps(ui_cfg).lower()
    assert "strict_tokens" not in ui_cfg_dump
    assert "auth_token" not in ui_cfg_dump
    assert "secret" not in ui_cfg_dump


# ---------------------------------------------------------------------------
# AC-15: V1 backward compatibility in demo mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-15"])
def test_v1_backward_compatibility_in_demo_mode(_ac, demo_client):
    # Legacy (no role header) may not skip two-level approval on a large amount
    rid_big = demo_client.post(
        "/api/runs/json", json=_clean_payload("TX-V1-BIG", multiplier=5)
    ).json()["run_id"]
    r_big = demo_client.post(f"/api/runs/{rid_big}/review", json={"action": "approve", "reviewer": "AP Lead"})
    assert r_big.status_code == 403 and r_big.json()["code"] == "role_required"

    rid = demo_client.post(
        "/api/runs/json", json=_clean_payload("TX-V1-COMPAT", multiplier=1)
    ).json()["run_id"]
    # Without X-Role / X-Principal-Type in demo mode, V1 single-step review still works under the threshold
    r = demo_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "AP Lead"},
    )
    assert r.status_code == 200
    d = demo_client.get(f"/api/runs/{rid}").json()
    assert d["status"] == "approved"
    assert d["approval"]["approval_valid"] is True
    assert "harness_summary" in d


# ---------------------------------------------------------------------------
# F1/F2/F5/F6: Strict write/file/fixture guards, strict actor_id enforcement,
# same-actor maker-checker 403, and 422 error redaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("_ac", ["AC-06"])
def test_strict_mode_blocks_uploads_query_tenant_fixtures_and_enforces_actor_id(
    _ac, strict_client
):
    payload = _clean_payload("TX-STRICT-UPLOAD")
    raw_bytes = json.dumps(payload).encode("utf-8")

    # Demo fixtures disabled in strict mode
    assert strict_client.get("/api/demo/fixtures/case1_clean.json").status_code == 403

    # Unauthenticated uploads blocked (403)
    assert strict_client.post("/api/runs/json", json=payload).status_code == 403
    assert strict_client.post(
        "/api/runs", files={"file": ("case.json", raw_bytes, "application/json")}
    ).status_code == 403
    assert strict_client.post(
        "/api/batches", files=[("files", ("doc.pdf", b"%PDF-1.4", "application/pdf"))]
    ).status_code == 403

    # Cross-tenant token blocked (403) on uploads and ?tenant= file query
    other_headers = {"X-Auth-Token": "tok-other-tenant", "X-Tenant-Id": TENANT}
    assert strict_client.post("/api/runs/json", json=payload, headers=other_headers).status_code == 403
    assert strict_client.post(
        "/api/runs",
        files={"file": ("case.json", raw_bytes, "application/json")},
        headers=other_headers,
    ).status_code == 403
    assert strict_client.post(
        "/api/batches",
        files=[("files", ("doc.pdf", b"%PDF-1.4", "application/pdf"))],
        headers=other_headers,
    ).status_code == 403
    assert strict_client.get(
        f"/api/files/{'a' * 64}?tenant={TENANT}",
        headers={"X-Auth-Token": "tok-other-tenant"},
    ).status_code == 403

    # Strict mode enforces by = principal.actor_id (ignores forged body["by"]) on checklist & tasks
    ap_headers = {"X-Auth-Token": "tok-ap-1", "X-Role": "ap", "X-Tenant-Id": TENANT}
    bec_payload = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    bec_payload["transaction_id"] = "TX-STRICT-BY"
    rid = strict_client.post("/api/runs/json", json=bec_payload, headers=ap_headers).json()["run_id"]
    detail = strict_client.get(f"/api/runs/{rid}", headers=ap_headers).json()
    task_id = detail["resolution"]["tasks"][0]["task_id"]

    r_chk = strict_client.post(
        f"/api/runs/{rid}/checklist/0",
        json={"done": True, "by": "forged-cfo-name"},
        headers=ap_headers,
    )
    assert r_chk.status_code == 200
    r_task = strict_client.post(
        f"/api/runs/{rid}/tasks/{task_id}",
        json={"status": "requested", "by": "forged-cfo-name"},
        headers=ap_headers,
    )
    assert r_task.status_code == 200

    updated = strict_client.get(f"/api/runs/{rid}", headers=ap_headers).json()
    assert updated["checklist"][0]["by"] == "ap.linh"
    updated_task = next(t for t in updated["resolution"]["tasks"] if t["task_id"] == task_id)
    assert updated_task["by"] == "ap.linh"


@pytest.mark.parametrize("_ac", ["AC-11"])
def test_maker_checker_same_actor_cfo_rejected_with_403_over_http(_ac, strict_client):
    cfo_headers = {"X-Auth-Token": "tok-cfo-1", "X-Role": "cfo", "X-Tenant-Id": TENANT}
    rid = strict_client.post(
        "/api/runs/json",
        json=_clean_payload("TX-SAME-ACTOR", multiplier=5),
        headers=cfo_headers,
    ).json()["run_id"]

    # Step 1 by CFO succeeds -> pending_second_approval
    step1 = strict_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "CFO Lan", "note": "step 1"},
        headers=cfo_headers,
    )
    assert step1.status_code == 200
    assert step1.json()["approval_status"] == "pending_second_approval"

    # Step 2 by the SAME CFO actor_id (even with different display reviewer string) -> 403
    step2 = strict_client.post(
        f"/api/runs/{rid}/review",
        json={"action": "approve", "reviewer": "Different Name", "note": "step 2"},
        headers=cfo_headers,
    )
    assert step2.status_code == 403
    assert step2.json()["code"] == "maker_checker_same_actor"


@pytest.mark.parametrize("_ac", ["AC-08"])
def test_422_error_responses_redact_accounts_and_secrets(_ac, demo_client):
    secret_tok = "sk-live-errsecret445566"
    raw_iban = "DE89370400440532013000"

    # Trigger 422 in /api/runs/json with invalid schema containing sensitive text
    bad_payload = {
        "tenant_id": TENANT,
        "transaction_id": f"TX-BAD-{raw_iban}",
        "supplier_id": f"SUP-{secret_tok}",
        "invoice": {"total": {"value": f"not-a-number-{raw_iban}-api_key={secret_tok}"}},
    }
    r = demo_client.post("/api/runs/json", json=bad_payload)
    assert r.status_code == 422
    body = r.text
    assert raw_iban not in body
    assert secret_tok not in body


@pytest.mark.parametrize("_ac", ["AC-03"])
def test_ac03_poc_rejects_experience_memory_evidence_bypass_on_runs_json(_ac, demo_client):
    # PoC 1: top-level source_type="experience_memory"
    p1 = _clean_payload("TX-MEM-BYPASS-1")
    p1["source_type"] = "experience_memory"
    r1 = demo_client.post("/api/runs/json", json=p1)
    assert r1.status_code == 422
    assert r1.json()["reason_code"] == "memory_as_evidence_forbidden"

    # PoC 2: evidence_sources containing experience_memory
    p2 = _clean_payload("TX-MEM-BYPASS-2")
    p2["evidence_sources"] = [{"source_type": "experience_memory", "id": "mem-1"}]
    r2 = demo_client.post("/api/runs/json", json=p2)
    assert r2.status_code == 422
    assert r2.json()["reason_code"] == "memory_as_evidence_forbidden"

    # Verify neither payload created a READY run in the store
    txs = demo_client.get("/api/transactions").json()
    tx_ids = {t["transaction_id"] for t in txs}
    assert "TX-MEM-BYPASS-1" not in tx_ids
    assert "TX-MEM-BYPASS-2" not in tx_ids


@pytest.mark.parametrize("_ac", ["AC-07"])
def test_checklist_and_tasks_allowed_after_snapshot_change_on_approved_run(_ac, demo_client):
    p = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text(encoding="utf-8")))
    p["transaction_id"] = "TX-SNAP-TASK"
    rid = demo_client.post("/api/runs/json", json=p).json()["run_id"]
    detail = demo_client.get(f"/api/runs/{rid}").json()
    task_id = detail["resolution"]["tasks"][0]["task_id"]

    # Simulate an approved run whose snapshot context_hash subsequently changed
    store = demo_client.app.state.store
    st = store.load(rid, TENANT)
    store.add_review(rid, "approve", "FM Alice", "ok", st["context_hash"], [])
    st["status"] = "approved"
    st["context_hash"] = "1234567890123456" * 4
    store.save(st)

    r_chk = demo_client.post(
        f"/api/runs/{rid}/checklist/0",
        json={"done": True, "by": "AP Linh"},
        headers={"X-Role": "ap"},
    )
    assert r_chk.status_code == 200

    r_task = demo_client.post(
        f"/api/runs/{rid}/tasks/{task_id}",
        json={"status": "requested", "by": "AP Linh"},
        headers={"X-Role": "ap"},
    )
    assert r_task.status_code == 200

    # Report HTML should preserve full SHA-256 hex context_hash without redacting digit runs
    rep = demo_client.get(f"/api/runs/{rid}/report")
    assert rep.status_code == 200
    assert st["context_hash"] in rep.text


@pytest.mark.parametrize("_ac", ["AC-13"])
def test_nested_experience_memory_tag_rejected_as_evidence(_ac, demo_client):
    p = _clean_payload("TX-MEM-NESTED")
    p["invoice"]["total"]["source_type"] = "experience_memory"
    r = demo_client.post("/api/runs/json", json=p)
    assert r.status_code == 422
