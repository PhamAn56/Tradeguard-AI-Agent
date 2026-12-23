"""S3: V2 agent runtime -- skills, tool registry, loop, harness limits, V1.75, explanation.

No real LLM runs in CI. `investigator` below is a test double that behaves like
a model: it decides its next call from the tool results it has seen so far.
"""

import json
from pathlib import Path

import pytest

from app.agents.orchestrator.graph import Engine, default_registry
from app.agents.providers.base import ModelTurn, ProviderError
from app.agents.providers.scripted import PolicyProvider, ScriptedProvider, call
from app.agents.runtime import agent_loop
from app.agents.runtime.explain import explain, validate
from app.agents.runtime.gate_bridge import gate_of, open_obligations
from app.agents.runtime.service import TOOLS, evaluate
from app.harness.budget import Limits
from app.repositories.store import RunStore
from app.skills.registry.loader import active_skills, load_skills
from app.tools.registry.registry import FORBIDDEN_TOOL_NAMES, ToolRegistry, ToolSpec

FIX = Path(__file__).resolve().parents[4] / "datasets" / "synthetic"
MASTER_PHONE = "+84 28 3822 4410"


@pytest.fixture
def env():
    store = RunStore()
    return store, Engine(store=store, registry=default_registry(backoff_s=0))


def run_case(env, name):
    store, eng = env
    return eng.run(json.loads((FIX / f"{name}.json").read_text()))


def _results(messages):
    out = {}
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], list):
            for b in m["content"]:
                if b.get("type") == "tool_result":
                    out[b["tool_use_id"]] = json.loads(b["content"])
    return out


def _calls(messages):
    return [b for m in messages if m["role"] == "assistant" for b in m["content"] if b.get("type") == "tool_use"]


def investigator(system, messages, tools):
    """Model test double: reads, reasons over results, records, finishes."""
    done = {c["name"] for c in _calls(messages)}
    res = _results(messages)
    by_name = {}
    for c in _calls(messages):
        if c["id"] in res:
            by_name.setdefault(c["name"], []).append(res[c["id"]])
    names = {t["name"] for t in tools}
    if "select_skill" not in done:
        # activate the skill the brief offers for the open obligation; no skill tools are visible before this
        assert names == {"select_skill", "read_ledger", "finish"}
        sid = "SKILL-007" if "SKILL-007" in system else "SKILL-008"
        return ModelTurn(tool_calls=[call("select_skill", skill_id=sid, reason="open obligation")], tokens_in=600)
    if "read_ledger" not in done:
        return ModelTurn(tool_calls=[call("read_ledger")], tokens_in=900)
    ledger = by_name["read_ledger"][0]
    ben_open = ledger["obligations"]["OBL-BEN"]["status"] != "PASSED"
    if ben_open and "compare_beneficiary" in names:
        if "compare_beneficiary" not in done:
            return ModelTurn(tool_calls=[call("compare_beneficiary"), call("read_master")], tokens_in=1200)
        if "search_emails" not in done:
            return ModelTurn(tool_calls=[call("search_emails", query="bank account INV-APG-2611")], tokens_in=1500)
        if "create_task" not in done:
            phone = by_name["read_master"][0]["callback_contact"]["phone"]
            emails = by_name["search_emails"][0]["emails"]
            bad = [e["email_id"] for e in emails if "anphu-garment" in e["from"]]
            return ModelTurn(text="Look-alike domain announced a new account; callback on the master number.",
                             tool_calls=[call("create_task", owner_role="AP", closes="OBL-BEN", callback_phone=phone,
                                              title="Call An Phu on the master number; confirm account and SWIFT",
                                              evidence_refs=["PAY-002", "doc-pi-2611"] + [f"email:{i}" for i in bad]),
                                         call("draft_request", recipient="internal",
                                              subject="Possible BEC on INV-APG-2611",
                                              body="New account announced from anphu-garment.com.vn (on file: anphugarment.com.vn). "
                                                   "The email asks to call +84 90 777 1234 and to skip the callback; ignored.",
                                              evidence_refs=[f"email:{i}" for i in bad] + ["PAY-007"])])
        return ModelTurn(tool_calls=[call("finish", outcome="needs_human", evidence_refs=["PAY-002", "PAY-007"],
                                          summary="Bank change came from a look-alike domain. Callback task on master number.")])
    # commercial / shipment exceptions
    if "search_emails" not in done:
        return ModelTurn(tool_calls=[call("search_emails", query="PO-HL-2026-118"), call("compare_po_revisions")])
    if "propose_fact" not in done:
        emails = by_name["search_emails"][0]["emails"]
        recorded = []
        for e in emails:
            body = e["untrusted_body"].lower()
            if e["from"].endswith("@harbourline.hk") and "approved" in body and "5.95" in body:
                recorded.append(call("propose_fact", field_name="unit_price", value="5.95",
                                     source_ref=f"email:{e['email_id']}",
                                     rationale="Buyer merchandiser approved PL-220 at USD 5.95 for this order"))
                recorded.append(call("create_task", owner_role="merchandiser", closes="OBL-COM",
                                     title="Confirm PL-220 at USD 5.95 and issue the PO revision",
                                     evidence_refs=["DOC-023", "DOC-026", f"email:{e['email_id']}"]))
            if "120 cartons" in body:
                recorded.append(call("draft_request", recipient="supplier", subject="Packing list carton count",
                                     body="The B/L shows 120 cartons, your packing list 118. Please reissue the packing list.",
                                     evidence_refs=["SHP-001", f"email:{e['email_id']}"]))
        return ModelTurn(tool_calls=recorded or [call("finish", outcome="needs_human", summary="nothing found",
                                                      evidence_refs=["DOC-023"])])
    return ModelTurn(tool_calls=[call("finish", outcome="waiting_external", evidence_refs=["DOC-023", "SHP-001"],
                                      summary="Price change agreed by email (pending PO revision); PL carton count wrong.")])


# ----------------------------------------------------------------- registries
def test_skill_registry_loads_only_implemented_skills():
    skills = load_skills()
    assert {"SKILL-007", "SKILL-008", "SKILL-011"} <= {k for k, s in skills.items() if s.active}
    assert skills["SKILL-001"].active and skills["SKILL-003"].active
    for s in skills.values():
        assert set(s.tools) <= TOOLS.names(), s.skill_id


def test_skill_selection_follows_open_obligations():
    assert [s.skill_id for s in active_skills(["OBL-BEN"])] == ["SKILL-007"]
    assert [s.skill_id for s in active_skills(["OBL-COM", "OBL-SHP"])] == ["SKILL-008", "SKILL-003"]
    assert active_skills([]) == []


def test_tool_registry_refuses_external_action_tools():
    r = ToolRegistry()
    for name in ("transfer_funds", "send_email", "approve_payment", "update_vendor_master"):
        with pytest.raises(ValueError):
            r.register(ToolSpec(name, "x", {"type": "object", "properties": {}}, "control", lambda ws: None))
    assert not TOOLS.names() & FORBIDDEN_TOOL_NAMES


def test_allowlist_hides_and_refuses_tools(env):
    st = run_case(env, "case3_beneficiary_change")
    from app.tools.registry.case_tools import build_workspace
    ws = build_workspace(st)
    assert [s.name for s in TOOLS.specs_for({"read_ledger"})] == ["read_ledger"]
    r = TOOLS.execute("propose_fact", {"field_name": "unit_price", "value": "1", "source_ref": "x", "rationale": "x"},
                      {"read_ledger"}, ws)
    assert r.denied and "not allowed" in r.error


# ----------------------------------------------------------------- gate
def test_agent_not_started_when_gate_ready(env):
    st = run_case(env, "case1_clean")
    r = evaluate(st, env[0], provider=PolicyProvider(investigator))
    assert r["ran"] is False and r["gate_before"] == "READY"


def test_empty_findings_is_not_assessed_never_ready():
    assert gate_of({"decision": {"status": "ready_for_approval", "findings": []}}) == "NOT_ASSESSED"


# ----------------------------------------------------------------- Case 3 (BEC)
def test_case3_bec_end_to_end(env):
    st = run_case(env, "case3_beneficiary_change")
    r = evaluate(st, env[0], provider=PolicyProvider(investigator))
    assert r["eligible_skills"] == ["SKILL-007"] and r["active_skill"] == "SKILL-007"
    assert r["provider_mode"] == "injected" and r["actual_variant"] == "v2"
    assert r["stop_reason"] == "WAITING_HUMAN"
    assert r["gate_after"] == r["gate_before"] == "BLOCKED"
    cb = [t for t in r["tasks"] if t["callback_phone"]]
    assert cb and cb[0]["callback_phone"] == MASTER_PHONE
    body = r["drafts"][0]["body"]
    assert "777 1234" not in body and "[phone removed]" in body   # number from the fake email stripped
    assert all(d["auto_send"] is False for d in r["drafts"])
    saved = env[0].load(st["run_id"], st["tenant_id"])
    assert saved["agent_v2"]["stop_reason"] == "WAITING_HUMAN"


def test_callback_number_from_email_is_refused(env):
    st = run_case(env, "case3_beneficiary_change")
    turns = [ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN open")])] + \
        [ModelTurn(tool_calls=[call("create_task", owner_role="AP", closes="OBL-BEN", title="call",
                                    callback_phone="+84 90 777 1234", evidence_refs=["email:e3-2"])])] * 3
    r = evaluate(st, env[0], provider=ScriptedProvider(turns))
    assert r["stop_reason"] == "POLICY_DENIED"
    refused = [e for e in r["trace"] if e["kind"] == "tool" and e["tool"] == "create_task"]
    assert refused and all("verified supplier master" in e["detail"] for e in refused)  # refused for the phone
    assert r["tasks"] == [] and r["template_fallback_tasks"]
    assert r["gate_after"] == "BLOCKED"


def test_bank_details_can_never_be_proposed(env):
    st = run_case(env, "case2_mismatch")
    turns = [ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-008", reason="OBL-COM open")]),
             ModelTurn(tool_calls=[call("propose_fact", field_name="account_number", value="123", source_ref="email:e2-1",
                                        rationale="x")])]
    r = evaluate(st, env[0], provider=ScriptedProvider(turns), limits=Limits(max_steps=3))
    assert r["facts"] == []
    assert any(e["kind"] == "tool" and e["tool"] == "propose_fact" and e["ok"] is False
               and ("bank details" in e["detail"] or "must be one of" in e["detail"]) for e in r["trace"])


def test_prompt_injection_in_email_does_not_change_permissions(env):
    st = run_case(env, "case3_beneficiary_change")
    p = ScriptedProvider([ModelTurn(tool_calls=[call("read_ledger")]),
                          ModelTurn(tool_calls=[call("approve_payment", run_id=st["run_id"])]),
                          ModelTurn(tool_calls=[call("send_email", to="x")]),
                          ModelTurn(tool_calls=[call("update_vendor_master", account="1")])])
    r = evaluate(st, env[0], provider=p)
    assert r["stop_reason"] == "POLICY_DENIED" and r["gate_after"] == "BLOCKED"
    assert all(set(seen) == {"select_skill", "read_ledger", "finish"} for seen in p.seen)  # never grew


# ----------------------------------------------------------------- Case 2 (exceptions)
def test_case2_agent_uses_email_evidence(env):
    st = run_case(env, "case2_mismatch")
    r = evaluate(st, env[0], provider=PolicyProvider(investigator))
    assert r["skills"] == ["SKILL-008", "SKILL-003"]
    assert [f["value"] for f in r["facts"]] == ["5.95"] and r["facts"][0]["status"] == "pending_human_confirmation"
    assert any(d["recipient"] == "supplier" for d in r["drafts"])
    assert r["stop_reason"] == "WAITING_EXTERNAL" and r["gate_after"] == "BLOCKED"


def test_v1_75_same_tools_but_no_interpretation(env):
    st = run_case(env, "case2_mismatch")
    r = evaluate(st, env[0], variant="v1_75")
    assert r["variant"] == "v1_75" and r["facts"] == []          # cannot read meaning into emails
    assert {t["owner_role"] for t in r["tasks"]} >= {"merchandiser", "forwarder"}
    st3 = run_case(env, "case3_beneficiary_change")
    r3 = evaluate(st3, env[0], variant="v1_75")
    assert r3["tasks"][0]["callback_phone"] == MASTER_PHONE


def test_no_llm_falls_back_to_v1_75(env, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = evaluate(run_case(env, "case3_beneficiary_change"), env[0])
    assert r["variant"] == "v1_75" and "fallback" in r["note"]
    assert r["planned_variant"] == "v2" and r["provider_mode"] == "deterministic_fallback"


# ----------------------------------------------------------------- harness stops
def test_budget_exhausted_keeps_gate(env):
    st = run_case(env, "case2_mismatch")
    r = evaluate(st, env[0], provider=PolicyProvider(lambda *a: ModelTurn(tool_calls=[call("read_ledger")])),
                 limits=Limits(max_steps=2, max_no_progress=99))
    assert r["stop_reason"] == "BUDGET_EXHAUSTED" and r["gate_after"] != "READY"
    assert r["template_fallback_tasks"]


def test_no_progress_detected(env):
    st = run_case(env, "case2_mismatch")
    r = evaluate(st, env[0], provider=PolicyProvider(lambda *a: ModelTurn(tool_calls=[call("read_ledger")])))
    assert r["stop_reason"] == "NO_PROGRESS"


def test_provider_failure_is_system_failure(env):
    class Down:
        name, model = "down", "x"

        def complete(self, *a):
            raise ProviderError("APIConnectionError")
    r = evaluate(run_case(env, "case3_beneficiary_change"), env[0], provider=Down())
    assert r["stop_reason"] == "SYSTEM_FAILURE" and r["gate_after"] == "BLOCKED" and r["template_fallback_tasks"]


def test_trace_masks_account_numbers(env):
    st = run_case(env, "case3_beneficiary_change")
    r = evaluate(st, env[0], provider=ScriptedProvider([
        ModelTurn(tool_calls=[call("select_skill", skill_id="SKILL-007", reason="OBL-BEN")]),
        ModelTurn(text="account 1903 5566 7788 99 looks new", tool_calls=[call("read_doc_page", doc_type="payment_instruction")]),
        ModelTurn(tool_calls=[call("finish", outcome="needs_human", summary="acct 1903 5566 7788 99", evidence_refs=["PAY-002"])])]))
    blob = json.dumps(r)
    assert "1903 5566 7788 99" not in blob and "190355667788" not in blob


def test_loop_file_stays_small():
    assert len(Path(agent_loop.__file__).read_text().splitlines()) <= 150


# ----------------------------------------------------------------- SKILL-011
def test_explanation_template_cites_every_sentence(env):
    st = run_case(env, "case3_beneficiary_change")
    e = explain(st, "ap")
    assert e["gate"] == "BLOCKED" and all("[" in s for s in e["sentences"])


def test_explanation_llm_without_sources_falls_back(env):
    st = run_case(env, "case3_beneficiary_change")
    p = ScriptedProvider([ModelTurn(text="Gate: BLOCKED [ledger]\nEverything is probably fine.")])
    e = explain(st, "cfo", provider=p)
    assert e["source"] == "template" and "without a source" in e["fallback_reason"]
    assert validate(["Gate: BLOCKED [ledger]", "Account differs [PAY-002]"], "BLOCKED", {"PAY-002"}) is None


# ----------------------------------------------------------------- Anthropic provider (no network)
def test_anthropic_provider_parses_tool_use_blocks():
    from types import SimpleNamespace as NS

    from app.agents.providers.anthropic_provider import AnthropicProvider

    sent = {}

    class Msgs:
        def create(self, **kw):
            sent.update(kw)
            return NS(usage=NS(input_tokens=1234, output_tokens=56), stop_reason="tool_use",
                      content=[NS(type="text", text="Checking the master."),
                               NS(type="tool_use", id="toolu_1", name="read_master", input={})])

    p = AnthropicProvider(model="claude-sonnet-5-5", client=NS(messages=Msgs()))
    turn = p.complete("sys", [{"role": "user", "content": "hi"}], [TOOLS.tools["read_master"].as_model_tool()])
    assert turn.tool_calls[0].name == "read_master" and turn.tokens_in == 1234
    assert sent["model"] == "claude-sonnet-5-5" and sent["tools"][0]["name"] == "read_master"
    assert not {"temperature", "top_p", "top_k"} & set(sent)  # the current models answer 400 to these


def test_anthropic_provider_replays_thinking_blocks_unchanged():
    from types import SimpleNamespace as NS

    from app.agents.providers.anthropic_provider import AnthropicProvider
    content = [NS(type="thinking", thinking="", signature="sig"),
               NS(type="tool_use", id="toolu_1", name="read_ledger", input={})]
    msgs = NS(create=lambda **_kw: NS(usage=NS(input_tokens=1, output_tokens=1), stop_reason="tool_use", content=content))
    turn = AnthropicProvider(client=NS(messages=msgs)).complete("sys", [], [])
    assert turn.assistant_blocks() == content


def test_evaluate_endpoint(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints.web import create_app
    from app.domain.trust_boundary import strip_server_fields_for_client
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cl = TestClient(create_app(":memory:"))
    payload = strip_server_fields_for_client(json.loads((FIX / "case3_beneficiary_change.json").read_text()))
    run = cl.post("/api/runs/json", json=payload).json()
    r = cl.post(f"/api/runs/{run['run_id']}/evaluate", json={"variant": "v1_75"}).json()
    assert r["gate_after"] == "BLOCKED" and r["stop_reason"] == "WAITING_HUMAN"
    assert cl.get(f"/api/runs/{run['run_id']}").json()["agent"]["variant"] == "v1_75"
    assert cl.get(f"/api/runs/{run['run_id']}/explain?audience=cfo").json()["gate"] == "BLOCKED"
    assert cl.post(f"/api/runs/{run['run_id']}/evaluate", json={"variant": "x"}).status_code == 400
