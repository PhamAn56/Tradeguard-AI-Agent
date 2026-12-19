"""One readiness source for Agent, API and Human Review (app.policies.readiness) + evaluate_run.

Covers: V1 runs unchanged, V2 runs NOT_ASSESSED until the Policy Gate has run, READY only from a complete
Gate result bound to this snapshot, fail-closed on abnormal stop reasons, and that Agent bridge, review
service and API view all read the same status.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.agents.runtime.gate_bridge import gate_of, obligations_view, open_obligations  # noqa: E402
from app.api.v1.endpoints.web import create_app  # noqa: E402
from app.harness.stop_reasons import ABNORMAL, StopReason  # noqa: E402
from app.policies.evaluate import evaluate_run  # noqa: E402
from app.policies.readiness import (  # noqa: E402
    effective_decision_status, is_v2_run, obligations_of, readiness_of, record_gate_result, stored_gate,
)
from app.services.review import compute_readiness_status  # noqa: E402
from test_payment_request_s1 import _clean_pdf_files  # noqa: E402

T = "t-harbourline"
SUP, INV = "SUP-VN-ANPHU", "INV-APG-2611"
FINDING = {"rule_id": "DOC-001", "outcome": "pass", "severity": "info", "message": "ok"}


def v1_state(status="ready_for_approval", findings=(FINDING,)):
    return {"run_id": "r1", "context_hash": "h1", "payload": {"x": 1},
            "decision": {"status": status, "findings": list(findings)}}


def v2_state(**over):
    s = v1_state()
    s["payload"] = {"_payment_request": {"id": "PR-1"}, "_server_context": {"v2_readiness_status": "NOT_ASSESSED"}}
    s.update(over)
    return s


def gate_result(readiness="READY", complete=True, decision=None):
    return {"readiness": readiness, "decision": decision or {"READY": "ready_for_approval", "NEEDS_REVIEW": "needs_review",
            "BLOCKED": "blocked", "NOT_ASSESSED": "not_assessed"}[readiness],
            "findings": [FINDING], "engine_used": "policy_gate", "complete": complete,
            "raw_result": {"gate": {"status": readiness.lower(), "reasons": []}, "ledger": {"context_hash": "h1", "obligations": []}}}


# ---- V1 baseline ------------------------------------------------------------------------------- #
@pytest.mark.parametrize("status,expected", [("ready_for_approval", "READY"), ("needs_review", "NEEDS_REVIEW"),
                                             ("blocked", "BLOCKED"), ("weird", "NOT_ASSESSED")])
def test_v1_run_reads_the_stored_decision(status, expected):
    assert readiness_of(v1_state(status)).status == expected


def test_v1_decision_without_findings_is_not_ready():
    assert readiness_of(v1_state(findings=())).status == "NOT_ASSESSED"
    assert effective_decision_status(v1_state(findings=())) == "not_assessed"
    assert readiness_of({}).status == "NOT_ASSESSED"


# ---- V2 run ------------------------------------------------------------------------------------ #
def test_v2_run_without_gate_result_is_never_ready():
    s = v2_state()
    assert is_v2_run(s) and readiness_of(s).status == "NOT_ASSESSED"
    assert readiness_of(v2_state(decision={"status": "blocked", "findings": [FINDING]})).status == "BLOCKED"


def test_v2_ready_only_from_a_complete_bound_gate_result():
    s = record_gate_result(v2_state(), gate_result("READY"))
    assert readiness_of(s).status == "READY"
    assert s["payload"]["_server_context"]["v2_readiness_status"] == "READY"
    assert s["policy_gate"]["state_context_hash"] == "h1"


def test_gate_result_for_another_snapshot_is_ignored():
    s = record_gate_result(v2_state(), gate_result("READY"))
    s["context_hash"] = "h2"  # snapshot changed after the verdict
    assert stored_gate(s) is None and readiness_of(s).status == "NOT_ASSESSED"


def test_incomplete_ready_is_blocked():
    s = record_gate_result(v2_state(), gate_result("READY", complete=False))
    assert readiness_of(s).status == "BLOCKED"


def test_v1_can_only_make_a_gate_ready_stricter():
    s = record_gate_result(v2_state(), gate_result("READY"))
    s["decision"] = {"status": "blocked", "findings": [FINDING]}
    assert readiness_of(s).status == "BLOCKED"


@pytest.mark.parametrize("bad", [{"readiness": "MAYBE", "complete": True}, {"readiness": "READY"}, "READY", None, 7])
def test_malformed_stored_gate_is_ignored(bad):
    s = v2_state()
    s["policy_gate"] = bad
    assert readiness_of(s).status == "NOT_ASSESSED"


def test_record_gate_result_rejects_garbage():
    with pytest.raises(ValueError):
        record_gate_result(v2_state(), {"readiness": "READY"})
    with pytest.raises(ValueError):
        record_gate_result(v2_state(), {"readiness": "GO", "complete": True})


def test_record_does_not_mutate_input():
    s = v2_state()
    before = copy.deepcopy(s)
    record_gate_result(s, gate_result("READY"))
    assert s == before


# ---- one answer for Agent, review service ------------------------------------------------------ #
@pytest.mark.parametrize("state", [v1_state(), v1_state("blocked"), v2_state(),
                                   record_gate_result(v2_state(), gate_result("READY")),
                                   record_gate_result(v2_state(), gate_result("NEEDS_REVIEW")),
                                   record_gate_result(v2_state(), gate_result("READY", complete=False))])
def test_agent_bridge_and_review_service_agree(state):
    assert gate_of(state) == compute_readiness_status(state) == readiness_of(state).status


def test_obligations_come_from_the_ledger_once_the_gate_has_run():
    s = record_gate_result(v2_state(), gate_result("BLOCKED"))
    s["policy_gate"]["obligations"] = {"OBL-AMT": {"status": "FAILED", "open": [{"rule_id": "RULE-025"}]},
                                       "OBL-PR": {"status": "WAIVED", "open": []}}
    view = obligations_view(s)
    assert view["source"] == "S4 Policy Gate ledger" and view["gate"] == "BLOCKED"
    assert view["obligations"]["OBL-AMT"]["status"] == "FAILED"
    assert open_obligations(s) == ["OBL-AMT"] or "OBL-AMT" in open_obligations(s)
    assert "OBL-PR" not in open_obligations(s)  # WAIVED is closed
    assert obligations_of(v2_state()) is None


# ---- end to end through the S1 upload flow and evaluate_run ------------------------------------ #
@pytest.fixture
def flow(tmp_path):
    app = create_app(str(tmp_path / "r.sqlite"))
    client = TestClient(app)
    store = app.state.engine.store

    def make(amount="13195.00", history=True):
        if history:
            store.save_payment_history(T, SUP, INV, "USD", "CONFIRMED_NONE", [], source="erp_ap_ledger_export",
                                       confirmed_by="controller@harbourline.hk",
                                       confirmed_at=datetime.now(timezone.utc).isoformat())
        r = client.post("/api/payment-requests", json={"supplier_id": SUP, "invoice_ref": INV, "amount": amount,
                                                       "currency": "USD", "due_basis": "against_copy_bl"})
        pr = r.json()["payment_request"]["id"]
        up = client.post(f"/api/payment-requests/{pr}/documents", files=_clean_pdf_files()).json()
        return up["run"]["run_id"]

    return store, make


def test_uploaded_run_is_not_assessed_until_the_gate_runs(flow):
    store, make = flow
    rid = make()
    st = store.load(rid, T)
    assert gate_of(st) == compute_readiness_status(st) == "NOT_ASSESSED"


def test_evaluate_run_makes_the_run_ready_and_every_reader_agrees(flow):
    store, make = flow
    rid = make()
    out = evaluate_run(store, rid, T)
    stored = store.load(rid, T)
    assert out["policy_gate"] == stored["policy_gate"]
    assert gate_of(stored) == compute_readiness_status(stored) == "READY"
    assert stored["payload"]["_server_context"]["v2_readiness_status"] == "READY"
    assert open_obligations(stored) == []


def test_evaluate_run_wrong_amount_is_blocked(flow):
    store, make = flow
    rid = make(amount="13300.00")
    stored = evaluate_run(store, rid, T)
    assert gate_of(stored) == "BLOCKED"
    assert "OBL-AMT" in open_obligations(stored)


def test_evaluate_run_without_confirmed_history_is_not_ready(flow):
    store, make = flow
    rid = make(history=False)
    assert gate_of(evaluate_run(store, rid, T)) != "READY"


def test_evaluate_run_other_tenant_cannot_see_the_run(flow):
    store, make = flow
    rid = make()
    with pytest.raises(KeyError):
        evaluate_run(store, rid, "t-other")


# ---- fail closed with abnormal stop reasons (S2 item 5) ---------------------------------------- #
# The Gate's verdict comes from the ledger: a complete ledger with every rule closed is READY whatever ended the
# agent loop (the checks do not depend on the agent, invariant 7), while anything missing is never READY.
# Only SYSTEM_FAILURE and a stop reason nobody knows force BLOCKED on a clean ledger.
@pytest.mark.parametrize("stop", sorted(ABNORMAL, key=lambda s: s.value))
def test_abnormal_stop_with_unverified_run_is_never_ready(flow, stop):
    store, make = flow
    rid = make(history=False)  # payment history unknown: a mandatory result is missing
    assert gate_of(evaluate_run(store, rid, T, stop_reason=stop)) != "READY"


@pytest.mark.parametrize("stop", sorted(ABNORMAL, key=lambda s: s.value))
def test_abnormal_stop_with_failed_check_stays_blocked(flow, stop):
    store, make = flow
    rid = make(amount="13300.00")
    assert gate_of(evaluate_run(store, rid, T, stop_reason=stop)) == "BLOCKED"


@pytest.mark.parametrize("stop", [StopReason.SYSTEM_FAILURE, "SYSTEM_FAILURE", "made_up", "", 7, ["x"], {"a": 1}])
def test_system_failure_and_unknown_stop_block_even_a_clean_run(flow, stop):
    store, make = flow
    rid = make()
    stored = evaluate_run(store, rid, T, stop_reason=stop)
    assert gate_of(stored) == compute_readiness_status(stored) == "BLOCKED"


@pytest.mark.parametrize("halt", ["budget_steps_exceeded", "circuit_breaker_triggered", "garbage", "", None])
def test_harness_halted_reason_never_promotes(flow, halt):
    store, make = flow
    rid = make(history=False)
    assert gate_of(evaluate_run(store, rid, T, halted_reason=halt)) != "READY"


def test_unknown_halted_reason_blocks_a_clean_run(flow):
    store, make = flow
    rid = make()
    assert gate_of(evaluate_run(store, rid, T, halted_reason="never_heard_of_it")) == "BLOCKED"


def test_a_stored_ready_is_dropped_when_the_snapshot_changes(flow):
    store, make = flow
    rid = make()
    st = evaluate_run(store, rid, T)
    assert gate_of(st) == "READY"
    st["context_hash"] = "changed-after-verification"
    assert gate_of(st) == compute_readiness_status(st) == "NOT_ASSESSED"


