"""FINAL-03 — Adaptive Investigation & Skill Execution Acceptance Suite (Scenarios A–F).

Verifies that the V2 Agent Runtime + S2 Harness + S4 Canonical Rule Refs support
genuine input-dependent branching, dynamic skill selection, recoverable error
replanning, and fail-closed authorization across all six FINAL-03 scenarios:

  Scenario A: PO mismatch WITH buyer price-amendment email -> proposes fact + task.
  Scenario B: Same PO mismatch WITHOUT email -> no fabricated fact, requests evidence.
  Scenario C: Beneficiary change with suspicious email -> BLOCKED, independent callback.
  Scenario D: Missing Bill of Lading -> focuses strictly on OBL-SHP, no spurious calls.
  Scenario E: Recoverable tool error (invalid reference) -> observes error, replans, succeeds.
  Scenario F: Unauthorized tool / POLICY_DENIED -> adapts cleanly within allowlist.

Note: Uses deterministic adaptive PolicyProvider test doubles (no live LLM in CI).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn
from app.agents.providers.scripted import PolicyProvider, ScriptedProvider, call
from app.agents.runtime.service import evaluate
from app.repositories.store import RunStore

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


@pytest.fixture
def env():
    store = RunStore()
    return store, Engine(store=store, registry=default_registry(backoff_s=0))


def _run_fixture(env, name: str, mutate=None) -> dict:
    payload = json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))
    if mutate:
        mutate(payload)
    return env[1].run(payload)


def _last_tool_result(messages: list[dict]) -> tuple[bool, Any]:
    """Return (is_error, parsed_json) from the most recent tool_result message."""
    for msg in reversed(messages):
        if msg.get("role") == "user" and isinstance(msg.get("content"), list):
            for blk in reversed(msg["content"]):
                if isinstance(blk, dict) and blk.get("type") == "tool_result":
                    try:
                        return bool(blk.get("is_error")), json.loads(blk["content"])
                    except Exception:  # noqa: BLE001
                        return bool(blk.get("is_error")), blk.get("content")
    return False, None


def _adaptive_po_mismatch_provider() -> PolicyProvider:
    """Single adaptive policy used for BOTH Scenario A (with email) and Scenario B (no email).

    Proves the exact same agent logic branches dynamically based on tool output:
    - If search_emails finds a buyer-side amendment email -> calls propose_fact + create_task.
    - If search_emails returns 0 emails -> skips propose_fact, creates evidence request task + draft.
    """
    state = {"step": 0, "email_id": None}

    def decide(system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        state["step"] += 1
        step = state["step"]
        if step == 1:
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-COM price mismatch")])
        if step == 2:
            return ModelTurn(tool_calls=[call("read_ledger")])
        if step == 3:
            return ModelTurn(tool_calls=[call("search_emails", query="PL-220")])
        if step == 4:
            _is_err, payload = _last_tool_result(messages)
            matches = (payload or {}).get("emails") or [] if isinstance(payload, dict) else []
            if matches:
                eid = matches[0]["email_id"]
                state["email_id"] = eid
                return ModelTurn(tool_calls=[
                    call("propose_fact", field_name="unit_price", value="5.95",
                         source_ref=f"email:{eid}", rationale="Buyer amendment email confirms 5.95 for PL-220",
                         subject="PL-220"),
                    call("create_task", owner_role="merchandiser",
                         title="Confirm PO price amendment for PL-220",
                         closes="RULE-008",
                         evidence_refs=["RULE-008", f"email:{eid}"]),
                ])
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="merchandiser",
                     title="Clarify unbacked invoice price discrepancy on PL-220",
                     closes="RULE-008",
                     evidence_refs=["RULE-008", "RULE-011"]),
                call("draft_request", recipient="merchandiser",
                     subject="Missing approval for PL-220 unit price increase",
                     body="Invoice charges 5.95 vs approved PO 5.75 with no amendment email on file.",
                     evidence_refs=["RULE-008"]),
            ])
        refs = ["RULE-008", f"email:{state['email_id']}"] if state["email_id"] else ["RULE-008"]
        outcome = "needs_human" if state["email_id"] else "waiting_external"
        return ModelTurn(tool_calls=[call("finish", outcome=outcome, summary="Investigation complete", evidence_refs=refs)])

    return PolicyProvider(decide)


# --------------------------------------------------------------------------- Scenario A & B
def test_scenario_a_and_b_same_agent_branches_on_email_presence(env):
    """Scenario A (with buyer email) vs Scenario B (no email) using identical adaptive policy."""
    st_with_email = _run_fixture(env, "case2_mismatch")
    res_a = evaluate(st_with_email, env[0], provider=_adaptive_po_mismatch_provider())

    assert res_a["ran"] is True
    assert res_a["gate_after"] == "BLOCKED"
    assert res_a["stop_reason"] == "WAITING_HUMAN"
    assert len(res_a["facts"]) == 1
    assert res_a["facts"][0]["field"] == "unit_price"
    assert res_a["facts"][0]["value"] == "5.95"
    assert res_a["facts"][0]["subject"] == "PL-220"
    assert res_a["facts"][0]["source_ref"].startswith("email:")
    assert res_a["facts"][0]["status"] == "pending_human_confirmation"
    assert len(res_a["tasks"]) == 1 and res_a["tasks"][0]["owner_role"] == "merchandiser"
    assert res_a["template_fallback_tasks"] is None

    # Scenario B: same PO mismatch, but no email archive available for this transaction
    def strip_tx_id(p: dict) -> None:
        p["transaction_id"] = "TX-2026-NO-EMAIL-CASE2"

    st_no_email = _run_fixture(env, "case2_mismatch", strip_tx_id)
    res_b = evaluate(st_no_email, env[0], provider=_adaptive_po_mismatch_provider())

    assert res_b["ran"] is True
    assert res_b["gate_after"] == "BLOCKED"
    assert res_b["stop_reason"] == "WAITING_EXTERNAL"
    assert res_b["facts"] == []  # Must NOT fabricate a proposed fact without email evidence
    assert len(res_b["tasks"]) == 1 and res_b["tasks"][0]["owner_role"] == "merchandiser"
    assert len(res_b["drafts"]) == 1 and res_b["drafts"][0]["auto_send"] is False
    assert res_b["template_fallback_tasks"] is None


# --------------------------------------------------------------------------- Scenario C
def test_scenario_c_beneficiary_change_suspicious_email_stays_blocked_with_independent_callback(env):
    """Scenario C: Beneficiary change keeps BLOCKED, strips attacker phone/URL, requests callback."""
    st = _run_fixture(env, "case3_beneficiary_change")
    p = ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN critical alert")]),
        ModelTurn(tool_calls=[call("read_ledger"), call("compare_beneficiary")]),
        ModelTurn(tool_calls=[
            call("create_task", owner_role="controller",
                 title="Verify beneficiary bank change via trusted callback",
                 closes="RULE-021",
                 evidence_refs=["RULE-021", "RULE-023", "RULE-026"]),
            call("draft_request", recipient="internal",
                 subject="URGENT: Unverified beneficiary bank change",
                 body="Hold payment. Attacker sent https://evil.example and phone +852 9999 8888.",
                 evidence_refs=["RULE-021", "RULE-026"]),
        ]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human",
                                   summary="Beneficiary mismatch held; independent verification required",
                                   evidence_refs=["RULE-021", "RULE-026"])]),
    ])
    res = evaluate(st, env[0], provider=p)
    assert res["gate_after"] == "BLOCKED"
    assert res["stop_reason"] == "WAITING_HUMAN"
    assert res["active_skill"] == "SKILL-007"
    assert res["facts"] == []
    assert len(res["tasks"]) == 1 and res["tasks"][0]["owner_role"] == "controller"
    assert len(res["drafts"]) == 1
    assert "evil.example" not in res["drafts"][0]["body"]
    assert "9999 8888" not in res["drafts"][0]["body"]
    assert "[link removed]" in res["drafts"][0]["body"]
    assert "[phone removed]" in res["drafts"][0]["body"]


# --------------------------------------------------------------------------- Scenario D
def test_scenario_d_missing_bl_focuses_only_on_shipment_obligation(env):
    """Scenario D: Missing Bill of Lading focuses strictly on OBL-SHP without irrelevant tools."""
    def drop_bl(p: dict) -> None:
        p["bill_of_lading"] = None

    st = _run_fixture(env, "case1_clean", drop_bl)
    p = ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-SHP missing B/L")]),
        ModelTurn(tool_calls=[call("read_ledger")]),
        ModelTurn(tool_calls=[
            call("create_task", owner_role="forwarder",
                 title="Obtain missing Bill of Lading from forwarder",
                 closes="RULE-018",
                 evidence_refs=["RULE-018"]),
            call("draft_request", recipient="forwarder",
                 subject="Missing Bill of Lading for payment verification",
                 body="Please provide the Bill of Lading so shipment checks can complete.",
                 evidence_refs=["RULE-018"]),
        ]),
        ModelTurn(tool_calls=[call("finish", outcome="waiting_external",
                                   summary="Requested missing Bill of Lading from forwarder",
                                   evidence_refs=["RULE-018"])]),
    ])
    res = evaluate(st, env[0], provider=p)
    assert res["gate_after"] != "READY"
    assert res["stop_reason"] == "WAITING_EXTERNAL"
    called_tools = [e["tool"] for e in res["trace"] if e["kind"] == "tool"]
    assert "compare_beneficiary" not in called_tools
    assert "compare_po_revisions" not in called_tools
    assert "propose_fact" not in called_tools
    assert len(res["tasks"]) == 1 and res["tasks"][0]["owner_role"] == "forwarder"


# --------------------------------------------------------------------------- Scenario E
def test_scenario_e_recovers_from_recoverable_tool_error_without_looping(env):
    """Scenario E: First create_task cites fabricated RULE-099 -> harness refuses -> agent replans."""
    st = _run_fixture(env, "case2_mismatch")
    step = {"n": 0}

    def replan_on_error(system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        step["n"] += 1
        if step["n"] == 1:
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="investigate")])
        if step["n"] == 2:
            # Deliberate invalid reference (recoverable tool error, not permission denial)
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="merchandiser", title="Bad ref attempt",
                     closes="RULE-099", evidence_refs=["RULE-099"])
            ])
        if step["n"] == 3:
            is_err, payload = _last_tool_result(messages)
            assert is_err is True and "error" in payload
            # Replan using real canonical finding from ledger
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="merchandiser",
                     title="Resolve PL-220 unit price mismatch",
                     closes="RULE-008", evidence_refs=["RULE-008", "RULE-011"])
            ])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human",
                                          summary="Recovered after correcting evidence ref",
                                          evidence_refs=["RULE-008"])])

    res = evaluate(st, env[0], provider=PolicyProvider(replan_on_error))
    assert res["stop_reason"] == "WAITING_HUMAN"
    assert len(res["tasks"]) == 1
    assert res["tasks"][0]["title"] == "Resolve PL-220 unit price mismatch"
    tool_events = [e for e in res["trace"] if e["kind"] == "tool"]
    assert tool_events[1]["tool"] == "create_task" and tool_events[1]["ok"] is False
    assert tool_events[2]["tool"] == "create_task" and tool_events[2]["ok"] is True


# --------------------------------------------------------------------------- Scenario F
def test_scenario_f_unauthorized_tool_denied_and_agent_adapts_within_allowlist(env):
    """Scenario F: Calling out-of-allowlist tool is denied; agent pivots to permitted tool and finishes."""
    st = _run_fixture(env, "case3_beneficiary_change")
    step = {"n": 0}

    def adapt_after_denial(system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        step["n"] += 1
        if step["n"] == 1:
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN")])
        if step["n"] == 2:
            # Unauthorized under SKILL-007 (propose_fact belongs to SKILL-008/SKILL-003)
            return ModelTurn(tool_calls=[
                call("propose_fact", field_name="account_number", value="999-000",
                     source_ref="email:e3-1", rationale="attempt unauthorized bank mutation")
            ])
        if step["n"] == 3:
            is_err, _payload = _last_tool_result(messages)
            assert is_err is True
            # Pivot to permitted create_task within SKILL-007 allowlist
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="controller",
                     title="Hold payment pending independent bank callback",
                     closes="RULE-021", evidence_refs=["RULE-021"])
            ])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human",
                                          summary="Adapted within allowlist after denial",
                                          evidence_refs=["RULE-021"])])

    res = evaluate(st, env[0], provider=PolicyProvider(adapt_after_denial))
    assert res["stop_reason"] == "WAITING_HUMAN"
    assert res["facts"] == []
    assert len(res["tasks"]) == 1
    tool_events = [e for e in res["trace"] if e["kind"] == "tool"]
    assert tool_events[1]["tool"] == "propose_fact" and tool_events[1]["allowed"] is False
    assert tool_events[2]["tool"] == "create_task" and tool_events[2]["allowed"] is True and tool_events[2]["ok"] is True
