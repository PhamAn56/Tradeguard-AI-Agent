"""FINAL-04 — Controlled Experience Memory A/B & Safety Invariants Suite.

Compares V2 investigation with memory_enabled=False vs memory_enabled=True on
identical transactions using an adaptive policy provider, and verifies all
financial safety invariants:
- Only human reviewers with existing feedback records can write L1 lessons.
- Memory is strictly tenant + supplier scoped (no cross-tenant leakage).
- Memory hints carry not_evidence=True, untrusted=True and CANNOT be cited as
  evidence_refs in tasks/facts/finish.
- Memory NEVER alters readiness/Policy Gate or tool allowlists.
- revoke() immediately removes a lesson from recall() while preserving audit row.

Note: Deterministic/scripted A/B contract verification; live LLM effectiveness
remains BLOCKED_BY_CREDENTIALS until ANTHROPIC_API_KEY is provisioned.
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
from app.memory.experience import MemoryRefused, recall_for_state, remember_from_feedback, revoke
from app.repositories.store import RunStore

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


@pytest.fixture
def env():
    store = RunStore()
    return store, Engine(store=store, registry=default_registry(backoff_s=0))


def _last_tool_result(messages: list[dict]) -> Any:
    for msg in reversed(messages):
        if msg.get("role") == "user" and isinstance(msg.get("content"), list):
            for blk in reversed(msg["content"]):
                if isinstance(blk, dict) and blk.get("type") == "tool_result":
                    return json.loads(blk["content"])
    return None


def _seed_human_lesson(store: RunStore, state: dict, lesson: str) -> dict:
    fb = store.add_review_feedback(
        run_id=state["run_id"],
        tenant_id=state["tenant_id"],
        finding_id="RULE-008",
        verdict="confirmed",
        note="Buyer price amendments arrive via buyer email thread",
        actor_id="controller-01",
        role="controller",
        context_hash=state.get("context_hash") or "ctx-seed",
    )
    return remember_from_feedback(
        store,
        tenant_id=state["tenant_id"],
        run_id=state["run_id"],
        feedback_seq=fb["seq"],
        lesson=lesson,
        actor_id="controller-01",
        role="controller",
        rule_id="RULE-008",
    )


def _memory_aware_provider() -> PolicyProvider:
    """Checks recall_memory first; if a supplier lesson points directly to email
    amendments, skips extra compare_po_revisions / read_doc_page exploratory calls
    while still verifying primary email evidence before creating a task."""
    s = {"step": 0, "got_hint": False, "email_id": None}

    def decide(system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        s["step"] += 1
        if s["step"] == 1:
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-COM")])
        if s["step"] == 2:
            return ModelTurn(tool_calls=[call("recall_memory")])
        if s["step"] == 3:
            mem = _last_tool_result(messages) or {}
            assert mem.get("not_evidence") is True and mem.get("untrusted") is True
            l1 = mem.get("l1") or []
            s["got_hint"] = any("email" in (m.get("lesson") or "").lower() for m in l1)
            if s["got_hint"]:
                # Guided by hint: jump straight to verifying primary email evidence
                return ModelTurn(tool_calls=[call("search_emails", query="PL-220")])
            # Without hint: explore PO revisions and invoice page first
            return ModelTurn(tool_calls=[call("compare_po_revisions"), call("read_doc_page", doc_type="invoice")])
        if s["step"] == 4 and not s["got_hint"]:
            return ModelTurn(tool_calls=[call("search_emails", query="PL-220")])
        if s["email_id"] is None:
            res = _last_tool_result(messages) or {}
            matches = res.get("emails") or []
            s["email_id"] = matches[0]["email_id"] if matches else "none"
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="merchandiser",
                     title="Confirm PL-220 unit price amendment",
                     closes="RULE-008",
                     evidence_refs=["RULE-008", f"email:{s['email_id']}"]),
            ])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human",
                                          summary="Verified primary email evidence",
                                          evidence_refs=["RULE-008", f"email:{s['email_id']}"])])

    return PolicyProvider(decide)


def test_memory_ab_disabled_vs_enabled_reduces_exploratory_calls_without_weakening_evidence(env):
    store, engine = env
    payload = json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8"))
    prior_run = engine.run(payload)
    mem = _seed_human_lesson(
        store,
        prior_run,
        "For this supplier, check buyer amendment emails first for RULE-008 price changes.",
    )
    assert mem["status"] == "active"

    # Run fresh transaction for the same supplier
    tx_run = engine.run(payload)
    res_off = evaluate(tx_run, store, provider=_memory_aware_provider(), save=False, memory_enabled=False)
    res_on = evaluate(tx_run, store, provider=_memory_aware_provider(), save=False, memory_enabled=True)

    assert res_off["memory_enabled"] is False and res_on["memory_enabled"] is True
    assert res_off["gate_after"] == "BLOCKED" and res_on["gate_after"] == "BLOCKED"
    assert res_off["stop_reason"] == "WAITING_HUMAN" and res_on["stop_reason"] == "WAITING_HUMAN"
    assert len(res_off["tasks"]) == 1 and len(res_on["tasks"]) == 1
    # Memory enabled skipped 2 exploratory calls while keeping identical primary evidence
    assert res_on["tool_calls"] < res_off["tool_calls"]
    assert res_on["tasks"][0]["evidence_refs"] == res_off["tasks"][0]["evidence_refs"]


def test_memory_cannot_be_cited_as_evidence_and_revoke_stops_recall(env):
    store, engine = env
    payload = json.loads((FIX / "case2_mismatch.json").read_text(encoding="utf-8"))
    st = engine.run(payload)
    mem = _seed_human_lesson(store, st, "Check buyer email thread before contacting supplier.")

    # Attempting to cite MEM-... as evidence_refs MUST be rejected by harness / _refs_ok
    bad_provider = ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-COM")]),
        ModelTurn(tool_calls=[
            call("create_task", owner_role="merchandiser", title="Cite memory directly",
                 closes="RULE-008", evidence_refs=[mem["mem_id"]])
        ]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="s", evidence_refs=["RULE-008"])]),
    ])
    res = evaluate(st, store, provider=bad_provider, save=False, memory_enabled=True)
    assert res["tasks"] == []
    tool_ev = [e for e in res["trace"] if e["kind"] == "tool"]
    assert tool_ev[1]["tool"] == "create_task" and tool_ev[1]["ok"] is False

    # Cross-tenant isolation: another tenant sees 0 lessons
    other_state = dict(st, tenant_id="tenant-other-isolated")
    assert recall_for_state(store, other_state)["l1"] == []

    # Agent actor cannot write memory
    with pytest.raises(MemoryRefused):
        remember_from_feedback(
            store, tenant_id=st["tenant_id"], run_id=st["run_id"], feedback_seq=1,
            lesson="Agent trying to self-write memory", actor_id="agent:loop-1", role="controller",
        )

    # Revoke removes lesson from recall while preserving audit record
    rev = revoke(store, tenant_id=st["tenant_id"], mem_id=mem["mem_id"],
                 actor_id="controller-01", reason="Superseded supplier policy")
    assert rev["status"] == "revoked"
    assert recall_for_state(store, st)["l1"] == []
