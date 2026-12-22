"""S3 integration (INT-03 / INT-07): active-skill authorization through the S2 harness,
verify-first for V2 Payment Request runs, separate verification/investigation results,
Case 4 (missing document) and resuming after new evidence.

Models here are deterministic test doubles; no live LLM runs in CI.
"""

import copy
import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn, ProviderError
from app.agents.providers.scripted import PolicyProvider, ScriptedProvider, call
from app.agents.runtime.context import BASE_TOOLS
from app.agents.runtime.gate_bridge import open_obligations
from app.agents.runtime.service import evaluate
from app.repositories.store import RunStore

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"


@pytest.fixture
def env():
    store = RunStore()
    return store, Engine(store=store, registry=default_registry(backoff_s=0))


def run(env, name, mutate=None):
    p = json.loads((FIX / f"{name}.json").read_text())
    if mutate:
        mutate(p)
    return env[1].run(p)


def tools_seen(p):
    return [set(x) for x in p.seen]


# ------------------------------------------------------------- active skill authorization (A-01)
def test_no_skill_tools_before_selection_and_outside_active_skill_denied(env):
    st = run(env, "case3_beneficiary_change")
    p = ScriptedProvider([
        ModelTurn(tool_calls=[call("compare_beneficiary")]),                       # before any skill: denied
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN open")]),
        ModelTurn(tool_calls=[call("compare_beneficiary")]),                       # now allowed
        ModelTurn(tool_calls=[call("propose_fact", field_name="unit_price", value="1",   # SKILL-008 tool: denied
                                   source_ref="email:e3-1", rationale="x")]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="s", evidence_refs=["PAY-002"])]),
    ])
    r = evaluate(st, env[0], provider=p)
    tool_ev = [e for e in r["trace"] if e["kind"] == "tool"]
    assert [(e["tool"], e["allowed"]) for e in tool_ev] == [
        ("compare_beneficiary", False), ("select_skill", True), ("compare_beneficiary", True),
        ("propose_fact", False), ("finish", True)]
    assert tools_seen(p)[0] == set(BASE_TOOLS)
    assert "compare_beneficiary" in tools_seen(p)[2] and "propose_fact" not in tools_seen(p)[2]
    assert r["facts"] == [] and r["active_skill"] == "SKILL-007"


def test_skill_not_eligible_for_open_obligations_is_refused(env):
    st = run(env, "case3_beneficiary_change")   # only OBL-BEN is open
    r = evaluate(st, env[0], provider=ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="try")])] * 3))
    assert r["stop_reason"] == "POLICY_DENIED" and r["active_skill"] is None
    assert all("not eligible" in e["detail"] for e in r["trace"] if e["kind"] == "tool")


def test_switching_skill_changes_visible_tools(env):
    def price_up(p):
        p["invoice"]["lines"][0]["unit_price"]["value"] = "9.99"
    st = run(env, "case3_beneficiary_change", price_up)
    assert {"OBL-BEN", "OBL-COM"} <= set(open_obligations(st))
    p = ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="bank first")]),
        ModelTurn(tool_calls=[call("read_master")]),
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="now the price")]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="s", evidence_refs=["PAY-002"])]),
    ])
    r = evaluate(st, env[0], provider=p)
    seen = tools_seen(p)
    assert "compare_beneficiary" in seen[1] and "propose_fact" not in seen[1]
    assert "propose_fact" in seen[3] and "compare_beneficiary" not in seen[3]
    assert [h["skill_id"] for h in r["skill_activations"]] == ["SKILL-007", "SKILL-008"]


def test_every_tool_call_goes_through_harness_audit(env):
    store, _ = env
    st = run(env, "case3_beneficiary_change")
    evaluate(st, store, provider=ScriptedProvider([
        ModelTurn(tool_calls=[call("compare_beneficiary")]),
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="x")]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="s", evidence_refs=["PAY-002"])])]))
    rows = store.list_harness_audit(st["run_id"], st["tenant_id"])
    tools = [(r.get("tool_name"), r["allowed"]) for r in rows if r.get("tool_name")]
    assert ("compare_beneficiary", False) in tools and ("select_skill", True) in tools
    assert not any("0071" in json.dumps(r) and "3456" in json.dumps(r) for r in rows)


# ------------------------------------------------------------- verification first, separate results (A-02/A-03)
def test_ready_run_makes_zero_model_calls(env):
    class Boom:
        name, model = "boom", "x"

        def complete(self, *a):
            raise AssertionError("model must not be called on a READY run")
    r = evaluate(run(env, "case1_clean"), env[0], provider=Boom())
    assert r["ran"] is False and r["verification"]["readiness"] == "READY"


def test_result_separates_verification_and_investigation(env):
    st = run(env, "case3_beneficiary_change")
    r = evaluate(st, env[0], variant="v1_75")
    assert r["verification"]["readiness"] == "BLOCKED" and r["verification"]["obligations"]["OBL-BEN"] != "PASSED"
    sr = r["investigation"]["skill_results"]
    assert sr and sr[0]["skill_id"] == "SKILL-007" and sr[0]["needs_human"] is True and sr[0]["evidence"]
    assert r["actual_variant"] == "v1_75_rule_scheduler" and r["provider_mode"] == "deterministic"


def test_v2_payment_request_is_verified_by_s4_before_agent(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app
    from tests.unit.test_payment_request_s1 import _clean_pdf_files
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app = create_app(str(tmp_path / "v2.sqlite"))
    cl = TestClient(app)
    pr = cl.post("/api/payment-requests", json={"supplier_id": "SUP-VN-ANPHU", "invoice_ref": "INV-APG-2611",
                                                "amount": "13300.00", "currency": "USD",
                                                "due_basis": "against_copy_bl"}).json()["payment_request"]
    out = cl.post(f"/api/payment-requests/{pr['id']}/documents", files=_clean_pdf_files()).json()
    run_id = out["run"]["run_id"]
    r = cl.post(f"/api/runs/{run_id}/evaluate", json={"variant": "v1_75"}).json()
    v = r["verification"]
    assert v["gate_run_now"] is True and v["source"] == "policy_gate"
    assert set(v["obligations"]) == {"OBL-PR", "OBL-BASE", "OBL-COM", "OBL-SHP", "OBL-AMT", "OBL-BEN"}
    if v["readiness"] == "READY":
        assert r["ran"] is False
    else:
        assert r["gate_after"] == v["readiness"] != "READY"


def test_v2_run_without_gate_result_is_never_passed(env):
    st = run(env, "case1_clean")
    st = copy.deepcopy(st)
    st["payload"]["_payment_request"] = {"id": "pr_x"}  # V2 run, no S4 verdict recorded, no store to run it
    r = evaluate(st, None, variant="v1_75", save=False)
    assert r["verification"]["readiness"] == "NOT_ASSESSED"
    assert all(s != "PASSED" for s in r["verification"]["obligations"].values())


# ------------------------------------------------------------- Case 4 and resume (INT-07)
def test_case4_missing_bill_of_lading_goes_to_the_forwarder(env):
    st = run(env, "case1_clean", lambda p: p.pop("bill_of_lading"))
    assert open_obligations(st) == ["OBL-SHP"]  # SHP-010 / RULE-018 belongs to OBL-SHP in the catalog (S4-A)

    def model(system, messages, tools):
        names = [b["name"] for m in messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"]
        if "select_skill" not in names:
            return ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-SHP open")])
        if "read_ledger" not in names:
            return ModelTurn(tool_calls=[call("read_ledger")])
        ids = [b["id"] for m in messages if m["role"] == "assistant" for b in m["content"]
               if b.get("type") == "tool_use" and b["name"] == "read_ledger"]
        ledger = next(json.loads(b["content"]) for m in messages if m["role"] == "user" and isinstance(m["content"], list)
                      for b in m["content"] if b.get("tool_use_id") == ids[0])
        rule = ledger["obligations"]["OBL-SHP"]["open"][0]["rule_id"]
        if "create_task" not in names:
            return ModelTurn(tool_calls=[
                call("create_task", owner_role="forwarder", closes="OBL-SHP", title="Send the bill of lading",
                     evidence_refs=[rule]),
                call("draft_request", recipient="forwarder", subject="B/L missing",
                     body="Please send the bill of lading for this shipment.", evidence_refs=[rule])])
        return ModelTurn(tool_calls=[call("finish", outcome="waiting_external", summary="B/L requested",
                                          evidence_refs=[rule])])
    r = evaluate(st, env[0], provider=PolicyProvider(model))
    assert r["stop_reason"] == "WAITING_EXTERNAL" and r["gate_after"] == r["gate_before"] != "READY"
    assert r["tasks"][0]["owner_role"] == "forwarder" and r["tasks"][0]["skill_id"] == "SKILL-008"


def test_second_evaluate_resumes_with_previous_round(env):
    st = run(env, "case3_beneficiary_change")
    evaluate(st, env[0], variant="v1_75")
    briefs = []

    def model(system, messages, tools):
        briefs.append(messages[0]["content"])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="still open", evidence_refs=["PAY-002"])])
    r2 = evaluate(st, env[0], provider=PolicyProvider(model))
    assert r2["round"] == 2 and "Previous investigation (round 1" in briefs[0]


def test_provider_failure_does_not_claim_v2(env):
    class Down:
        name, model = "down", "x"

        def complete(self, *a):
            raise ProviderError("APIConnectionError")
    r = evaluate(run(env, "case3_beneficiary_change"), env[0], provider=Down())
    assert r["stop_reason"] == "SYSTEM_FAILURE" and r["provider_mode"] == "injected"
    assert r["investigation"]["skill_results"] == [] and r["template_fallback_tasks"]


# ------------------------------------------------------------- evidence refs follow the live ledger (INT-F01)
def test_rule_ids_from_the_s4_ledger_are_valid_evidence_but_invented_ones_are_not(env):
    from app.tools.registry.case_tools import ToolDenied, _refs_ok, build_workspace
    st = copy.deepcopy(run(env, "case3_beneficiary_change"))
    ws = build_workspace(st, env[0])
    # Real finding in this run (canonical RULE-021 and its V1 alias PAY-002) are valid
    assert _refs_ok(ws, ["RULE-021"]) == ["RULE-021"]
    assert _refs_ok(ws, ["PAY-002"]) == ["PAY-002"]
    # PASSED rule (RULE-020), invented rule (RULE-099), and fake legacy regex (DOC-999) are refused
    for bad_ref in ("RULE-020", "RULE-099", "DOC-999"):
        with pytest.raises(ToolDenied):
            _refs_ok(ws, [bad_ref])


def test_v1_75_finishes_inside_the_budget_when_every_obligation_is_open(env):
    """Regression: one task per finding used to exhaust max_steps on wide ledgers."""
    def wreck(p):
        p["invoice"]["lines"][0]["unit_price"]["value"] = "9.99"
        p.pop("bill_of_lading")
    r = evaluate(run(env, "case3_beneficiary_change", wreck), env[0], variant="v1_75")
    assert r["stop_reason"] in ("WAITING_HUMAN", "WAITING_EXTERNAL")
    assert not [e for e in r["trace"] if e["kind"] == "tool" and not e["ok"]]
