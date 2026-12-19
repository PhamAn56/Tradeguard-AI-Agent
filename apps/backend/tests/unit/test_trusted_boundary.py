"""S1-02 Negative Tests for Trusted Data Boundary (BUG-01, BUG-03, BRD v1.3 §0.1, §6.2).

Verified RED on V1 baseline before S1-02 fix, then GREEN after enforcing strict
allowlist schema (extra='forbid') and server-side hydration on POST /api/runs
and POST /api/runs/json.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"

_SERVER_ONLY_TOP_KEYS = {
    "verified_beneficiary",
    "beneficiary_changes",
    "payment_terms",
    "payment_history",
    "prior_invoiced_qty",
    "prior_invoiced_amount",
    "config",
    "policy",
    "policy_profile",
    "trust_level",
    "source_trust",
}


def _untrusted_client_payload(fixture_name: str = "case1_clean.json") -> dict:
    """Strip server-owned fields from a synthetic fixture to produce a valid client payload."""
    raw = json.loads((FIX / fixture_name).read_text(encoding="utf-8"))
    for k in list(_SERVER_ONLY_TOP_KEYS):
        raw.pop(k, None)
    if isinstance(raw.get("po"), dict):
        raw["po"].pop("approved", None)
        raw["po"].pop("approved_by", None)
        raw["po"].pop("supplier_id", None)
    return raw


def _upload_json(client: TestClient, payload: dict, filename: str = "tx.json"):
    data = json.dumps(payload).encode("utf-8")
    return client.post("/api/runs", files={"file": (filename, data, "application/json")})


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "tb.sqlite")))


# --------------------------------------------------------------------------- #
# BUG-01: Client spoofs verified_beneficiary
# --------------------------------------------------------------------------- #
def test_bug01_reject_verified_beneficiary_on_runs_json(client):
    payload = _untrusted_client_payload("case1_clean.json")
    payload["transaction_id"] = "TX-BUG01-JSON"
    payload["payment_instruction"]["account_number"]["value"] = "99998888777766"
    payload["verified_beneficiary"] = {
        "supplier_id": "SUP-VN-ANPHU",
        "beneficiary_name": "AN PHU GARMENT COMPANY LIMITED",
        "account_number": "99998888777766",
        "swift": "BFTVVNVX",
        "bank_name": "Attacker Bank",
        "currency": "USD",
    }
    resp = client.post("/api/runs/json", json=payload)
    assert resp.status_code in (403, 422), f"BUG-01 must be rejected, got {resp.status_code}: {resp.text}"


def test_bug01_reject_verified_beneficiary_on_runs_upload(client):
    payload = _untrusted_client_payload("case1_clean.json")
    payload["transaction_id"] = "TX-BUG01-UPLOAD"
    payload["verified_beneficiary"] = {
        "supplier_id": "SUP-VN-ANPHU",
        "beneficiary_name": "AN PHU GARMENT COMPANY LIMITED",
        "account_number": "99998888777766",
    }
    resp = _upload_json(client, payload, "bug01.json")
    assert resp.status_code in (403, 422), f"BUG-01 upload must be rejected, got {resp.status_code}: {resp.text}"


# --------------------------------------------------------------------------- #
# BUG-03: Client spoofs config / tolerances / policy
# --------------------------------------------------------------------------- #
def test_bug03_reject_config_on_runs_json(client):
    payload = _untrusted_client_payload("case2_mismatch.json")
    payload["transaction_id"] = "TX-BUG03-JSON"
    payload["config"] = {
        "amount_abs_tolerance": "99999999",
        "price_tolerance_pct": "100",
        "qty_tolerance_pct": "100",
    }
    resp = client.post("/api/runs/json", json=payload)
    assert resp.status_code in (403, 422), f"BUG-03 must be rejected, got {resp.status_code}: {resp.text}"


def test_bug03_reject_config_on_runs_upload(client):
    payload = _untrusted_client_payload("case2_mismatch.json")
    payload["transaction_id"] = "TX-BUG03-UPLOAD"
    payload["config"] = {"amount_abs_tolerance": "99999999"}
    resp = _upload_json(client, payload, "bug03.json")
    assert resp.status_code in (403, 422), f"BUG-03 upload must be rejected, got {resp.status_code}: {resp.text}"


# --------------------------------------------------------------------------- #
# Nested trusted / approval / history / policy / trust metadata rejection
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "mutator_name,mutator",
    [
        ("nested_po_approved", lambda p: p["po"].__setitem__("approved", True)),
        ("nested_po_approved_by", lambda p: p["po"].__setitem__("approved_by", "attacker@evil.com")),
        ("beneficiary_changes", lambda p: p.__setitem__("beneficiary_changes", [
            {"supplier_id": "SUP-VN-ANPHU", "new_account_number": "9999", "callback_done": True, "approved_by": "cfo"}
        ])),
        ("payment_terms", lambda p: p.__setitem__("payment_terms", {"method": "TT", "deposit_pct": "0"})),
        ("payment_history", lambda p: p.__setitem__("payment_history", {"status": "CONFIRMED_NONE", "entries": []})),
        ("prior_invoiced_amount", lambda p: p.__setitem__("prior_invoiced_amount", "0")),
        ("policy_override", lambda p: p.__setitem__("policy", {"waive_all": True})),
        ("top_trust_level", lambda p: p.__setitem__("trust_level", "trusted")),
        ("nested_invoice_trust_metadata", lambda p: p["invoice"].__setitem__("trust_level", "trusted")),
        ("nested_pi_verified_flag", lambda p: p["payment_instruction"].__setitem__("verified", True)),
        ("nested_evidence_verified", lambda p: p["invoice"]["total"]["source"].__setitem__("verified", True)),
        ("nested_evidence_grounded", lambda p: p["invoice"]["total"]["source"].__setitem__("grounded", True)),
        ("nested_evidence_trust_level", lambda p: p["invoice"]["total"]["source"].__setitem__("trust_level", "trusted")),
        ("nested_line_unknown_field", lambda p: p["invoice"]["lines"][0].__setitem__("approved_override", True)),
        ("top_unknown_extra_field", lambda p: p.__setitem__("unexpected_field", "x")),
    ],
)
def test_reject_nested_and_forbidden_fields_both_endpoints(client, mutator_name, mutator):
    p_json = _untrusted_client_payload("case1_clean.json")
    p_json["transaction_id"] = f"TX-NEG-JSON-{mutator_name}"
    mutator(p_json)
    r1 = client.post("/api/runs/json", json=p_json)
    assert r1.status_code in (403, 422), f"{mutator_name} on /api/runs/json was not rejected: {r1.status_code}"

    p_up = copy.deepcopy(p_json)
    p_up["transaction_id"] = f"TX-NEG-UP-{mutator_name}"
    r2 = _upload_json(client, p_up, f"{mutator_name}.json")
    assert r2.status_code in (403, 422), f"{mutator_name} on /api/runs was not rejected: {r2.status_code}"


# --------------------------------------------------------------------------- #
# Positive: Allowlisted untrusted payload is hydrated strictly from server master
# --------------------------------------------------------------------------- #
def test_clean_untrusted_payload_hydrates_from_server_master(client):
    payload = _untrusted_client_payload("case1_clean.json")
    payload["transaction_id"] = "TX-HYDRATE-CLEAN"
    resp = client.post("/api/runs/json", json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "ready_for_approval"


def test_bec_account_in_untrusted_pi_blocked_by_server_master(client):
    payload = _untrusted_client_payload("case1_clean.json")
    payload["transaction_id"] = "TX-HYDRATE-BEC"
    payload["payment_instruction"]["account_number"]["value"] = "99998888777766"
    resp = client.post("/api/runs/json", json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "blocked"


def test_p0a_v1_ready_cannot_approve_v2_not_assessed_or_stale_payment_request(tmp_path):
    """P0-A regression: V1 ready_for_approval cannot bypass V2 NOT_ASSESSED or stale context via review endpoint."""
    from app.repositories.store import RunStore
    from app.services.review import ReviewError, approval_view, submit_review

    store = RunStore(str(tmp_path / "p0a.sqlite"))
    try:
        base_state = {
            "run_id": "run-v2-unassessed",
            "tenant_id": "t-harbourline",
            "transaction_id": "TX-V2-001",
            "run_key": "rk-v2-001",
            "context_hash": "hash-ctx-1",
            "created_at": "2026-12-19T00:00:00Z",
            "status": "awaiting_review",
            "payload": {
                "_payment_request": {"id": "pr-1", "amount": "5000.00", "currency": "USD"},
                "_server_context": {
                    "v2_readiness_status": "NOT_ASSESSED",
                    "pending_v2_obligations": ["OBL-PR", "OBL-AMT"],
                    "stale": False,
                },
            },
            "decision": {
                "status": "ready_for_approval",
                "findings": [{"rule_id": "DOC-001", "outcome": "pass", "severity": "info", "message": "ok"}],
            },
        }
        store.save(base_state)
        view = approval_view(store, base_state)
        assert view["can_approve"] is False
        assert "not_assessed" in (view["v2_block_reason"] or "")

        with pytest.raises(ReviewError) as exc:
            submit_review(store, "run-v2-unassessed", "t-harbourline", "approve", "cfo@harbourline.hk", note="ok")
        assert exc.value.code == "not_assessed"

        # Stale context must also block approval even if v2_readiness_status were READY
        stale_state = {
            **base_state,
            "run_id": "run-v2-stale",
            "run_key": "rk-v2-stale",
            "payload": {
                "_server_context": {
                    "v2_readiness_status": "READY",
                    "stale": True,
                    "stale_reasons": ["master_changed"],
                }
            },
        }
        store.save(stale_state)
        assert approval_view(store, stale_state)["can_approve"] is False
        with pytest.raises(ReviewError) as exc2:
            submit_review(store, "run-v2-stale", "t-harbourline", "approve", "cfo@harbourline.hk", note="ok")
        assert exc2.value.code == "stale_context"

        # Fail-closed matrix: missing server_context, missing readiness, NEEDS_REVIEW, BLOCKED, empty findings
        fail_cases = [
            ("run-v2-no-sc", {"_payment_request": {"id": "pr-2"}}, base_state["decision"], "not_assessed"),
            ("run-v2-no-ready", {"_server_context": {"stale": False}}, base_state["decision"], "not_assessed"),
            ("run-v2-nr", {"_server_context": {"v2_readiness_status": "NEEDS_REVIEW", "stale": False}}, base_state["decision"], "not_ready"),
            ("run-v2-blk", {"_server_context": {"v2_readiness_status": "BLOCKED", "stale": False}}, base_state["decision"], "not_ready"),
            ("run-v2-empty", {"_server_context": {"v2_readiness_status": "READY", "stale": False}}, {"status": "ready_for_approval", "findings": []}, "not_assessed"),
        ]
        for rid, pl, dec, expected_code in fail_cases:
            st = {**base_state, "run_id": rid, "run_key": rid, "payload": pl, "decision": dec}
            store.save(st)
            assert approval_view(store, st)["can_approve"] is False
            with pytest.raises(ReviewError) as exc_i:
                submit_review(store, rid, "t-harbourline", "approve", "cfo@harbourline.hk", note="ok")
            assert exc_i.value.code == expected_code
    finally:
        store._db.close()
